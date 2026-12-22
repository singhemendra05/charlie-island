"""Charlie Island: startup, single instance, tray and settings window."""
import ctypes
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from PySide6.QtCore import QDate, QObject, Qt, QTime, Signal  # noqa: E402
from PySide6.QtGui import QAction, QIcon, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,  # noqa: E402
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QPushButton, QSpinBox, QSystemTrayIcon, QTabWidget,
                               QTimeEdit, QVBoxLayout, QWidget)

import settings as settings_mod  # noqa: E402
import themes  # noqa: E402
from charlie import sprite_image  # noqa: E402
from providers import ProviderHost  # noqa: E402
from providers.battery import BatteryProvider, read_power  # noqa: E402
from providers.reminders import RemindersProvider, describe, new_reminder  # noqa: E402
from providers.timer import TimerProvider  # noqa: E402
from sounds import Sounds  # noqa: E402

log = logging.getLogger("charlie")
MUTEX_NAME = "Local\\CharlieIsland.SingleInstance"
_mutex = None

FEATURES = [  # (key, label, note)
    ("media", "Music and video", "Windows media sessions"),
    ("timer", "Timer, stopwatch and Pomodoro", ""),
    ("battery", "Battery alerts", ""),
    ("notifications", "App notifications", "WhatsApp, Teams, email... (Windows asks once)"),
    ("calls", "Incoming calls", "shows the caller; answer in the app"),
    ("levels", "Volume and brightness", ""),
    ("network", "Wi-Fi and Bluetooth changes", ""),
    ("privacy", "Camera and microphone dots", ""),
    ("downloads", "Finished downloads", ""),
    ("calendar", "Meeting heads-up", "Outlook while it is open, or a calendar link"),
    ("reminders", "Reminders", "set them in the Reminders tab"),
    ("clipboard", "Clipboard peek", "shows what you copied for a moment"),
    ("weather", "Weather", "uses the internet; set a city in Online"),
]


def single_instance():
    global _mutex
    k32 = ctypes.windll.kernel32
    _mutex = k32.CreateMutexW(None, False, MUTEX_NAME)
    return k32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def setup_logging():
    d = settings_mod.config_dir()
    os.makedirs(d, exist_ok=True)
    h = RotatingFileHandler(os.path.join(d, "log.txt"), maxBytes=256_000, backupCount=1, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[h])


def dpi_awareness():
    try:
        u = ctypes.windll.user32
        u.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        u.AreDpiAwarenessContextsEqual.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        ctx = u.GetThreadDpiAwarenessContext()
        return "per-monitor v2" if u.AreDpiAwarenessContextsEqual(ctx, ctypes.c_void_p(-4)) else "other"
    except Exception:
        return "unknown"


class Bridge(QObject):
    """Runs callables on the UI thread; safe to call from any thread."""
    call = Signal(object)

    def __init__(self):
        super().__init__()
        self.call.connect(lambda fn: fn(), Qt.QueuedConnection)

    def post(self, fn):
        self.call.emit(fn)


def charlie_icon():
    icon = QIcon()
    for size, scale in ((32, 1), (64, 2)):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        img = sprite_image(scale, pose="sit", happy=True)
        p = QPainter(pm)
        p.drawImage((size - img.width()) // 2, (size - img.height()) // 2, img)
        p.end()
        icon.addPixmap(pm)
    return icon


# ------------------------------------------------------------------ reminder editor
class ReminderDialog(QDialog):
    def __init__(self, parent, r=None):
        super().__init__(parent)
        self.setWindowTitle("Reminder")
        r = dict(r or new_reminder("", "once"))
        self.r = r
        form = QFormLayout(self)
        self.text = QLineEdit(r["text"])
        self.text.setPlaceholderText("e.g. Drink water")
        form.addRow("Text", self.text)
        self.kind = QComboBox()
        for k, label in (("once", "Once"), ("daily", "Every day at a time"), ("every", "Every few minutes")):
            self.kind.addItem(label, k)
        self.kind.setCurrentIndex(["once", "daily", "every"].index(r.get("kind", "once")))
        form.addRow("Repeat", self.kind)
        self.at = QTimeEdit(QTime.fromString(r.get("at") or "18:00", "HH:mm"))
        self.at.setDisplayFormat("HH:mm")
        form.addRow("At", self.at)
        self.use_date = QCheckBox("On a date")
        self.date = QDateEdit(QDate.fromString(r["date"], "yyyy-MM-dd") if r.get("date") else QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.use_date.setChecked(bool(r.get("date")))
        row = QHBoxLayout()
        row.addWidget(self.use_date)
        row.addWidget(self.date)
        form.addRow("", row)
        self.days = []
        drow = QHBoxLayout()
        for i, n in enumerate("Mon Tue Wed Thu Fri Sat Sun".split()):
            cb = QCheckBox(n)
            cb.setChecked(not r.get("days") or i in r["days"])
            self.days.append(cb)
            drow.addWidget(cb)
        form.addRow("Days", drow)
        self.every = QSpinBox()
        self.every.setRange(1, 600)
        self.every.setValue(int(r.get("every_min") or 45))
        self.every.setSuffix(" min")
        form.addRow("Every", self.every)
        self.frm = QTimeEdit(QTime.fromString(r.get("from") or "09:00", "HH:mm"))
        self.to = QTimeEdit(QTime.fromString(r.get("to") or "21:00", "HH:mm"))
        for t in (self.frm, self.to):
            t.setDisplayFormat("HH:mm")
        hrow = QHBoxLayout()
        hrow.addWidget(self.frm)
        hrow.addWidget(QLabel("to"))
        hrow.addWidget(self.to)
        form.addRow("Between", hrow)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        self.kind.currentIndexChanged.connect(self._sync)
        self._sync()

    def _sync(self):
        k = self.kind.currentData()
        self.at.setEnabled(k in ("once", "daily"))
        self.use_date.setEnabled(k == "once")
        self.date.setEnabled(k == "once")
        for cb in self.days:
            cb.setEnabled(k == "daily")
        for w in (self.every, self.frm, self.to):
            w.setEnabled(k == "every")

    def result_reminder(self):
        k = self.kind.currentData()
        r = dict(self.r)
        r.update(text=self.text.text().strip() or "Reminder", kind=k, at=self.at.time().toString("HH:mm"),
                 date=self.date.date().toString("yyyy-MM-dd") if (k == "once" and self.use_date.isChecked()) else "",
                 days=[i for i, cb in enumerate(self.days) if cb.isChecked()] if k == "daily" else [],
                 every_min=self.every.value(), **{"from": self.frm.time().toString("HH:mm"), "to": self.to.time().toString("HH:mm")})
        if r != self.r:  # edited: fire on the new schedule
            r["last"], r["snooze_until"] = 0.0, 0.0
            import time
            r["created"] = time.time()
        return r


# ------------------------------------------------------------------ settings window
class SettingsDialog(QDialog):
    def __init__(self, app):
        super().__init__()
        self.app = app
        s = app.settings
        self.setWindowTitle("Charlie Island settings")
        self.setWindowIcon(app.icon)
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        lay.addWidget(tabs)

        # --- General
        g = QWidget()
        form = QFormLayout(g)
        self.theme = QComboBox()
        for key, label in themes.NAMES.items():
            self.theme.addItem(label, key)
        self.theme.setCurrentIndex(list(themes.NAMES).index(s["theme"]))
        self.theme.currentIndexChanged.connect(lambda i: app.set_theme(self.theme.itemData(i)))
        form.addRow("Theme", self.theme)
        self.idle = QComboBox()
        self.idle.addItem("Thin line", "line")
        self.idle.addItem("Small pill", "pill")
        self.idle.setCurrentIndex(0 if s["idle_style"] == "line" else 1)
        self.idle.currentIndexChanged.connect(lambda i: app.set_idle_style(self.idle.itemData(i)))
        form.addRow("When idle", self.idle)
        self.size = QComboBox()
        for name in ("small", "normal", "large"):
            self.size.addItem(name.capitalize(), name)
        self.size.setCurrentIndex(["small", "normal", "large"].index(s["size"]))
        self.size.currentIndexChanged.connect(lambda i: app.set_size(self.size.itemData(i)))
        form.addRow("Size", self.size)
        self.sound = QCheckBox("Charlie's sounds on")
        self.sound.setChecked(s["sound"])
        self.sound.toggled.connect(app.set_sound)
        form.addRow("Sounds", self.sound)
        sbox = QGroupBox("Play a sound for")
        sl = QVBoxLayout(sbox)
        self.sound_cb = []
        for key, label in (("notify", "Notifications (a short yip)"), ("call", "Incoming calls"),
                           ("timer", "Timer and Pomodoro finished"), ("reminder", "Reminders"),
                           ("meeting", "Meeting heads-up"), ("low_battery", "Low battery (whine)"),
                           ("charger", "Charger plugged in")):
            cb = QCheckBox(label)
            cb.setChecked(s["sound_events"].get(key, True))
            cb.toggled.connect(lambda on, k=key: app.set_sound_event(k, on))
            sl.addWidget(cb)
            self.sound_cb.append(cb)
        self.sound.toggled.connect(lambda on: [c.setEnabled(on) for c in self.sound_cb])
        for c in self.sound_cb:
            c.setEnabled(s["sound"])
        form.addRow(sbox)
        lrow = QHBoxLayout()
        self.lp = QComboBox()
        for key, label in (("auto", "Automatic"), ("on", "Always on"), ("off", "Off")):
            self.lp.addItem(label, key)
        self.lp.setCurrentIndex(["auto", "on", "off"].index(s["low_power"]))
        self.lp.currentIndexChanged.connect(lambda i: app.set_low_power(self.lp.itemData(i)))
        self.lp_level = QSpinBox()
        self.lp_level.setRange(5, 90)
        self.lp_level.setValue(s["low_power_level"])
        self.lp_level.setPrefix("on battery below ")
        self.lp_level.setSuffix(" %")
        self.lp_level.valueChanged.connect(app.set_low_power_level)
        lrow.addWidget(self.lp)
        lrow.addWidget(self.lp_level)
        form.addRow("Low power mode", lrow)
        lp_note = QLabel("Automatic: on while Windows Energy Saver is on, or on battery below the level. "
                         "Charlie holds still and checks less often; everything keeps working.")
        lp_note.setWordWrap(True)
        lp_note.setStyleSheet("color: gray; font-size: 9pt")
        form.addRow("", lp_note)
        saver_btn = QPushButton("Open Windows Energy Saver settings")
        saver_btn.clicked.connect(lambda: os.startfile("ms-settings:batterysaver"))
        form.addRow("", saver_btn)
        avoid = QCheckBox("Step aside for other apps' pop-ups (like NitroSense messages)")
        avoid.setChecked(s["avoid_popups"])
        avoid.toggled.connect(lambda on: s.__setitem__("avoid_popups", on))
        form.addRow("", avoid)
        shrink = QCheckBox("Shrink to a thin line while I'm watching the playing video's window")
        shrink.setChecked(s["shrink_for_video"])
        shrink.toggled.connect(lambda on: (s.__setitem__("shrink_for_video", on), app.island._update_media()))
        form.addRow("", shrink)
        self.auto = QCheckBox("Start with Windows")
        self.auto.setChecked(settings_mod.autostart_enabled())
        self.auto.toggled.connect(app.set_autostart)
        form.addRow("", self.auto)
        reset = QPushButton("Reset position")
        reset.clicked.connect(app.island.reset_position)
        form.addRow("", reset)
        tabs.addTab(g, "General")

        # --- Features
        f = QWidget()
        fl = QVBoxLayout(f)
        self.cb = {}
        for key, label, note in FEATURES:
            cb = QCheckBox(label + (f"  ({note})" if note else ""))
            cb.setChecked(s.feature(key))
            if key == "battery" and not app.has_battery:
                cb.setEnabled(False)
                cb.setText("Battery alerts (no battery on this PC)")
            cb.toggled.connect(lambda on, k=key: app.set_feature(k, on))
            fl.addWidget(cb)
            self.cb[key] = cb
        nbox = QGroupBox("Notifications")
        nf = QFormLayout(nbox)
        hide = QCheckBox("Hide message text (show only the app)")
        hide.setChecked(s["notify_hide_text"])
        hide.toggled.connect(lambda on: s.__setitem__("notify_hide_text", on))
        nf.addRow(hide)
        self.ignore = QLineEdit(s["notify_ignore"])
        self.ignore.setPlaceholderText("Apps to ignore, separated by commas")
        self.ignore.editingFinished.connect(lambda: app.set_notify_ignore(self.ignore.text()))
        nf.addRow("Ignore", self.ignore)
        fl.addWidget(nbox)
        fl.addStretch(1)
        tabs.addTab(f, "Features")

        # --- Reminders
        rw = QWidget()
        rl = QVBoxLayout(rw)
        self.rlist = QListWidget()
        rl.addWidget(self.rlist)
        row = QHBoxLayout()
        for label, fn in (("Add", self._add_rem), ("Edit", self._edit_rem), ("On / off", self._toggle_rem),
                          ("Delete", self._del_rem)):
            b = QPushButton(label)
            b.clicked.connect(fn)
            row.addWidget(b)
        rl.addLayout(row)
        self.rlist.itemDoubleClicked.connect(lambda *_: self._edit_rem())
        self._fill_rems()
        tabs.addTab(rw, "Reminders")

        # --- Charlie
        c = QWidget()
        cf = QFormLayout(c)
        cs = s["charlie"]
        self.mode = QComboBox()
        for key, label in (("auto", "Automatic - reacts to everything"), ("sleepy", "Sleepy - naps unless something pops up"),
                           ("awake", "Awake - sits and watches"), ("playful", "Playful - trots around when idle"),
                           ("calm", "Calm - reacts, but with gentle movement")):
            self.mode.addItem(label, key)
        self.mode.setCurrentIndex([self.mode.itemData(i) for i in range(self.mode.count())].index(cs["mode"]))
        self.mode.currentIndexChanged.connect(lambda i: app.set_charlie("mode", self.mode.itemData(i)))
        cf.addRow("Behaviour", self.mode)
        self.pose = QComboBox()
        for key, label in (("sleep", "Sleeping"), ("sit", "Sitting"), ("lie", "Lying down, eyes open")):
            self.pose.addItem(label, key)
        self.pose.setCurrentIndex(["sleep", "sit", "lie"].index(cs["idle_pose"]))
        self.pose.currentIndexChanged.connect(lambda i: app.set_charlie("idle_pose", self.pose.itemData(i)))
        cf.addRow("When idle", self.pose)
        for key, label in (("time_moods", "Moods by time of day (sleepy at night, lively in the morning)"),
                           ("tricks", "Tricks: double-click Charlie for a spin or a roll-over"),
                           ("show_pets", "Show today's pet count in the card")):
            cb = QCheckBox(label)
            cb.setChecked(cs.get(key, True))
            cb.toggled.connect(lambda on, k=key: app.set_charlie(k, on))
            cf.addRow(cb)
        pets = s["pets"]
        cf.addRow(QLabel(f"Pets so far: {pets.get('total', 0)} in total (click Charlie to pet him)"))
        pbox = QHBoxLayout()
        self.work = QSpinBox(); self.work.setRange(5, 120); self.work.setValue(s["pomodoro"]["work"]); self.work.setSuffix(" min focus")
        self.brk = QSpinBox(); self.brk.setRange(1, 60); self.brk.setValue(s["pomodoro"]["brk"]); self.brk.setSuffix(" min break")
        for w in (self.work, self.brk):
            w.valueChanged.connect(lambda *_: s.__setitem__("pomodoro", {"work": self.work.value(), "brk": self.brk.value()}))
            pbox.addWidget(w)
        cf.addRow("Pomodoro", pbox)
        tabs.addTab(c, "Charlie")

        # --- Online
        o = QWidget()
        of = QFormLayout(o)
        of.addRow(QLabel("These only connect to the internet when you turn them on in Features."))
        self.city = QLineEdit(s["weather_city"])
        self.city.setPlaceholderText("e.g. Jaipur")
        self.city.editingFinished.connect(lambda: app.set_weather(self.city.text(), self.units.currentData()))
        of.addRow("Weather city", self.city)
        self.units = QComboBox()
        self.units.addItem("Celsius", "celsius")
        self.units.addItem("Fahrenheit", "fahrenheit")
        self.units.setCurrentIndex(0 if s["weather_units"] == "celsius" else 1)
        self.units.currentIndexChanged.connect(lambda *_: app.set_weather(self.city.text(), self.units.currentData()))
        of.addRow("Units", self.units)
        self.ics = QLineEdit(s["calendar_ics"])
        self.ics.setPlaceholderText("Optional: private .ics link of your calendar")
        self.ics.editingFinished.connect(lambda: app.set_ics(self.ics.text()))
        of.addRow("Calendar link", self.ics)
        tabs.addTab(o, "Online")

        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        lay.addLayout(row)
        note = QLabel(f"Settings file: {s.path}")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray; font-size: 9pt")
        lay.addWidget(note)

    # reminders tab
    def _fill_rems(self):
        self.rlist.clear()
        for r in self.app.settings["reminders"]:
            it = QListWidgetItem(("" if r.get("on", True) else "[off] ") + f"{r['text']}  -  {describe(r)}")
            it.setData(Qt.UserRole, r["id"])
            self.rlist.addItem(it)

    def _current(self):
        it = self.rlist.currentItem()
        if not it:
            return None
        rid = it.data(Qt.UserRole)
        return next((r for r in self.app.settings["reminders"] if r["id"] == rid), None)

    def _save_rems(self, items):
        self.app.set_reminders(items)
        self._fill_rems()

    def _add_rem(self):
        d = ReminderDialog(self)
        if d.exec():
            self._save_rems(self.app.settings["reminders"] + [d.result_reminder()])

    def _edit_rem(self):
        r = self._current()
        if not r:
            return
        d = ReminderDialog(self, r)
        if d.exec():
            nr = d.result_reminder()
            self._save_rems([nr if x["id"] == r["id"] else x for x in self.app.settings["reminders"]])

    def _toggle_rem(self):
        r = self._current()
        if r:
            self._save_rems([dict(x, on=not x.get("on", True)) if x["id"] == r["id"] else x
                             for x in self.app.settings["reminders"]])

    def _del_rem(self):
        r = self._current()
        if r:
            self._save_rems([x for x in self.app.settings["reminders"] if x["id"] != r["id"]])


# ------------------------------------------------------------------ app
class App:
    def __init__(self, qapp):
        from island import Island
        self.qapp = qapp
        self.settings = settings_mod.Settings()
        s = self.settings
        if s["start_with_windows"] != settings_mod.autostart_enabled():
            s["start_with_windows"] = settings_mod.autostart_enabled()
        self.sounds = Sounds(os.path.join(settings_mod.config_dir(), "sounds"), enabled=s["sound"])
        self.bridge = Bridge()
        self.island = Island(s, self.sounds)
        self.host = ProviderHost(self.bridge.post, self.island.on_event)
        self.island.host = self.host
        try:
            self.has_battery = read_power()[0]
        except Exception:
            self.has_battery = False
        self.icon = charlie_icon()
        qapp.setWindowIcon(self.icon)
        self.dialog = None
        self._tray()
        for name, _, _ in FEATURES:
            if s.feature(name):
                self._add_provider(name)
        log.info("started; DPI awareness: %s; battery: %s", dpi_awareness(), self.has_battery)
        self.island.start()

    # providers
    def _add_provider(self, name):
        s = self.settings
        try:
            if name == "timer":
                self.host.add(TimerProvider(saved=s["timer"], save=lambda d: s.__setitem__("timer", d),
                                            extra=s["timer_extra"], save_extra=lambda d: s.__setitem__("timer_extra", d)))
            elif name == "battery":
                if self.has_battery:
                    self.host.add(BatteryProvider())
            elif name == "media":
                from providers.media import MediaProvider
                self.host.add(MediaProvider())
            elif name in ("notifications", "calls"):
                from providers.notifications import NotificationsProvider
                cfg = dict(ignore=s["notify_ignore"].split(","), calls=s.feature("calls"),
                           notifications=s.feature("notifications"))
                if self.host.get("notifications"):
                    self.host.command("notifications", "configure", **cfg)
                else:
                    self.host.add(NotificationsProvider(**cfg))
            elif name == "levels":
                from providers.system import LevelsProvider
                self.host.add(LevelsProvider())
            elif name == "network":
                from providers.system import NetworkProvider
                self.host.add(NetworkProvider())
            elif name == "privacy":
                from providers.system import PrivacyProvider
                self.host.add(PrivacyProvider())
            elif name == "downloads":
                from providers.system import DownloadsProvider
                self.host.add(DownloadsProvider())
            elif name == "calendar":
                from providers.system import CalendarProvider
                self.host.add(CalendarProvider(s["calendar_ics"]))
            elif name == "reminders":
                self.host.add(RemindersProvider(s["reminders"]))
            elif name == "weather":
                if s["weather_city"].strip():
                    from providers.online import WeatherProvider
                    self.host.add(WeatherProvider(s["weather_city"], s["weather_units"]))
            elif name == "clipboard":
                self.island.set_clipboard_watch(True)
        except Exception:
            log.exception("provider %s could not start", name)

    def set_feature(self, name, on):
        self.settings.set_feature(name, on)
        self.island.features[name] = bool(on)
        if name in ("notifications", "calls"):
            both_off = not self.settings.feature("notifications") and not self.settings.feature("calls")
            if both_off:
                self.host.remove("notifications")
                self.island.clear_feature("notifications")
            else:
                self._add_provider(name)
                if not on and name == "calls":
                    self.island.clear_feature("calls")
            return
        if name == "clipboard":
            self.island.set_clipboard_watch(on)
            return
        if on:
            self._add_provider(name)
        else:
            self.host.remove(name)
            self.island.clear_feature(name)
        self.island.refresh()

    def set_notify_ignore(self, text):
        self.settings["notify_ignore"] = text
        self.host.command("notifications", "configure", ignore=text.split(","))

    def set_reminders(self, items):
        self.settings["reminders"] = items
        self.host.command("reminders", "set", reminders=items)

    def set_charlie(self, key, value):
        c = dict(self.settings["charlie"])
        c[key] = value
        self.settings["charlie"] = c
        self.island.charlie.prefs[key] = value
        self.island.refresh()

    def set_theme(self, name):
        self.settings["theme"] = name
        self.island.set_theme(name)

    def set_weather(self, city, units):
        changed = city.strip() != self.settings["weather_city"] or units != self.settings["weather_units"]
        self.settings["weather_city"] = city.strip()
        self.settings["weather_units"] = units
        if not changed or not self.settings.feature("weather"):
            return
        if self.host.get("weather"):
            self.host.command("weather", "configure", city=city, units=units)
        else:
            self._add_provider("weather")

    def set_ics(self, url):
        self.settings["calendar_ics"] = url.strip()
        self.host.command("calendar", "configure", ics=url)

    # tray
    def _tray(self):
        self.tray = QSystemTrayIcon(self.icon)
        self.tray.setToolTip("Charlie Island")
        m = QMenu()
        self.act_show = QAction("Hide", m)
        self.act_show.triggered.connect(self.toggle_visible)
        self.act_mute = QAction("Mute", m, checkable=True)
        self.act_mute.setChecked(not self.settings["sound"])
        self.act_mute.toggled.connect(lambda on: self.set_sound(not on))
        lpm = QMenu("Low power mode", m)
        self.lp_actions = {}
        for key, label in (("auto", "Automatic"), ("on", "Always on"), ("off", "Off")):
            act = QAction(label, lpm, checkable=True)
            act.setChecked(self.settings["low_power"] == key)
            act.triggered.connect(lambda _=False, k=key: self.set_low_power(k))
            lpm.addAction(act)
            self.lp_actions[key] = act
        a_set = QAction("Settings...", m)
        a_set.triggered.connect(self.open_settings)
        a_reset = QAction("Reset position", m)
        a_reset.triggered.connect(self.island.reset_position)
        a_quit = QAction("Quit", m)
        a_quit.triggered.connect(self.quit)
        for a in (self.act_show, self.act_mute, a_set, a_reset):
            m.addAction(a)
        m.addMenu(lpm)
        m.addSeparator()
        m.addAction(a_quit)
        self.menu = m
        self.tray.setContextMenu(m)
        self.tray.activated.connect(lambda r: self.toggle_visible() if r == QSystemTrayIcon.DoubleClick else None)
        self._sync_show_text()
        self.tray.show()

    def _sync_show_text(self):
        self.act_show.setText("Show" if self.island.user_hidden else "Hide")

    def toggle_visible(self):
        self.island.set_user_hidden(not self.island.user_hidden)
        self._sync_show_text()

    def set_sound(self, on):
        self.settings["sound"] = bool(on)
        self.sounds.enabled = bool(on)
        if self.act_mute.isChecked() == on:
            self.act_mute.blockSignals(True)
            self.act_mute.setChecked(not on)
            self.act_mute.blockSignals(False)
        if self.dialog and self.dialog.sound.isChecked() != on:
            self.dialog.sound.blockSignals(True)
            self.dialog.sound.setChecked(on)
            self.dialog.sound.blockSignals(False)

    def set_low_power(self, mode):
        self.settings["low_power"] = mode
        for k, act in self.lp_actions.items():
            act.setChecked(k == mode)
        if self.dialog and self.dialog.lp.currentData() != mode:
            self.dialog.lp.blockSignals(True)
            self.dialog.lp.setCurrentIndex(["auto", "on", "off"].index(mode))
            self.dialog.lp.blockSignals(False)
        self.island.update_low_power()

    def set_low_power_level(self, level):
        self.settings["low_power_level"] = int(level)
        self.island.update_low_power()

    def set_sound_event(self, key, on):
        ev = dict(self.settings["sound_events"])
        ev[key] = bool(on)
        self.settings["sound_events"] = ev

    def set_idle_style(self, style):
        self.settings["idle_style"] = style
        self.island.state.set_idle_style(style)
        self.island.refresh()

    def set_size(self, size):
        self.settings["size"] = size
        self.island._apply_size()
        self.island.place()
        g = self.island._target_geom(self.island.view)
        self.island.springs.snap(w=g[0], h=g[1], r=g[2])
        self.island.refresh()

    def set_autostart(self, on):
        try:
            settings_mod.set_autostart(on)
            self.settings["start_with_windows"] = on
        except OSError:
            log.exception("autostart change failed")

    def open_settings(self):
        if self.dialog is None:
            self.dialog = SettingsDialog(self)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def quit(self):
        self.host.stop_all()
        self.tray.hide()
        self.qapp.quit()


def main():
    if not single_instance():
        return 0
    setup_logging()
    qapp = QApplication(sys.argv)
    qapp.setQuitOnLastWindowClosed(False)
    qapp.setApplicationName("Charlie Island")
    app = App(qapp)  # noqa: F841  (kept alive for the event loop)
    return qapp.exec()


if __name__ == "__main__":
    sys.exit(main())
