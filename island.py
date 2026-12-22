"""The island window: input, drawing, animation, and the glue between the
providers and the state machine."""
import ctypes
import logging
import math
import os
import time
from ctypes import wintypes

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QImage, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import QWidget

import subprocess

import themes
from charlie import Charlie, pick_scale, set_outline, sprite_image
from providers.online import wmo
from providers.media import PLAYING, MediaSelector, is_app_foreground
from providers.timer import fmt_clock, parse_duration
from settings import SIZE_SCALE
from spring import Fade, SpringGroup
from state import ALERT, COMPACT, EXPANDED, HIDDEN, IDLE, LINE, IslandState

log = logging.getLogger("charlie.island")

# ---------------- Win32 ----------------
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x20, 0x80, 0x40000, 0x08000000
WM_MOUSEACTIVATE, WM_POWERBROADCAST, WM_SETTINGCHANGE, WM_DISPLAYCHANGE = 0x21, 0x218, 0x1A, 0x7E
MA_NOACTIVATE = 3
PBT_APMPOWERSTATUSCHANGE, PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC = 0xA, 0x7, 0x12
PBT_POWERSETTINGCHANGE = 0x8013
GUID_POWER_SAVING_STATUS = "{E00958C0-C213-4ACE-AC77-FECCED2EEEA5}"  # Energy Saver on/off
LEAF = QColor(98, 200, 120)
SPI_GETCLIENTAREAANIMATION = 0x1042
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


def animations_enabled():
    v = wintypes.BOOL(True)
    try:
        user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(v), 0)
    except Exception:
        return True
    return bool(v.value)


POPUP_STEP_ASIDE = 8.0  # seconds at most per pop-up
_EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def find_popups_over(area, own_pid):
    """Visible pop-up windows of other apps that overlap area (l, t, r, b): no title bar, smaller than
    half the screen. Ordinary app windows (with a title bar) never count."""
    l, t, rr, b = area
    out = []
    sw, sh = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)  # virtual screen
    cloak = ctypes.c_int(0)

    def cb(h, _):
        if not user32.IsWindowVisible(h):
            return True
        r = wintypes.RECT()
        user32.GetWindowRect(h, ctypes.byref(r))
        if r.right <= l or r.left >= rr or r.bottom <= t or r.top >= b:
            return True
        w, hh = r.right - r.left, r.bottom - r.top
        if w <= 2 or hh <= 2 or w * hh > 0.5 * sw * sh:
            return True
        if user32.GetWindowLongW(h, -16) & 0x00C00000 == 0x00C00000:  # WS_CAPTION: a normal window
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value == own_pid:
            return True
        ctypes.windll.dwmapi.DwmGetWindowAttribute(h, 14, ctypes.byref(cloak), 4)
        if cloak.value:
            return True
        out.append(int(h))
        return True

    user32.EnumWindows(_EnumProc(cb), 0)
    return out


def exe_of(hwnd):
    try:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)
        if not h:
            return ""
        buf = ctypes.create_unicode_buffer(520)
        n = wintypes.DWORD(520)
        ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
        kernel32.CloseHandle(h)
        return os.path.basename(buf.value).lower() if ok else ""
    except Exception:
        return ""


def class_of(hwnd):
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def is_fullscreen(fg, own_monitor):
    """True when the foreground window covers the island's whole monitor (game, video, slideshow)."""
    if not fg:
        return False
    if class_of(fg) in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow"):
        return False
    style = user32.GetWindowLongPtrW(fg, -16)
    if user32.IsZoomed(fg) and style & 0x00C00000:  # maximised window with a title bar is not full screen
        return False
    mon = user32.MonitorFromWindow(fg, 2)
    if own_monitor and mon != own_monitor:
        return False
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return False
    r = wintypes.RECT()
    if not user32.GetWindowRect(fg, ctypes.byref(r)):
        return False
    m = mi.rcMonitor
    return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom


def presentation_busy():
    """QUNS_BUSY / D3D full screen / presentation mode."""
    try:
        st = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(st)) == 0:
            return st.value in (2, 3, 4)
    except Exception:
        pass
    return False


# ---------------- look ----------------
BG = QColor(0, 0, 0)
EDGE = QColor(255, 255, 255, 26)
WHITE = QColor(245, 245, 247)
GREY = QColor(160, 160, 168)
DIM = QColor(110, 110, 118)
CHIP = QColor(38, 38, 42)
CHIP_HOT = QColor(58, 58, 64)
GREEN = QColor(72, 214, 120)
RED = QColor(255, 82, 82)
AMBER = QColor(255, 186, 72)
FIELD = QColor(22, 22, 25)
GREEN_DOT = QColor(52, 199, 89)     # camera in use
ORANGE_DOT = QColor(255, 149, 0)    # microphone in use
FONT = "Segoe UI Variable Text"


def apply_theme(name):
    """Swap the module colours; every drawing call reads them at paint time."""
    global BG, EDGE, WHITE, GREY, DIM, CHIP, CHIP_HOT, FIELD, GREEN
    c = themes.colors(name)
    BG, EDGE, WHITE, GREY, DIM = c["bg"], c["edge"], c["text"], c["grey"], c["dim"]
    CHIP, CHIP_HOT, FIELD, GREEN = c["chip"], c["chip_hot"], c["field"], c["accent"]
    set_outline(c["outline"])
PAD_TOP = 8           # gap between the screen top and the pill
WIN_W, WIN_H = 470, 260


def mono():
    return time.monotonic()


class Island(QWidget):
    def __init__(self, settings, sounds, host=None):
        super().__init__(None)
        self.settings = settings
        self.sounds = sounds
        self.host = host
        self.k = SIZE_SCALE.get(settings["size"], 1.0)
        self.sys_reduced = not animations_enabled()
        self.reduced = self.sys_reduced
        self.low_power = False

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self.setWindowTitle("Charlie Island")

        apply_theme(settings["theme"])
        self.state = IslandState(settings["idle_style"])
        self.charlie = Charlie()
        self.charlie.prefs.update(settings["charlie"])
        self.charlie.reduced_motion = self.reduced
        self.springs = SpringGroup(w=120 * self.k, h=32 * self.k, r=16 * self.k, b=0.0)
        self.fade = Fade(0.0)
        self.content_key = None
        self.content_view = None
        self.pending_key = None
        self.view = self.state.view()
        self.zones = []
        self.hot = None
        self.charlie_rect = QRectF()

        # data from providers
        self.sessions = {}
        self.thumbs = {}
        self.accent = {}
        self.selector = MediaSelector()
        self.media_key = None
        self.media_shown_at = 0.0
        self.timer_info = {"active": False}
        self.battery = {"has": False}
        self.features = dict(settings["features"])
        self.page = "timer"
        self.fg_exe = ""
        self.fs_hidden = False
        self.popup_hidden = False            # stepping aside for another app's pop-up (e.g. NitroSense)
        self.popup_seen = None               # hwnd -> time first seen over the pill
        self.user_hidden = not settings["visible"]
        self.alert_seen = None
        self.editing = False                 # which text box has focus: None or "timer"
        self.edit_texts = {"timer": settings["last_custom_minutes"]}
        self.timer_mode = "timer"
        self.privacy = {"camera": False, "mic": False}
        self.weather = None
        self.weather_err = ""
        self.notify_status = ""
        self.second_key = None
        self.edit_error = False
        self.prev_fg = None
        self.hover_poll_owner = False
        self.mouse_down = None
        self.dragging = False
        self.scrub = None                    # dragging the music/video timeline: {key, bar, frac}
        self.prev_buttons = False
        self._last_step = time.perf_counter()

        # timers: fast (60 FPS only while moving), slow (Charlie frames), deadlines, polls
        self.fast = QTimer(self); self.fast.setTimerType(Qt.PreciseTimer); self.fast.setInterval(16)
        self.fast.timeout.connect(self._step)
        self.slow = QTimer(self); self.slow.timeout.connect(self._slow_tick)
        self.deadline = QTimer(self); self.deadline.setSingleShot(True); self.deadline.timeout.connect(self.refresh)
        self.media_check = QTimer(self); self.media_check.setSingleShot(True); self.media_check.timeout.connect(self._update_media)
        self.clock_tick = QTimer(self); self.clock_tick.setInterval(1000); self.clock_tick.timeout.connect(self.update)
        self.hover_poll = QTimer(self); self.hover_poll.setInterval(120); self.hover_poll.timeout.connect(self._hover_poll)
        self.outside_poll = QTimer(self); self.outside_poll.setInterval(40); self.outside_poll.timeout.connect(self._outside_poll)
        self.env_poll = QTimer(self); self.env_poll.setInterval(1500); self.env_poll.timeout.connect(self._env_poll)
        self.popup_poll = QTimer(self); self.popup_poll.setInterval(400); self.popup_poll.timeout.connect(self._popup_poll)

        self._apply_size()
        self.place(initial=True)
        g = self._target_geom(self.view)
        self.springs.snap(w=g[0], h=g[1], r=g[2])

    # ================= window plumbing =================
    def hwnd(self):
        return int(self.winId())

    def showEvent(self, e):
        super().showEvent(e)
        self._set_exstyle(add=WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, remove=WS_EX_APPWINDOW)
        self._sync_click_through()

    def start(self):
        try:  # get WM_POWERBROADCAST when Energy Saver turns on or off
            import uuid
            g = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(GUID_POWER_SAVING_STATUS).bytes_le)
            user32.RegisterPowerSettingNotification(ctypes.c_void_p(self.hwnd()), ctypes.byref(g), 0)
        except Exception:
            pass
        self.env_poll.start()
        self.popup_poll.start()
        self.update_low_power()
        if not self.user_hidden:
            self.show()
        self.refresh()

    def _set_exstyle(self, add=0, remove=0):
        h = self.hwnd()
        old = user32.GetWindowLongPtrW(h, GWL_EXSTYLE)
        new = (old | add) & ~remove
        if new != old:
            user32.SetWindowLongPtrW(h, GWL_EXSTYLE, new)

    def _sync_click_through(self):
        line = self.view.mode == LINE
        if line:
            self._set_exstyle(add=WS_EX_TRANSPARENT)
            if not self.hover_poll.isActive():
                self.hover_poll.start()
        else:
            self._set_exstyle(remove=WS_EX_TRANSPARENT)
            if not self.hover_poll_owner:
                self.hover_poll.stop()

    def _apply_size(self):
        self.k = SIZE_SCALE.get(self.settings["size"], 1.0)
        self.setFixedSize(int(WIN_W * self.k), int(WIN_H * self.k))

    def place(self, initial=False):
        """Put the pill's top centre at the saved position, or the top centre of the primary screen."""
        pos = self.settings["position"]
        ok = False
        if pos:
            cx, top = pos
            for scr in QGuiApplication.screens():
                g = scr.availableGeometry()
                if g.left() <= cx <= g.right() and g.top() - 2 <= top <= g.bottom() - 40:
                    ok = True
                    break
        if not ok:
            g = QGuiApplication.primaryScreen().availableGeometry()
            cx, top = g.center().x(), g.top()
            if pos:  # saved spot is off-screen: back to the top centre
                self.settings["position"] = None
        self.move(int(cx - self.width() / 2), int(top))

    def reset_position(self):
        self.settings["position"] = None
        self.place()

    def nativeEvent(self, etype, message):
        try:
            msg = wintypes.MSG.from_address(int(message))
        except Exception:
            return False, 0
        m = msg.message
        if m == WM_MOUSEACTIVATE and not self.editing:
            return True, MA_NOACTIVATE
        if m == WM_POWERBROADCAST:
            if msg.wParam in (PBT_APMPOWERSTATUSCHANGE, PBT_POWERSETTINGCHANGE):
                self._host_cmd("battery", "check")
            elif msg.wParam in (PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC):
                self._host_cmd("battery", "check")
                self._host_cmd("timer", "check")
        elif m == WM_SETTINGCHANGE:
            self.sys_reduced = not animations_enabled()
            self.reduced = self.charlie.reduced_motion = self.sys_reduced or self.low_power
        elif m == WM_DISPLAYCHANGE:
            QTimer.singleShot(500, self.place)
        return False, 0

    def _host_cmd(self, name, action, **kw):
        if self.host:
            self.host.command(name, action, **kw)

    # ================= provider events =================
    def on_event(self, name, event, data):
        if name == "timer":
            if event == "timer":
                data["_mono"] = mono()
                self.timer_info = data
                if data.get("active") and self.features.get("timer", True):
                    self.state.set_activity("timer", "timer", data=data)
                else:
                    self.state.clear_activity("timer")
            elif event == "done":
                hidden = self.state.hidden
                self._sound("timer", "bark")
                self.state.push_alert("timer_done", 5.0, dict(data, sound_played=True, played_at=mono(), hidden=hidden))
            sw = self.timer_info.get("sw") or {}
            if sw.get("active") and self.features.get("timer", True):
                self.state.set_activity("stopwatch", "stopwatch", data=sw, line_ok=False)
            else:
                self.state.clear_activity("stopwatch")
        elif name == "battery":
            if event == "battery":
                self.battery = data
                self.update_low_power()
            elif event == "alert" and self.battery.get("has", True):
                kind = data.get("kind")
                self.state.push_alert(kind, 3.5 if kind == "saver" else 3.0, data)
        elif name == "notifications":
            if event == "alert":
                if self.settings["notify_hide_text"]:
                    data = dict(data, body="", title=data.get("app", "Notification"))
                self.state.push_alert("notify", 4.0, data)
                self._sound("notify", "yip")
            elif event == "call":
                self.state.set_activity("call:" + str(data["id"]), "call", data=data)
                self._sound("call", "bark")
            elif event == "call_end":
                self.state.clear_activity("call:" + str(data["id"]))
            elif event == "status":
                self.notify_status = data.get("access", "")
        elif name == "levels":
            self.state.push_alert("level", 1.6, data)
        elif name == "privacy":
            self.privacy = data
        elif name in ("network", "downloads"):
            self.state.push_alert(data["kind"], 4.0 if name == "downloads" else 3.0, data)
        elif name == "calendar":
            self.state.push_alert("meeting", 10.0, data)
            self._sound("meeting", "bark")
        elif name == "reminders":
            if event == "alert":
                self.state.push_alert("reminder", 12.0, data)
                self._sound("reminder", "bark")
            elif event == "save":
                self.settings["reminders"] = data["reminders"]
        elif name == "weather":
            if event == "weather":
                self.weather, self.weather_err = data, ""
                self.charlie.rain = bool(data.get("rain"))
            else:
                self.weather_err = data.get("message", "")
        elif name == "media":
            if event == "sessions":
                self.sessions = {s["key"]: s for s in data["sessions"]}
                self._update_media()
                return
            if event == "thumb":
                key = data["key"]
                img = QImage.fromData(data["data"]) if data.get("data") else QImage()
                if img.isNull():
                    self.thumbs.pop(key, None)
                    self.accent.pop(key, None)
                else:
                    self.thumbs[key] = img.scaled(160, 160, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                    self.accent[key] = _accent(img)
            elif event == "unavailable":
                log.warning("media sessions unavailable: %s", data)
        self.refresh()

    def clear_feature(self, name):
        """A feature was switched off in Settings."""
        self.features[name] = False
        if name == "media":
            self.sessions.clear()
            self.selector = MediaSelector()
            self.media_key = None
            self.state.clear_activity("media")
        elif name == "timer":
            self.state.clear_activity("timer")
            self.timer_info = {"active": False}
        elif name == "battery":
            self.battery = {"has": False}
            self.update_low_power()
        elif name == "weather":
            self.weather = None
            self.charlie.rain = False
        elif name == "privacy":
            self.privacy = {"camera": False, "mic": False}
        elif name in ("notifications", "calls"):
            for key in [k for k in self.state.activities if k.startswith("call:")]:
                self.state.clear_activity(key)
            self.state.queue = [a for a in self.state.queue if a.kind not in ("charger", "low_battery")]
        self.refresh()

    def _update_media(self):
        now = mono()
        if not self.features.get("media", True):
            return
        key, since = self.selector.update(list(self.sessions.values()), now)
        if key != self.media_key:
            self.media_key = key
            self.media_shown_at = now
        checks = []
        nc = self.selector.next_check(now)
        if nc:
            checks.append(nc)
        if key and key in self.sessions:
            s = self.sessions[key]
            video = s["kind"] == "video"
            intro_end = self.media_shown_at + 3.0
            line_ok = (self.settings["shrink_for_video"] and video and s["status"] == PLAYING and now >= intro_end
                       and is_app_foreground(s["app"], self.fg_exe))
            if video and now < intro_end:
                checks.append(intro_end)
            self.state.set_activity("media", "media", data={"key": key}, since=since, line_ok=line_ok)
        else:
            self.state.clear_activity("media")
        if checks:
            self.media_check.start(max(50, int((min(checks) - now) * 1000) + 30))
        self.refresh()

    # ================= view / animation =================
    def _content_key(self, v):
        if v.mode == COMPACT and v.activity:
            if v.activity.kind == "media":
                s = self.sessions.get(v.activity.data.get("key"))
                return ("compact", "media", s["kind"] if s else "music")
            return ("compact", v.activity.kind)
        if v.mode == ALERT:
            return ("alert", v.alert.kind) if v.alert.kind == "level" else ("alert", id(v.alert))
        if v.mode == EXPANDED:
            return ("expanded", self.page)
        return (v.mode,)

    def _target_geom(self, v):
        k = self.k
        key = self._content_key(v)
        mode = key[0]
        if mode in (LINE, HIDDEN):
            w, h = 80, 5
        elif mode == IDLE:
            wide = (self.weather and self.features.get("weather")) or self.charlie.prefs.get("mode") == "playful"
            w, h = (156 if wide else 120), 32
        elif mode == "compact":
            if key[1] in ("timer", "stopwatch"):
                w, h = 204, 44
            elif key[1] == "call":
                w, h = 340, 48
            elif key[2] == "video":
                w, h = 310, 44
            else:
                w, h = 224, 44
        elif mode == "alert":
            kind = v.alert.kind if v.alert else ""
            w, h = {"timer_done": (320, 62), "level": (250, 44), "notify": (370, 66), "net": (310, 52),
                    "download": (350, 58), "clip": (340, 52), "reminder": (370, 100), "meeting": (370, 70),
                    "saver": (360, 60)
                    }.get(kind, (330, 60))
        else:
            w, h = 384, 176
            if self.page == "weather":
                w, h = 384, 190
        w, h = w * k, h * k
        r = min(h / 2, 38 * k)
        return w, h, r

    def refresh(self):
        """Re-read the state and start whatever animation the change needs."""
        now = mono()
        self.state.tick(now)
        v = self.state.view(now)
        old_mode = self.view.mode
        self.view = v
        if v.mode == ALERT and v.alert is not self.alert_seen:
            self._on_alert_start(v.alert, now)
        if v.mode != ALERT:
            self.alert_seen = None if v.mode != HIDDEN else self.alert_seen
        if v.mode == EXPANDED and old_mode != EXPANDED:
            self._pick_page()
        if v.mode != EXPANDED and self.editing:
            self._end_edit()
        key = self._content_key(v)
        if key != self.content_key:
            if self.content_key is None or self.fade.value <= 0.01:
                self._swap_content(key, v)
            else:
                self.pending_key = key
                self.fade.to(0.0, 0.06 if not self.reduced else 0.1)
        else:
            self.content_view = v
            self.pending_key = None
            if self.fade.target < 1:
                self.fade.to(1.0, 0.16)
        w, h, r = self._target_geom(v)
        second = self.state.second_activity() if v.mode == COMPACT else None
        self.second_key = second.key if second else None
        b = h if second else 0.0
        if self.reduced:
            self.springs.snap(w=w, h=h, r=r, b=b)
        else:
            self.springs.set_targets(w=w, h=h, r=r, b=b)
        self.charlie.set_mood(self._mood(v))
        self._sync_timers()
        self._sync_click_through()
        dl = self.state.next_deadline(now)
        if dl is not None:
            self.deadline.start(max(20, int((dl - now) * 1000) + 10))
        else:
            self.deadline.stop()
        self._kick()
        self.update()

    def _swap_content(self, key, v):
        self.content_key = key
        self.content_view = v
        self.pending_key = None
        self.fade.to(1.0, 0.18 if not self.reduced else 0.15)

    def _on_alert_start(self, alert, now):
        self.alert_seen = alert
        if alert.kind == "timer_done":
            self.charlie.start_jump(now, alert.duration)
            if not alert.data.get("sound_played") or now - alert.data.get("played_at", 0) > 1.0:
                self._sound("timer", "bark")
            QTimer.singleShot(1800, lambda: self.view.alert is alert and self._sound("timer", "bark"))
        elif alert.kind == "low_battery":
            self._sound("low_battery", "whine")
        elif alert.kind == "charger" and alert.data.get("plugged"):
            self._sound("charger", "bark")

    def _pick_page(self):
        has_media = self.features.get("media", True) and bool(self.sessions)
        top = self.state.top_activity()
        if top and top.kind in ("timer", "stopwatch"):
            self.page = "timer"
            self.timer_mode = "stopwatch" if top.kind == "stopwatch" else self.timer_mode
        elif has_media:
            self.page = "media"
        else:
            self.page = "timer" if self.features.get("timer", True) else "media"

    def _mood(self, v):
        if v.mode == ALERT and v.alert:
            a = v.alert
            if a.kind == "timer_done":
                return "timer_done"
            if a.kind == "low_battery":
                return "low"
            if a.kind == "charger":
                return "charging" if a.data.get("plugged") else "unplugged"
            if a.kind == "saver":
                return "sleep" if a.data.get("on") else "awake"
            if a.kind in ("notify", "meeting", "reminder", "net", "download", "clip"):
                return "alert"
        if v.mode in (LINE, IDLE, HIDDEN):
            return "sleep"
        if v.mode == EXPANDED:
            if self.page == "timer":
                pomo = self.timer_info.get("pomo")
                if pomo and pomo.get("phase") == "break" and self.timer_info.get("active"):
                    return "sleep"
                return "timer" if self.timer_info.get("active") else "awake"
            if self.page == "weather":
                return "awake"
            s = self._expanded_session()
            if not s:
                return "awake"
            return self._media_mood(s)
        act = v.activity
        if act and act.kind == "call":
            return "call"
        if act and act.kind in ("timer", "stopwatch"):
            pomo = self.timer_info.get("pomo")
            return "sleep" if (act.kind == "timer" and pomo and pomo.get("phase") == "break") else "timer"
        if act and act.kind == "media":
            s = self.sessions.get(act.data.get("key"))
            if s:
                return self._media_mood(s)
        return "awake"

    @staticmethod
    def _media_mood(s):
        playing = s["status"] == PLAYING
        if s["kind"] == "video":
            return "video_play" if playing else "video_pause"
        return "music_play" if playing else "music_pause"

    def _sync_timers(self):
        visible = self.isVisible() and self.view.mode not in (LINE, HIDDEN)
        if visible and self.low_power and not self.charlie.busy(mono()):
            self.slow.stop()  # low-power mode: Charlie holds still (redrawn only when something changes)
        elif visible:
            iv = self.charlie.interval_ms()
            if self.slow.interval() != iv or not self.slow.isActive():
                self.slow.start(iv)
        else:
            self.slow.stop()
        need_clock = visible and self.view.mode in (COMPACT, EXPANDED) and (
            self.timer_info.get("running") or (self.timer_info.get("sw") or {}).get("running")
            or any(s["status"] == PLAYING for s in self.sessions.values()))
        if need_clock and not self.clock_tick.isActive():
            self.clock_tick.start()
        elif not need_clock:
            self.clock_tick.stop()
        if self.view.mode == EXPANDED:
            if not self.outside_poll.isActive():
                self.prev_buttons = True  # ignore the click that opened the card
                self.outside_poll.start()
        else:
            self.outside_poll.stop()

    def _kick(self):
        if not self.fast.isActive():
            self._last_step = time.perf_counter()
            self.fast.start()

    def _needs_fast(self, now):
        if not self.springs.at_rest() or not self.fade.at_rest() or self.pending_key:
            return True
        if self.charlie.busy(now):
            return True
        a = self.view.alert
        if a and a.kind == "charger" and a.data.get("plugged") and now - a.started < 1.4:
            return True
        return False

    def _step(self):
        t = time.perf_counter()
        dt = t - self._last_step
        self._last_step = t
        self.springs.step(dt)
        self.fade.step(dt)
        if self.pending_key and self.fade.value <= 0.0:
            self._swap_content(self.pending_key, self.view)
        if not self._needs_fast(mono()):
            self.fast.stop()
        self.update()

    def _slow_tick(self):
        self.charlie.advance()
        self.update()

    # ================= polls =================
    def _env_poll(self):
        """Every 1.5 s: foreground app (for videos) and full-screen detection. Cheap Win32 calls only."""
        try:
            fg = user32.GetForegroundWindow()
            own = self.hwnd()
            if fg and fg != own:
                exe = exe_of(fg)
                if exe != self.fg_exe:
                    self.fg_exe = exe
                    if self.media_key:
                        self._update_media()
            mon = user32.MonitorFromWindow(own, 2)
            fs = (fg != own) and (is_fullscreen(fg, mon) or presentation_busy())
        except Exception:
            fs = False
        if fs != self.fs_hidden:
            self.fs_hidden = fs
            self._apply_hidden()

    def _popup_poll(self):
        """Every 0.4 s: step aside for a few seconds when another app's pop-up appears where the pill is
        (NitroSense's "Balanced mode" / "System mode resumed" messages, tooltips, menus...)."""
        if not self.settings["avoid_popups"] or self.fs_hidden or self.user_hidden:
            self.popup_seen = None
            if self.popup_hidden:
                self.popup_hidden = False
                self._apply_hidden()
            return
        try:
            area = self._pill_screen_rect()
            found = find_popups_over(area, os.getpid())
        except Exception:
            return
        now = mono()
        if self.popup_seen is None:  # first look: whatever is already there is not a new pop-up
            self.popup_seen = {h: -1e9 for h in found}
        else:
            self.popup_seen = {h: self.popup_seen.get(h, now) for h in found}
        want = (self.view.mode != EXPANDED or self.popup_hidden) and any(
            now - t < POPUP_STEP_ASIDE for t in self.popup_seen.values())
        if want != self.popup_hidden:
            self.popup_hidden = want
            self._apply_hidden()

    def _pill_screen_rect(self):
        """The pill's area on screen in physical pixels, with a small margin."""
        r = wintypes.RECT()
        user32.GetWindowRect(self.hwnd(), ctypes.byref(r))
        dpr = self.devicePixelRatioF()
        pr = self._pill_rect()
        m = 6 * dpr
        return (r.left + pr.left() * dpr - m, r.top + pr.top() * dpr - m,
                r.left + pr.right() * dpr + m, r.top + pr.bottom() * dpr + m)

    def _apply_hidden(self):
        hidden = self.fs_hidden or self.user_hidden
        self.state.set_hidden(hidden or self.popup_hidden)  # messages wait while Charlie steps aside
        if hidden or self.popup_hidden:
            self.hide()
        elif not self.isVisible():
            self.show()
        self.refresh()

    def set_user_hidden(self, on):
        self.user_hidden = on
        self.settings["visible"] = not on
        self._apply_hidden()

    def _pill_rect(self):
        w, h = self.springs["w"], self.springs["h"]
        return QRectF(self.width() / 2 - w / 2, PAD_TOP * self.k, w, h)

    def _hover_poll(self):
        """In line mode the window ignores the mouse, so hover is detected by position."""
        p = QCursor.pos()
        r = self._pill_rect().adjusted(-10, -PAD_TOP * self.k, 10, 8)
        inside = r.contains(QPointF(p - self.pos()))
        if inside and not self.state.hover:
            self.hover_poll_owner = True
            self.state.set_hover(True)
            self.refresh()
        elif not inside and self.hover_poll_owner:
            self.hover_poll_owner = False
            self.state.set_hover(False)
            self.refresh()
        elif not self.hover_poll_owner and self.view.mode != LINE:
            self.hover_poll.stop()

    def _outside_poll(self):
        """While the card is open: a click anywhere outside it collapses it."""
        down = bool(user32.GetAsyncKeyState(0x01) & 0x8000) or bool(user32.GetAsyncKeyState(0x02) & 0x8000)
        if down and not self.prev_buttons:
            p = QPointF(QCursor.pos() - self.pos())
            if not self._pill_rect().contains(p) and not self.charlie_rect.contains(p):
                self.collapse()
        self.prev_buttons = down

    # ================= input =================
    def enterEvent(self, e):
        self.hover_poll_owner = False
        self.state.set_hover(True)
        self.refresh()

    def leaveEvent(self, e):
        self.hot = None
        self.unsetCursor()
        if self.dragging or self.scrub:
            return
        self.state.set_hover(False)
        self.refresh()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            zone = self._zone_at(e.position())
            if zone and zone[0] == "media" and zone[1] == "seek":
                self.scrub = {"key": zone[2], "bar": zone[3], "frac": self._bar_frac(zone[3], e.position())}
                self.update()
                return
            self.mouse_down = (e.globalPosition().toPoint(), self.pos())
            self.dragging = False

    def _bar_frac(self, bar, p):
        return min(1.0, max(0.0, (p.x() - bar.left()) / max(1.0, bar.width())))

    def mouseMoveEvent(self, e):
        p = e.position()
        if self.scrub:
            self.scrub["frac"] = self._bar_frac(self.scrub["bar"], p)
            self.update()
            return
        if self.mouse_down and e.buttons() & Qt.LeftButton:
            start, wpos = self.mouse_down
            d = e.globalPosition().toPoint() - start
            if self.dragging or abs(d.x()) + abs(d.y()) > 6:
                self.dragging = True
                self.move(wpos + d)
            return
        hot = self._zone_at(p)
        if hot != self.hot:
            self.hot = hot
            self.setCursor(Qt.PointingHandCursor if hot else Qt.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.RightButton:
            return
        if self.scrub and e.button() == Qt.LeftButton:
            sc, self.scrub = self.scrub, None
            s = self.sessions.get(sc["key"])
            if s and s["duration"] > 0:
                target = sc["frac"] * s["duration"]
                self._host_cmd("media", "seek", key=s["key"], seconds=target)
                s["position"], s["stamp"] = target, time.time()  # show it there until the app confirms
            self.update()
            return
        if e.button() != Qt.LeftButton:
            return
        if self.dragging:
            self.dragging = False
            self.mouse_down = None
            r = self._pill_rect()
            self.settings["position"] = [int(self.x() + r.center().x()), int(self.y())]
            return
        self.mouse_down = None
        p = e.position()
        zone = self._zone_at(p)
        if zone:
            self._do(zone, p)
            self.update()
            return
        if self.charlie_rect.contains(p):  # happy wiggle; a collapsed pill still expands
            self.charlie.wiggle(mono())
            self._count_pet()
            self._kick()
            if self.view.mode == EXPANDED:
                self.update()
                return
        if self.view.mode in (IDLE, COMPACT, LINE, ALERT):
            if self.view.mode == ALERT:
                self.state.dismiss_alert()
            self.expand()
        self.update()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton and self.charlie_rect.contains(e.position()):
            self._trick_n = getattr(self, "_trick_n", 0) + 1
            self.charlie.trick(mono(), "spin" if self._trick_n % 2 else "roll")
            self._kick()

    def set_clipboard_watch(self, on):
        cb = QGuiApplication.clipboard()
        try:
            cb.dataChanged.disconnect(self._on_clip)
        except (RuntimeError, TypeError):
            pass
        if on:
            cb.dataChanged.connect(self._on_clip)

    def _on_clip(self):
        text = QGuiApplication.clipboard().text()
        if text.strip():
            self.state.push_alert("clip", 1.8, {"text": text[:200]})  # shown once, never stored
            self.refresh()

    def update_low_power(self):
        """Turn Charlie's low-power mode on or off (setting + Energy Saver + battery level)."""
        from providers.battery import low_power_wanted
        lp = low_power_wanted(self.settings["low_power"], self.battery, self.settings["low_power_level"])
        if lp == self.low_power:
            return
        self.low_power = lp
        self.reduced = self.charlie.reduced_motion = self.sys_reduced or lp
        self.popup_poll.setInterval(1000 if lp else 400)
        self.hover_poll.setInterval(250 if lp else 120)
        self._host_cmd("notifications", "configure", interval=5.0 if lp else 2.0)
        self._host_cmd("weather", "pause", on=lp)
        self.refresh()

    def _leaf(self, p, c, s, color):
        path = QPainterPath()
        path.moveTo(c.x() - s * 0.9, c.y() + s * 0.9)
        path.cubicTo(c.x() - s * 1.0, c.y() - s * 0.6, c.x() + s * 0.2, c.y() - s * 1.0, c.x() + s * 0.95, c.y() - s * 0.95)
        path.cubicTo(c.x() + s * 1.0, c.y() + s * 0.1, c.x() + s * 0.2, c.y() + s * 1.0, c.x() - s * 0.9, c.y() + s * 0.9)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawPath(path)
        p.setPen(QPen(BG, max(1.0, s * 0.18)))
        p.drawLine(QPointF(c.x() - s * 0.7, c.y() + s * 0.7), QPointF(c.x() + s * 0.6, c.y() - s * 0.6))
        p.setPen(Qt.NoPen)

    def _sound(self, event, name):
        if self.settings["sound_events"].get(event, True):
            self.sounds.play(name)

    def set_theme(self, name):
        apply_theme(name)
        self.update()

    def _count_pet(self):
        import datetime
        pets = dict(self.settings["pets"])
        today = datetime.date.today().isoformat()
        if pets.get("day") != today:
            pets.update(day=today, count=0)
        pets["count"] = pets.get("count", 0) + 1
        pets["total"] = pets.get("total", 0) + 1
        self.settings["pets"] = pets

    def keyPressEvent(self, e):
        key = e.key()
        if key == Qt.Key_Escape:
            self.collapse()
            return
        field = self.editing
        if not field:
            return
        txt = self.edit_texts[field]
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self._start_custom()
            return
        if key == Qt.Key_Backspace:
            txt = txt[:-1]
        else:
            ch = e.text()
            if field == "timer":
                ch = ch.lower()
                if ch and ch in "0123456789:hms. " and len(txt) < 9:
                    txt += ch
            elif ch and ch.isprintable() and len(txt) < 300:
                txt += ch
        self.edit_texts[field] = txt[:300]
        self.edit_error = False
        self.update()

    def changeEvent(self, e):
        if e.type() == e.Type.ActivationChange and not self.isActiveWindow() and self.editing:
            self._end_edit(restore_focus=False)
        super().changeEvent(e)

    def expand(self):
        self.state.expand()
        self.refresh()

    def collapse(self):
        self._end_edit()
        self.state.collapse()
        self.refresh()

    def _zone_at(self, p):
        for rect, action in reversed(self.zones):
            if rect.contains(p):
                return action
        return None

    def _do(self, action, p):
        kind = action[0]
        if kind == "saver_settings":
            try:
                os.startfile("ms-settings:batterysaver")
            except OSError:
                pass
            self.collapse()
            return
        if kind == "swap":
            self.state.prefer(action[1])
            self.refresh()
            return
        if kind == "tmode":
            self.timer_mode = action[1]
            self._end_edit()
            return
        if kind == "sw":
            self._host_cmd("timer", "sw_" + action[1])
            return
        if kind == "pomo":
            pm = self.settings["pomodoro"]
            self._host_cmd("timer", "pomodoro", work=pm["work"], brk=pm["brk"])
            return
        if kind == "reminder":
            if action[1] == "snooze":
                self._host_cmd("reminders", "snooze", id=action[2], minutes=10)
            self.state.dismiss_alert()
            self.refresh()
            return
        if kind == "download":
            try:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(action[1])])
            except OSError:
                pass
            self.state.dismiss_alert()
            self.refresh()
            return
        if kind == "page":
            self.page = action[1]
            self._end_edit()
            self.refresh()
        elif kind == "media":
            s = self.sessions.get(action[2]) if len(action) > 2 else None
            if action[1] == "open" and s:
                from appwindow import open_session_app
                if open_session_app(s["app"], s["title"]):
                    self.collapse()
            elif s:
                self._host_cmd("media", action[1], key=s["key"])
        elif kind == "timer":
            if action[1] == "start":
                self._host_cmd("timer", "start", seconds=action[2])
            elif action[1] == "custom":
                self._start_custom()
            elif action[1] == "edit":
                self._begin_edit("timer")
            else:
                self._host_cmd("timer", action[1])

    # ---- the one place that may take keyboard focus: the custom timer box ----
    def _begin_edit(self, field):
        if self.editing == field:
            return
        if not self.editing:
            self.prev_fg = user32.GetForegroundWindow()
            self._set_exstyle(remove=WS_EX_NOACTIVATE)
            user32.SetForegroundWindow(self.hwnd())
            self.activateWindow()
            self.setFocus()
        self.editing = field
        self.update()

    def _end_edit(self, restore_focus=True):
        if not self.editing:
            return
        self.editing = None
        self._set_exstyle(add=WS_EX_NOACTIVATE)
        self.clearFocus()
        if restore_focus and user32.GetForegroundWindow() == self.hwnd() and self.prev_fg:
            user32.SetForegroundWindow(self.prev_fg)
        self.prev_fg = None
        self.update()

    def _start_custom(self):
        txt = self.edit_texts["timer"]
        secs = parse_duration(txt)
        if not secs:
            self.edit_error = True
            self.update()
            return
        self.settings["last_custom_minutes"] = txt
        self._end_edit()
        self._host_cmd("timer", "start", seconds=secs)

    # ================= drawing =================
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        rect = self._pill_rect()
        w, h, r = rect.width(), rect.height(), max(0.0, min(self.springs["r"], rect.height() / 2, rect.width() / 2))
        if w < 1 or h < 1:
            return
        path = QPainterPath()
        path.addRoundedRect(rect, r, r)
        p.fillPath(path, BG)
        if h > 8:
            p.setPen(QPen(EDGE, 1))
            p.drawPath(path)
        self.zones = []
        self.charlie_rect = QRectF()
        now = mono()
        key = self.content_key
        if key and self.fade.value > 0.001 and key[0] not in (LINE, HIDDEN):
            p.save()
            p.setClipPath(path)
            p.setOpacity(self.fade.value)
            try:
                self._draw_content(p, rect, key, self.content_view or self.view, now)
            except Exception:
                log.exception("draw failed")
            p.restore()
            a = (self.content_view or self.view).alert
            if key[0] == "alert" and a and a.kind == "timer_done":
                p.save()
                p.setOpacity(self.fade.value)
                self._draw_charlie(p, self._alert_charlie_box(rect), "left", allow_outside=True, now=now)
                p.restore()
        x_after = rect.right()
        bw = self.springs["b"]
        if bw > 1 and self.second_key:
            br = QRectF(rect.right() + 8 * self.k, rect.top(), bw, rect.height())
            bpath = QPainterPath()
            rr = min(br.height(), br.width()) / 2
            bpath.addRoundedRect(br, rr, rr)
            p.fillPath(bpath, BG)
            p.setPen(QPen(EDGE, 1))
            p.drawPath(bpath)
            act = self.state.activities.get(self.second_key)
            if act and bw > br.height() * 0.6:
                p.save()
                p.setClipPath(bpath)
                p.setOpacity(min(1.0, bw / br.height()))
                self._draw_bubble(p, br, act, now)
                p.restore()
                self.zones.append((br, ("swap", self.second_key)))
            x_after = br.right()
        dots = [c for on, c in ((self.privacy.get("camera"), GREEN_DOT), (self.privacy.get("mic"), ORANGE_DOT)) if on]
        if dots and self.features.get("privacy", True):
            p.setPen(Qt.NoPen)
            cy = rect.center().y()
            for i, col in enumerate(dots):
                p.setBrush(col)
                p.drawEllipse(QPointF(x_after + (7 + 9 * i) * self.k, cy), 3.2 * self.k, 3.2 * self.k)
        p.end()

    # ---- helpers ----
    def font(self, px, weight=QFont.Normal):
        f = QFont(FONT)
        f.setPixelSize(max(6, int(px * self.k)))
        f.setWeight(weight)
        return f

    def _text(self, p, x, y, w, text, px, color, weight=QFont.Normal, align=Qt.AlignLeft):
        f = self.font(px, weight)
        p.setFont(f)
        p.setPen(color)
        fm = QFontMetricsF(f)
        t = fm.elidedText(text or "", Qt.ElideRight, max(0, w))
        p.drawText(QRectF(x, y, w, fm.height()), align | Qt.AlignVCenter, t)
        return fm.height()

    def _draw_charlie(self, p, box, align="left", allow_outside=False, now=None):
        """Charlie at a whole-number scale in physical pixels, snapped to the pixel grid."""
        now = mono() if now is None else now
        look, dx, dy, out = self.charlie.look(now)
        dpr = self.devicePixelRatioF()
        pose = look.get("pose", "sit")
        s = pick_scale(box.height() * dpr, pose)
        while s > 1 and (32 * s + 2) > box.width() * dpr:
            s -= 1
        img = sprite_image(s, **look)
        iw, ih = img.width(), img.height()
        if align == "center":
            px = box.center().x() * dpr - iw / 2
        elif align == "right":
            px = box.right() * dpr - iw
        else:
            px = box.left() * dpr
        py = box.center().y() * dpr - ih / 2
        if out > 0 and allow_outside:  # finished-timer jump: below the pill
            below = (self._pill_rect().bottom() + 8 * self.k) * dpr
            py = py + (below - py) * out
        px = round(px + dx * s)
        py = round(py + dy * s)
        p.save()
        p.setRenderHint(QPainter.SmoothPixmapTransform, False)
        p.setRenderHint(QPainter.Antialiasing, False)
        p.scale(1 / dpr, 1 / dpr)
        p.drawImage(int(px), int(py), img)
        p.restore()
        self.charlie_rect = QRectF(px / dpr, py / dpr, iw / dpr, ih / dpr)

    def _chip(self, p, rect, label, action, px=12, color=WHITE, fill=None, enabled=True):
        hot = self.hot == action and enabled
        p.setPen(Qt.NoPen)
        p.setBrush(fill or (CHIP_HOT if hot else CHIP))
        p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        self._text(p, rect.left(), rect.top() + (rect.height() - QFontMetricsF(self.font(px)).height()) / 2,
                   rect.width(), label, px, color if enabled else DIM, QFont.DemiBold, Qt.AlignHCenter)
        if enabled:
            self.zones.append((rect, action))

    def _icon(self, p, kind, c, size, color, action=None, enabled=True):
        """Simple geometric transport icons (play, pause, previous, next)."""
        hot = action is not None and self.hot == action and enabled
        if hot:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 30))
            p.drawEllipse(c, size * 0.95, size * 0.95)
        col = color if enabled else DIM
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        s = size * 0.5
        if kind == "play":
            path = QPainterPath()
            path.moveTo(c.x() - s * 0.55, c.y() - s * 0.75)
            path.lineTo(c.x() + s * 0.8, c.y())
            path.lineTo(c.x() - s * 0.55, c.y() + s * 0.75)
            path.closeSubpath()
            p.drawPath(path)
        elif kind == "pause":
            bw = s * 0.42
            p.drawRoundedRect(QRectF(c.x() - s * 0.6, c.y() - s * 0.72, bw, s * 1.44), 1.5, 1.5)
            p.drawRoundedRect(QRectF(c.x() + s * 0.6 - bw, c.y() - s * 0.72, bw, s * 1.44), 1.5, 1.5)
        elif kind in ("next", "prev"):
            sg = 1 if kind == "next" else -1
            for off in (-0.55, 0.25):
                path = QPainterPath()
                x0 = c.x() + sg * off * s * 1.0
                path.moveTo(x0 - sg * s * 0.4, c.y() - s * 0.6)
                path.lineTo(x0 + sg * s * 0.45, c.y())
                path.lineTo(x0 - sg * s * 0.4, c.y() + s * 0.6)
                path.closeSubpath()
                p.drawPath(path)
            p.drawRect(QRectF(c.x() + sg * s * 0.72 - (0 if sg > 0 else s * 0.16), c.y() - s * 0.6, s * 0.16, s * 1.2))
        if action is not None and enabled:
            self.zones.append((QRectF(c.x() - size, c.y() - size, size * 2, size * 2), action))

    def _art(self, p, rect, key, radius):
        img = self.thumbs.get(key)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        p.save()
        p.setClipPath(path, Qt.IntersectClip)
        if img is not None:
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            src = QRectF(img.rect())
            # cover-crop to the square
            side = min(src.width(), src.height())
            src = QRectF(src.center().x() - side / 2, src.center().y() - side / 2, side, side)
            p.drawImage(rect, img, src)
        else:  # missing art: a calm placeholder with a note glyph
            p.fillRect(rect, QColor(44, 44, 50))
            p.setPen(QPen(GREY, max(1.2, rect.width() / 18)))
            cx, cy, s = rect.center().x(), rect.center().y(), rect.width() * 0.22
            p.setBrush(GREY)
            p.drawEllipse(QPointF(cx - s * 0.5, cy + s * 0.7), s * 0.38, s * 0.3)
            p.drawLine(QPointF(cx - s * 0.12, cy + s * 0.7), QPointF(cx - s * 0.12, cy - s * 0.9))
            p.drawLine(QPointF(cx - s * 0.12, cy - s * 0.9), QPointF(cx + s * 0.7, cy - s * 0.6))
        p.restore()

    def _bars(self, p, x, cy, height, playing, color, now):
        """Decorative equaliser bars. They do not follow the real audio."""
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        bw, gap = 3 * self.k, 2.2 * self.k
        t = self.charlie.frame * 0.125
        for i in range(4):
            if playing:
                v = 0.3 + 0.7 * abs(math.sin(t * (2.1 + i * 0.7) + i * 1.3))
            else:
                v = 0.18
            bh = max(2.5 * self.k, height * v)
            p.drawRoundedRect(QRectF(x + i * (bw + gap), cy - bh / 2, bw, bh), bw / 2, bw / 2)

    def _ring(self, p, c, radius, frac, color, width=None):
        width = width or 3 * self.k
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 40), width))
        p.drawEllipse(c, radius, radius)
        pen = QPen(color, width)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        r = QRectF(c.x() - radius, c.y() - radius, radius * 2, radius * 2)
        p.drawArc(r, 90 * 16, -int(360 * 16 * max(0.0, min(1.0, 1 - frac))))

    def _battery_icon(self, p, x, cy, w, frac, color, plugged=False):
        h = w * 0.5
        body = QRectF(x, cy - h / 2, w, h)
        p.setPen(QPen(GREY, max(1.0, w / 16)))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(body, h * 0.25, h * 0.25)
        p.setPen(Qt.NoPen)
        p.setBrush(GREY)
        p.drawRoundedRect(QRectF(body.right() + w * 0.04, cy - h * 0.2, w * 0.07, h * 0.4), 1, 1)
        inner = body.adjusted(w * 0.08, w * 0.08, -w * 0.08, -w * 0.08)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(inner.left(), inner.top(), inner.width() * max(0.04, min(1, frac)), inner.height()),
                          h * 0.15, h * 0.15)
        if plugged:  # small lightning bolt
            p.setBrush(WHITE)
            b = QPainterPath()
            bx, by, s = body.center().x(), cy, h * 0.42
            b.moveTo(bx + s * 0.2, by - s); b.lineTo(bx - s * 0.45, by + s * 0.12); b.lineTo(bx, by + s * 0.12)
            b.lineTo(bx - s * 0.2, by + s); b.lineTo(bx + s * 0.45, by - s * 0.12); b.lineTo(bx, by - s * 0.12)
            b.closeSubpath()
            p.drawPath(b)

    def _media_pos(self, s):
        pos = s["position"]
        if s["status"] == PLAYING and s.get("stamp"):
            pos += max(0.0, time.time() - s["stamp"]) * s.get("rate", 1.0)
        return max(0.0, min(pos, s["duration"])) if s["duration"] > 0 else 0.0

    def _expanded_session(self):
        key = self.media_key or self.selector.latest()
        if key not in self.sessions and self.sessions:
            key = next(iter(self.sessions))
        return self.sessions.get(key)

    # ---- content per state ----
    def _draw_content(self, p, R, key, v, now):
        k = self.k
        mode = key[0]
        if mode == IDLE:
            wx = self.weather if self.features.get("weather") else None
            if wx:
                self._draw_charlie(p, R.adjusted(14 * k, 3 * k, -64 * k, -3 * k), "left", now=now)
                self._weather_icon(p, QPointF(R.right() - 50 * k, R.center().y()), 7 * k, wx["icon"], wx["is_day"])
                self._text(p, R.right() - 42 * k, R.top() + 7 * k, 34 * k, f"{wx['temp']:.0f}°", 13, WHITE, QFont.DemiBold)
            else:
                self._draw_charlie(p, R.adjusted(8 * k, 3 * k, -8 * k, -3 * k), "center", now=now)
            return
        if mode == "compact":
            self._draw_compact(p, R, key, v, now)
        elif mode == "alert":
            self._draw_alert(p, R, v.alert or self.alert_seen, now)
        elif mode == "expanded":
            self._draw_expanded(p, R, now)

    def _draw_compact(self, p, R, key, v, now):
        k = self.k
        cbox = QRectF(R.left() + R.height() * 0.32, R.top() + 2 * k, 60 * k, R.height() - 4 * k)
        self._draw_charlie(p, cbox, "left", now=now)
        after = self.charlie_rect.right() + 8 * k
        right = R.right() - R.height() * 0.38
        cy = R.center().y()
        if key[1] == "call":
            act = (v.activity if v and v.activity else self.view.activity)
            d = act.data if act else {}
            self._text(p, after, cy - 17 * k, right - after - 40 * k, d.get("app", "Call"), 11, GREY, QFont.DemiBold)
            self._text(p, after, cy - 2 * k, right - after - 40 * k, d.get("caller", "Incoming call"), 14, WHITE, QFont.DemiBold)
            pulse = 0.55 + 0.45 * abs(math.sin(now * 3))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(52, 199, 89, int(255 * pulse)))
            p.drawEllipse(QPointF(right - 10 * k, cy), 11 * k, 11 * k)
            self._phone_icon(p, QPointF(right - 10 * k, cy), 6 * k)
            return
        if key[1] == "stopwatch":
            sw = self.timer_info.get("sw") or {}
            el = self._sw_elapsed()
            col = GREEN if sw.get("running") else AMBER
            self._ring(p, QPointF(right - 9 * k, cy), 9 * k, (el % 60) / 60, col, 2.6 * k)
            self._text(p, right - 104 * k, cy - 9 * k, 80 * k, fmt_clock(el), 15, col, QFont.DemiBold, Qt.AlignRight)
            return
        if key[1] == "timer":
            t = self.timer_info
            ring_r = 9 * k
            c = QPointF(right - ring_r, cy)
            col = AMBER if t.get("paused") else GREEN
            self._ring(p, c, ring_r, t.get("progress", 0), col, 2.6 * k)
            rem = t.get("remaining", 0)
            if t.get("running"):
                rem = max(0, rem - (now - self._timer_stamp(t)))
            self._text(p, c.x() - ring_r - 86 * k, cy - 9 * k, 80 * k, fmt_clock(rem), 15, col, QFont.DemiBold, Qt.AlignRight)
            return
        act = v.activity if v and v.activity else self.view.activity
        s = self.sessions.get(act.data.get("key")) if act else None
        if not s:
            return
        playing = s["status"] == PLAYING
        if key[2] == "video":
            # title and play/pause
            c = QPointF(right - 8 * k, cy)
            self._icon(p, "pause" if playing else "play", c, 13 * k, WHITE, ("media", "play_pause", s["key"]),
                       s["can"].get("play_pause", True))
            x = after
            self._text(p, x, cy - 9 * k, c.x() - 16 * k - x, s["title"] or s["app_name"], 13, WHITE, QFont.DemiBold)
        else:
            art = QRectF(after, cy - 13 * k, 26 * k, 26 * k)
            self._art(p, art, s["key"], 6 * k)
            col = self.accent.get(s["key"], QColor(140, 230, 170))
            self._bars(p, right - 20 * k, cy, 16 * k, playing, col, now)

    def _timer_stamp(self, t):
        return t.get("_mono", mono())

    def _alert_charlie_box(self, R):
        k = self.k
        return QRectF(R.left() + R.height() * 0.36, R.top() + 4 * k, 70 * k, R.height() - 8 * k)

    def _draw_alert(self, p, R, a, now):
        if not a:
            return
        k = self.k
        cbox = self._alert_charlie_box(R)
        if a.kind != "timer_done":  # the finished-timer Charlie is drawn unclipped so he can jump out
            self._draw_charlie(p, cbox, "left", now=now)
        x = cbox.right() + 8 * k
        if a.kind == "level":
            x = self.charlie_rect.right() + 12 * k
        more = self.state.waiting() if a.kind not in ("level", "clip") else 0
        if more:  # "+2": more messages are waiting; each gets its own turn
            f = self.font(10, QFont.DemiBold)
            label = f"+{more}"
            bw = QFontMetricsF(f).horizontalAdvance(label) + 12 * k
            badge = QRectF(R.right() - bw - 14 * k, R.top() + 8 * k, bw, 16 * k)
            p.setPen(Qt.NoPen)
            p.setBrush(CHIP_HOT)
            p.drawRoundedRect(badge, 8 * k, 8 * k)
            self._text(p, badge.left(), badge.top() + 1 * k, badge.width(), label, 10, WHITE, QFont.DemiBold, Qt.AlignHCenter)
        cy = R.center().y()
        tw = R.right() - x - 24 * k
        if a.kind == "timer_done" and a.data.get("pomodoro"):
            brk = a.data["pomodoro"] == "break"
            self._text(p, x, cy - 19 * k, tw, "Break time!" if brk else "Back to focus", 17, WHITE, QFont.Bold)
            self._text(p, x, cy + 2 * k, tw, f"Focus sessions done: {a.data.get('count', 0)}", 12, GREY)
        elif a.kind == "timer_done":
            mins = a.data.get("total", 0) / 60
            sub = (f"{mins:g} min timer finished" if mins >= 1 else f"{int(a.data.get('total', 0))} s timer finished")
            if a.data.get("late"):
                sub = "Finished while you were away"
            self._text(p, x, cy - 19 * k, tw, "Time's up!", 17, WHITE, QFont.Bold)
            self._text(p, x, cy + 2 * k, tw, sub, 12, GREY)
        elif a.kind == "charger":
            pct = a.data.get("percent") or 0
            plugged = a.data.get("plugged")
            frac = pct / 100
            if plugged:
                frac *= min(1.0, (now - a.started) / 1.2)
            col = GREEN if plugged else (RED if pct <= 20 else WHITE)
            self._text(p, x, cy - 19 * k, tw, "Charging" if plugged else "On battery", 16, WHITE, QFont.DemiBold)
            self._text(p, x, cy + 2 * k, tw, f"{pct}%", 13, col, QFont.DemiBold)
            self._battery_icon(p, R.right() - 64 * k, cy, 36 * k, frac, col, plugged)
        elif a.kind == "saver":
            on = a.data.get("on")
            self._leaf(p, QPointF(x + 7 * k, cy - 10 * k), 7 * k, LEAF if on else GREY)
            self._text(p, x + 20 * k, cy - 19 * k, tw - 90 * k, "Energy Saver " + ("on" if on else "off"), 16, WHITE,
                       QFont.DemiBold)
            sub = ("Charlie is saving power too" if self.low_power else "Windows is saving power") if on else "Back to normal"
            self._text(p, x, cy + 2 * k, tw - 80 * k, sub, 12, LEAF if on else GREY)
            self._chip(p, QRectF(R.right() - 92 * k, cy - 13 * k, 70 * k, 26 * k), "Settings", ("saver_settings",), 11)
        elif a.kind == "low_battery":
            pct = a.data.get("percent") or 0
            self._text(p, x, cy - 19 * k, tw, "Battery low", 16, WHITE, QFont.DemiBold)
            self._text(p, x, cy + 2 * k, tw, f"{pct}% left - plug in soon", 12, RED)
            self._battery_icon(p, R.right() - 64 * k, cy, 36 * k, pct / 100, RED)
        else:
            self._draw_alert_more(p, R, a, x, cy, tw, now)

    def _draw_expanded(self, p, R, now):
        k = self.k
        L, T = R.left() + 18 * k, R.top() + 14 * k
        # header: page tabs + battery
        pages = []
        if self.features.get("media", True) and self.sessions:
            pages.append(("media", "Media"))
        if self.features.get("timer", True):
            pages.append(("timer", "Timer"))
        if self.features.get("weather") and self.settings["weather_city"]:
            pages.append(("weather", "Weather"))
        if self.page not in [pg for pg, _ in pages] and pages:
            self.page = pages[0][0]
        x = L
        for pg, label in pages:
            f = self.font(11, QFont.DemiBold)
            wlab = QFontMetricsF(f).horizontalAdvance(label) + 18 * k
            rect = QRectF(x, T, wlab, 20 * k)
            if len(pages) > 1:
                sel = pg == self.page
                self._chip(p, rect, label, ("page", pg), 11, WHITE if sel else GREY,
                           fill=CHIP_HOT if sel else (CHIP if self.hot == ("page", pg) else BG))
            else:
                self._text(p, x, T + 1 * k, wlab, label, 11, GREY, QFont.DemiBold)
            x += wlab + 6 * k
        b = self.battery
        cbox = QRectF(R.right() - 92 * k, R.top() + 8 * k, 76 * k, 56 * k)
        if b.get("has") and self.features.get("battery", True) and b.get("percent") is not None \
                and x + 80 * k < cbox.left():
            pct = b["percent"]
            col = GREEN if b.get("plugged") else (RED if pct <= 20 else WHITE)
            self._battery_icon(p, x + 6 * k, T + 10 * k, 22 * k, pct / 100, col, b.get("plugged"))
            self._text(p, x + 34 * k, T + 1 * k, 44 * k, f"{pct}%", 11, GREY, QFont.DemiBold)
            area = QRectF(x, T - 2 * k, (78 if self.low_power else 64) * k, 24 * k)
            if self.low_power:  # leaf: Charlie's low-power mode is on
                self._leaf(p, QPointF(x + 70 * k, T + 10 * k), 6 * k, LEAF)
            if self.hot == ("saver_settings",):
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 22) if BG.lightness() < 128 else QColor(0, 0, 0, 18))
                p.drawRoundedRect(area, 8 * k, 8 * k)
            self.zones.append((area, ("saver_settings",)))  # opens Windows' battery / Energy Saver page
        elif self.low_power and x + 30 * k < cbox.left():
            self._leaf(p, QPointF(x + 10 * k, T + 10 * k), 6 * k, LEAF)
        # Charlie top right
        cbox = QRectF(R.right() - 92 * k, R.top() + 8 * k, 76 * k, 56 * k)
        self._draw_charlie(p, cbox, "right", now=now)
        body = QRectF(L, T + 30 * k, R.width() - 36 * k, R.bottom() - (T + 30 * k) - 14 * k)
        pets = self.settings["pets"]
        if self.charlie.prefs.get("show_pets", True) and pets.get("count"):
            self._text(p, cbox.left() - 10 * k, cbox.bottom() - 2 * k, cbox.width() + 20 * k,
                       f"{pets['count']} pets today", 9, DIM, align=Qt.AlignHCenter)
        if self.page == "media":
            self._draw_media_page(p, body, cbox, now)
        elif self.page == "weather":
            self._draw_weather_page(p, body, cbox, now)
        else:
            self._draw_timer_page(p, body, cbox, now)

    def _draw_media_page(self, p, B, cbox, now):
        k = self.k
        s = self._expanded_session()
        if not s:
            self._text(p, B.left(), B.top() + 20 * k, B.width(), "Nothing playing", 14, GREY)
            return
        video = s["kind"] == "video"
        art = QRectF(B.left(), B.top(), 58 * k, 58 * k)
        self._art(p, art, s["key"], 10 * k)
        tx = art.right() + 12 * k
        tw = cbox.left() - tx - 4 * k
        self._text(p, tx, B.top() + 2 * k, tw, s["title"] or "Unknown title", 14, WHITE, QFont.DemiBold)
        sub = s["artist"] or (s["album"] if not video else "")
        self._text(p, tx, B.top() + 22 * k, tw, sub or s["app_name"], 12, GREY)
        tag = s["app_name"] + (" - video" if video else "")
        self._text(p, tx, B.top() + 40 * k, tw + 40 * k, tag if sub else ("Video" if video else "Music"), 11, DIM)
        # click the artwork or the title to open the app that is playing
        self.zones.append((QRectF(art.left(), art.top(), tx + tw - art.left(), art.height()), ("media", "open", s["key"])))
        if self.hot == ("media", "open", s["key"]):
            p.setPen(QPen(QColor(255, 255, 255, 70), 1.2 * k))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(art.adjusted(-1, -1, 1, 1), 10 * k, 10 * k)
        # progress
        py = B.top() + 70 * k
        can = s["can"]
        if s["duration"] > 0:
            pos = self._media_pos(s)
            scrubbing = bool(self.scrub and self.scrub["key"] == s["key"])
            if scrubbing:
                pos = self.scrub["frac"] * s["duration"]
            bar = QRectF(B.left(), py, B.width(), 4 * k)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 45))
            p.drawRoundedRect(bar, 2 * k, 2 * k)
            p.setBrush(WHITE)
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * pos / s["duration"], bar.height()), 2 * k, 2 * k)
            if can.get("seek"):
                hit = bar.adjusted(-6 * k, -8 * k, 6 * k, 8 * k)
                self.zones.append((hit, ("media", "seek", s["key"], bar)))
                if scrubbing or (self.hot and self.hot[:3] == ("media", "seek", s["key"])):
                    p.setBrush(WHITE)
                    p.drawEllipse(QPointF(bar.left() + bar.width() * pos / s["duration"], bar.center().y()),
                                  (7 if scrubbing else 5.5) * k, (7 if scrubbing else 5.5) * k)
            self._text(p, B.left(), py + 6 * k, 60 * k, fmt_clock(pos), 10, DIM)
            self._text(p, B.right() - 60 * k, py + 6 * k, 60 * k, fmt_clock(s["duration"]), 10, DIM, align=Qt.AlignRight)
        # controls: Previous/Next always work (skip, or restart / jump to the end when the app can't skip)
        cy = B.bottom() - 12 * k
        cx = B.center().x()
        playing = s["status"] == PLAYING
        self._icon(p, "pause" if playing else "play", QPointF(cx, cy), 15 * k, WHITE, ("media", "play_pause", s["key"]),
                   can.get("play_pause", True))
        for kind, off in (("prev", -54), ("next", 54)):
            enabled = can.get(kind, False) or can.get("seek", False)
            self._icon(p, kind, QPointF(cx + off * k, cy), 13 * k, WHITE, ("media", kind, s["key"]), enabled)

    def _draw_timer_page(self, p, B, cbox, now):
        k = self.k
        t = self.timer_info
        if t.get("active"):
            rem = t.get("remaining", 0)
            if t.get("running"):
                rem = max(0, rem - (now - self._timer_stamp(t)))
            frac = 1 - rem / t["total"] if t.get("total") else 0
            col = AMBER if t.get("paused") else GREEN
            c = QPointF(B.left() + 30 * k, B.top() + 34 * k)
            self._ring(p, c, 26 * k, frac, col, 5 * k)
            self._text(p, B.left() + 70 * k, B.top() + 6 * k, cbox.left() - B.left() - 70 * k, fmt_clock(rem), 32, WHITE, QFont.DemiBold)
            total = t.get("total", 0)
            lab = ("Paused - " if t.get("paused") else "") + (f"{total / 60:g} min timer" if total >= 60 else f"{int(total)} s timer")
            if t.get("pomo"):
                pm = t["pomo"]
                lab = ("Paused - " if t.get("paused") else "") + (
                    f"Focus {pm['count'] + 1}" if pm["phase"] == "work" else f"Break - {pm['count']} done")
            self._text(p, B.left() + 72 * k, B.top() + 48 * k, 200 * k, lab, 12, GREY)
            y = B.bottom() - 30 * k
            if t.get("paused"):
                self._chip(p, QRectF(B.left(), y, 110 * k, 30 * k), "Resume", ("timer", "resume"), 13)
            else:
                self._chip(p, QRectF(B.left(), y, 110 * k, 30 * k), "Pause", ("timer", "pause"), 13)
            self._chip(p, QRectF(B.left() + 120 * k, y, 110 * k, 30 * k), "Cancel", ("timer", "cancel"), 13, RED)
            return
        x = B.left()
        for mode, label in (("timer", "Timer"), ("stopwatch", "Stopwatch"), ("pomodoro", "Pomodoro")):
            wl = QFontMetricsF(self.font(10, QFont.DemiBold)).horizontalAdvance(label) + 16 * k
            sel = self.timer_mode == mode
            self._chip(p, QRectF(x, B.top() - 2 * k, wl, 18 * k), label, ("tmode", mode), 10, WHITE if sel else GREY,
                       fill=CHIP_HOT if sel else BG)
            x += wl + 4 * k
        if self.timer_mode == "stopwatch":
            self._draw_stopwatch(p, B, cbox)
            return
        if self.timer_mode == "pomodoro":
            pm = self.settings["pomodoro"]
            self._text(p, B.left(), B.top() + 26 * k, 240 * k, f"{pm['work']} min focus, {pm['brk']} min break", 15, WHITE, QFont.DemiBold)
            self._text(p, B.left(), B.top() + 48 * k, 240 * k, "Repeats until you cancel. Charlie naps on breaks.", 11, GREY)
            self._chip(p, QRectF(B.left(), B.bottom() - 32 * k, 150 * k, 32 * k), "Start focus", ("pomo", "start"), 13,
                       fill=QColor(36, 120, 70) if self.hot != ("pomo", "start") else QColor(46, 150, 88), color=QColor(255, 255, 255))
            return
        y = B.top() + 24 * k
        x = B.left()
        for m in (5, 10, 25):
            self._chip(p, QRectF(x, y, 70 * k, 32 * k), f"{m} min", ("timer", "start", m * 60), 13)
            x += 78 * k
        # custom time box (the only element that may take keyboard focus, after a click)
        y2 = B.bottom() - 32 * k
        box = QRectF(B.left(), y2, 150 * k, 32 * k)
        p.setPen(QPen(RED if self.edit_error else (QColor(120, 160, 255) if self.editing == "timer" else QColor(70, 70, 78)), 1.2 * k))
        p.setBrush(FIELD)
        p.drawRoundedRect(box, 9 * k, 9 * k)
        shown = self.edit_texts["timer"] + ("|" if self.editing == "timer" else "")
        if not self.edit_texts["timer"] and self.editing != "timer":
            self._text(p, box.left() + 12 * k, y2 + 7 * k, box.width() - 20 * k, "Custom: 7, 7:30, 1h20", 12, DIM)
        else:
            self._text(p, box.left() + 12 * k, y2 + 7 * k, box.width() - 50 * k, shown, 14, WHITE, QFont.DemiBold)
            if parse_duration(self.edit_texts["timer"]) and re_minutes(self.edit_texts["timer"]):
                self._text(p, box.right() - 40 * k, y2 + 8 * k, 32 * k, "min", 11, DIM, align=Qt.AlignRight)
        self.zones.append((box, ("timer", "edit")))
        self._chip(p, QRectF(box.right() + 8 * k, y2, 72 * k, 32 * k), "Start", ("timer", "custom"), 13,
                   fill=QColor(36, 120, 70) if self.hot != ("timer", "custom") else QColor(46, 150, 88))


# ---- drawing for the newer features (mixed into Island below) ----
class _More:
    def _sw_elapsed(self):
        sw = self.timer_info.get("sw") or {}
        el = sw.get("elapsed", 0.0)
        if sw.get("running"):
            el += mono() - self.timer_info.get("_mono", mono())
        return el

    def _draw_stopwatch(self, p, B, cbox):
        k = self.k
        sw = self.timer_info.get("sw") or {}
        el = self._sw_elapsed()
        self._text(p, B.left(), B.top() + 22 * k, cbox.left() - B.left(), fmt_clock(el) + f".{int(el * 10) % 10}",
                   32, WHITE, QFont.DemiBold)
        y = B.bottom() - 32 * k
        if sw.get("running"):
            self._chip(p, QRectF(B.left(), y, 110 * k, 32 * k), "Pause", ("sw", "pause"), 13)
        else:
            self._chip(p, QRectF(B.left(), y, 110 * k, 32 * k), "Start" if not sw.get("active") else "Resume", ("sw", "start"), 13)
        if sw.get("active"):
            self._chip(p, QRectF(B.left() + 120 * k, y, 110 * k, 32 * k), "Reset", ("sw", "reset"), 13, RED)

    def _phone_icon(self, p, c, s):
        """A telephone handset: an arch with an earpiece and a mouthpiece."""
        pen = QPen(QColor(255, 255, 255), s * 0.42)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(c.x() - s * 0.85, c.y() - s * 0.55, s * 1.7, s * 1.4), 30 * 16, 120 * 16)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255))
        for sx in (-1, 1):
            p.drawRoundedRect(QRectF(c.x() + sx * s * 0.78 - s * 0.32, c.y() - s * 0.05, s * 0.64, s * 0.42), s * 0.12, s * 0.12)

    def _weather_icon(self, p, c, s, icon, day=True):
        p.setPen(Qt.NoPen)
        sun = QColor(255, 204, 64) if day else QColor(200, 210, 255)
        cloud = QColor(220, 224, 232)
        if icon in ("sun", "cloud_sun"):
            p.setBrush(sun)
            off = QPointF(-s * 0.35, -s * 0.3) if icon == "cloud_sun" else QPointF(0, 0)
            p.drawEllipse(c + off, s * 0.7, s * 0.7)
        if icon in ("cloud", "cloud_sun", "rain", "snow", "storm", "fog"):
            p.setBrush(cloud)
            p.drawEllipse(QPointF(c.x() - s * 0.35, c.y() + s * 0.1), s * 0.5, s * 0.45)
            p.drawEllipse(QPointF(c.x() + s * 0.25, c.y() - s * 0.05), s * 0.6, s * 0.55)
            p.drawRoundedRect(QRectF(c.x() - s * 0.85, c.y() + s * 0.05, s * 1.7, s * 0.5), s * 0.25, s * 0.25)
        if icon in ("rain", "storm"):
            p.setPen(QPen(QColor(110, 170, 255), max(1.0, s * 0.18)))
            for dx in (-0.45, 0, 0.45):
                p.drawLine(QPointF(c.x() + s * dx, c.y() + s * 0.7), QPointF(c.x() + s * (dx - 0.12), c.y() + s * 1.0))
            p.setPen(Qt.NoPen)
        if icon == "snow":
            p.setBrush(QColor(255, 255, 255))
            for dx in (-0.45, 0, 0.45):
                p.drawEllipse(QPointF(c.x() + s * dx, c.y() + s * 0.85), s * 0.1, s * 0.1)
        if icon == "storm":
            p.setBrush(QColor(255, 204, 64))
            b = QPainterPath()
            b.moveTo(c.x() + s * 0.1, c.y() + s * 0.4); b.lineTo(c.x() - s * 0.2, c.y() + s * 0.9)
            b.lineTo(c.x() + s * 0.05, c.y() + s * 0.85); b.lineTo(c.x() - s * 0.1, c.y() + s * 1.2)
            b.lineTo(c.x() + s * 0.3, c.y() + s * 0.7); b.lineTo(c.x() + s * 0.05, c.y() + s * 0.72); b.closeSubpath()
            p.drawPath(b)

    def _draw_bubble(self, p, br, act, now):
        """Mini view of the second activity inside the small round pill."""
        k = self.k
        c = br.center()
        if act.kind == "timer":
            t = self.timer_info
            self._ring(p, c, br.height() * 0.32, t.get("progress", 0), AMBER if t.get("paused") else GREEN, 2.4 * k)
            rem = t.get("remaining", 0)
            if t.get("running"):
                rem = max(0, rem - (now - self._timer_stamp(t)))
            self._text(p, br.left(), c.y() - 7 * k, br.width(), str(int(rem // 60) or int(rem)), 10, WHITE,
                       QFont.DemiBold, Qt.AlignHCenter)
        elif act.kind == "stopwatch":
            self._ring(p, c, br.height() * 0.32, (self._sw_elapsed() % 60) / 60, GREEN, 2.4 * k)
        elif act.kind == "media":
            s = self.sessions.get(act.data.get("key"))
            if s:
                art = QRectF(c.x() - br.height() * 0.3, c.y() - br.height() * 0.3, br.height() * 0.6, br.height() * 0.6)
                if self.thumbs.get(s["key"]) is not None:
                    self._art(p, art, s["key"], 5 * k)
                else:
                    self._bars(p, c.x() - 9 * k, c.y(), 14 * k, s["status"] == PLAYING,
                               self.accent.get(s["key"], GREEN), now)
        elif act.kind == "call":
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(52, 199, 89))
            p.drawEllipse(c, br.height() * 0.28, br.height() * 0.28)
            self._phone_icon(p, c, br.height() * 0.15)

    def _draw_alert_more(self, p, R, a, x, cy, tw, now):
        k = self.k
        d = a.data
        if a.kind == "notify":
            self._text(p, x, R.top() + 9 * k, tw, d.get("app", ""), 10, GREY, QFont.DemiBold)
            self._text(p, x, R.top() + 24 * k, tw, d.get("title", ""), 14, WHITE, QFont.DemiBold)
            self._text(p, x, R.top() + 43 * k, tw, d.get("body", ""), 11, GREY)
        elif a.kind == "level":
            vol = d.get("what") == "volume"
            val = 0 if d.get("muted") else d.get("value", 0)
            self._text(p, x, cy - 9 * k, 70 * k, ("Muted" if d.get("muted") else ("Volume" if vol else "Brightness")),
                       12, WHITE, QFont.DemiBold)
            bar = QRectF(x + 74 * k, cy - 3 * k, R.right() - x - 100 * k, 6 * k)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 45) if BG.lightness() < 128 else QColor(0, 0, 0, 40))
            p.drawRoundedRect(bar, 3 * k, 3 * k)
            p.setBrush(WHITE)
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * val / 100, bar.height()), 3 * k, 3 * k)
        elif a.kind == "net":
            wifi = d.get("what") == "wifi"
            on = d.get("on")
            what = "Wi-Fi" if wifi else "Bluetooth"
            self._text(p, x, cy - 18 * k, tw, f"{what} {'connected' if on else 'disconnected'}", 14, WHITE, QFont.DemiBold)
            self._text(p, x, cy + 1 * k, tw, d.get("name", ""), 12, GREEN if on else GREY)
        elif a.kind == "download":
            size = d.get("size", 0)
            sz = f"{size / 1048576:.1f} MB" if size >= 1048576 else f"{max(1, size // 1024)} KB"
            self._text(p, x, cy - 19 * k, tw, "Download finished", 14, WHITE, QFont.DemiBold)
            self._text(p, x, cy + 1 * k, tw - 60 * k, d.get("name", ""), 12, GREY)
            self._chip(p, QRectF(R.right() - 78 * k, cy - 13 * k, 56 * k, 26 * k), "Show", ("download", d.get("path", "")), 11)
        elif a.kind == "clip":
            self._text(p, x, cy - 18 * k, tw, "Copied", 12, GREY, QFont.DemiBold)
            self._text(p, x, cy, tw, " ".join(str(d.get("text", "")).split())[:120], 12, WHITE)
        elif a.kind == "meeting":
            mins = d.get("minutes", 0)
            when = "now" if mins <= 0 else f"in {mins} min"
            self._text(p, x, cy - 21 * k, tw, f"Meeting {when} ({d.get('start', '')})", 12, AMBER, QFont.DemiBold)
            self._text(p, x, cy - 2 * k, tw, d.get("title", ""), 15, WHITE, QFont.DemiBold)
        elif a.kind == "reminder":
            self._text(p, x, R.top() + 12 * k, tw, "Reminder", 11, AMBER, QFont.DemiBold)
            self._text(p, x, R.top() + 28 * k, tw, d.get("text", ""), 15, WHITE, QFont.DemiBold)
            y = R.bottom() - 36 * k
            self._chip(p, QRectF(x, y, 80 * k, 26 * k), "Done", ("reminder", "done", d.get("id")), 12)
            self._chip(p, QRectF(x + 88 * k, y, 110 * k, 26 * k), "Snooze 10 min", ("reminder", "snooze", d.get("id")), 12)

    def _draw_weather_page(self, p, B, cbox, now):
        k = self.k
        w = self.weather
        if not w:
            msg = self.weather_err or "Getting the weather..."
            self._text(p, B.left(), B.top() + 20 * k, cbox.left() - B.left(), msg, 13, GREY)
            return
        self._weather_icon(p, QPointF(B.left() + 22 * k, B.top() + 24 * k), 16 * k, w["icon"], w["is_day"])
        self._text(p, B.left() + 52 * k, B.top() + 2 * k, 120 * k, f"{w['temp']:.0f}°{w['unit']}", 30, WHITE, QFont.DemiBold)
        tw = cbox.left() - B.left() - 150 * k
        self._text(p, B.left() + 150 * k, B.top() + 8 * k, tw, w["text"], 13, WHITE, QFont.DemiBold)
        self._text(p, B.left() + 150 * k, B.top() + 26 * k, tw, f"{w['city']}  H {w['hi']:.0f}°  L {w['lo']:.0f}°", 11, GREY)
        hrs = w.get("hours", [])
        if hrs:
            colw = B.width() / len(hrs)
            y = B.top() + 62 * k
            for i, h in enumerate(hrs):
                cx = B.left() + colw * (i + 0.5)
                self._text(p, cx - colw / 2, y, colw, h["hour"], 10, DIM, align=Qt.AlignHCenter)
                self._weather_icon(p, QPointF(cx, y + 26 * k), 7 * k, wmo(h["code"])[1], True)
                self._text(p, cx - colw / 2, y + 40 * k, colw, f"{h['temp']:.0f}°", 11, WHITE, QFont.DemiBold, Qt.AlignHCenter)


for _n, _f in list(vars(_More).items()):
    if callable(_f) and not _n.startswith("__"):
        setattr(Island, _n, _f)


def re_minutes(text):
    t = text.strip()
    return t.replace(".", "", 1).isdigit()


def _accent(img):
    """A bright average colour of the album art for the bars."""
    small = img.scaled(8, 8, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    r = g = b = n = 0
    for y in range(small.height()):
        for x in range(small.width()):
            c = small.pixelColor(x, y)
            r, g, b, n = r + c.red(), g + c.green(), b + c.blue(), n + 1
    if not n:
        return QColor(140, 230, 170)
    c = QColor(r // n, g // n, b // n)
    h, s, v, _ = c.getHsvF()
    return QColor.fromHsvF(max(0.0, h), min(1.0, max(0.35, s)), max(0.85, v))
