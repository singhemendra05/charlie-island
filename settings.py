"""Settings stored in %APPDATA%\\CharlieIsland\\settings.json.

A missing or damaged file falls back to defaults (a damaged file is kept as
settings.json.bad so nothing is silently lost). Also handles the optional
"Start with Windows" entry in HKCU\\...\\Run (no admin rights needed).
"""
import copy
import json
import os
import sys

APP_NAME = "CharlieIsland"

DEFAULTS = {
    "features": {"media": True, "timer": True, "battery": True, "notifications": True, "calls": True,
                 "levels": True, "network": True, "privacy": True, "downloads": True, "calendar": True,
                 "reminders": True, "clipboard": False, "weather": False},
    "theme": "black",
    "notify_hide_text": False,
    "notify_ignore": "",       # comma-separated app names to ignore
    "reminders": [],           # see providers/reminders.py
    "charlie": {"mode": "auto", "idle_pose": "sleep", "time_moods": True, "tricks": True, "show_pets": True},
    "pets": {"day": "", "count": 0, "total": 0},
    "weather_city": "",
    "weather_units": "celsius",
    "calendar_ics": "",
    "sound": True,
    "shrink_for_video": False,  # shrink to a line while the playing video's window is in front
    "low_power": "auto",       # Charlie's own low-power mode: auto / on / off
    "low_power_level": 30,     # auto: on battery at or below this %
    "avoid_popups": True,  # step aside while another app's pop-up shows where the pill is
    # which events make a sound (the "sound" switch above mutes them all)
    "sound_events": {"timer": True, "reminder": True, "meeting": True, "call": True, "notify": True,
                     "low_battery": True, "charger": False},
    "idle_style": "line",      # "line" or "pill"
    "size": "normal",          # "small", "normal", "large"
    "start_with_windows": False,
    "position": None,          # [centre_x, top_y] in logical screen pixels, or None for top centre
    "visible": True,
    "timer": None,             # {"end": epoch, "total": s} or {"paused_left": s, "total": s}
    "last_custom_minutes": "15",
    "timer_extra": None,       # {"pomo": {...} or None, "sw": {...} or None}
    "pomodoro": {"work": 25, "brk": 5},
}

SIZE_SCALE = {"small": 0.85, "normal": 1.0, "large": 1.2}


def config_dir():
    if os.environ.get("CHARLIE_ISLAND_HOME"):  # used by tests and trial runs
        return os.environ["CHARLIE_ISLAND_HOME"]
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, APP_NAME)


def _merge(dst, src):
    """Copy known keys from src when the type matches the default's type."""
    for k, v in src.items():
        if k not in dst:
            continue
        d = dst[k]
        if isinstance(d, dict) and isinstance(v, dict):
            _merge(d, v)
        elif d is None or type(d) is type(v) or (isinstance(d, (int, float)) and not isinstance(d, bool) and isinstance(v, (int, float)) and not isinstance(v, bool)):
            dst[k] = v
    return dst


def _valid(cfg):
    if cfg["low_power"] not in ("auto", "on", "off"):
        cfg["low_power"] = DEFAULTS["low_power"]
    cfg["low_power_level"] = min(90, max(5, int(cfg["low_power_level"])))
    if cfg["idle_style"] not in ("line", "pill"):
        cfg["idle_style"] = DEFAULTS["idle_style"]
    if cfg["theme"] not in ("black", "midnight", "graphite", "light"):
        cfg["theme"] = "black"
    if cfg["charlie"]["mode"] not in ("auto", "sleepy", "awake", "playful", "calm"):
        cfg["charlie"]["mode"] = "auto"
    if cfg["charlie"]["idle_pose"] not in ("sleep", "sit", "lie"):
        cfg["charlie"]["idle_pose"] = "sleep"
    if not isinstance(cfg["reminders"], list):
        cfg["reminders"] = []
    cfg["reminders"] = [r for r in cfg["reminders"] if isinstance(r, dict) and isinstance(r.get("text"), str)]
    if cfg["size"] not in SIZE_SCALE:
        cfg["size"] = DEFAULTS["size"]
    p = cfg["position"]
    if not (p is None or (isinstance(p, list) and len(p) == 2 and all(isinstance(x, (int, float)) for x in p))):
        cfg["position"] = None
    t = cfg["timer"]
    if t is not None and not (isinstance(t, dict) and isinstance(t.get("total"), (int, float))
                              and (isinstance(t.get("end"), (int, float)) or isinstance(t.get("paused_left"), (int, float)))):
        cfg["timer"] = None
    return cfg


class Settings:
    def __init__(self, path=None):
        self.path = path or os.path.join(config_dir(), "settings.json")
        self.data = self.load()

    def load(self):
        cfg = copy.deepcopy(DEFAULTS)
        try:
            with open(self.path, encoding="utf-8") as fh:
                raw = json.load(fh)
            if not isinstance(raw, dict):
                raise ValueError("not an object")
            _merge(cfg, raw)
        except FileNotFoundError:
            pass
        except Exception:
            try:  # keep the damaged file for inspection, then start fresh
                os.replace(self.path, self.path + ".bad")
            except OSError:
                pass
            cfg = copy.deepcopy(DEFAULTS)
        return _valid(cfg)

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=1)
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False

    def __getitem__(self, k):
        return self.data[k]

    def __setitem__(self, k, v):
        self.data[k] = v
        self.save()

    def feature(self, name):
        return bool(self.data["features"].get(name, True))

    def set_feature(self, name, on):
        self.data["features"][name] = bool(on)
        self.save()


# ---- Start with Windows (HKCU Run key) ----
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_command():
    here = os.path.dirname(os.path.abspath(__file__))
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    return f'"{exe}" "{os.path.join(here, "main.py")}"'


def set_autostart(on, name=APP_NAME):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as k:
        if on:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass


def autostart_enabled(name=APP_NAME):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_QUERY_VALUE) as k:
            winreg.QueryValueEx(k, name)
            return True
    except FileNotFoundError:
        return False
