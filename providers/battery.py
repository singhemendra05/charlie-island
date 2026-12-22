"""Battery level and charger state.

Updates come from WM_POWERBROADCAST (the window forwards it as
command('check')) with a slow 60 s fallback check.
"""
import ctypes
import threading

from . import Provider

LEVELS = (20, 10)


class BatteryAlerts:
    """Pure alert rules.

    - Charger connected / removed: one alert per change (not on the first reading).
    - Low battery: once at 20 % and once at 10 % while on battery. A level only
      fires again after the battery has charged above it.
    """

    def __init__(self, levels=LEVELS):
        self.levels = tuple(sorted(levels, reverse=True))
        self.plugged = None
        self.fired = set()

    def update(self, percent, plugged):
        out = []
        if self.plugged is not None and plugged != self.plugged:
            out.append(("charger", {"plugged": plugged, "percent": percent}))
        self.plugged = plugged
        if percent is None:
            return out
        for lv in list(self.fired):
            if percent > lv:
                self.fired.discard(lv)
        if not plugged:
            due = [lv for lv in self.levels if percent <= lv and lv not in self.fired]
            if due:
                self.fired.update(due)  # 9 % straight away: one alert, not two
                out.append(("low_battery", {"level": min(due), "percent": percent}))
        return out


class _SPS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]


def read_power():
    """Returns (has_battery, percent or None, plugged)."""
    s = _SPS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        return False, None, True
    has = s.BatteryFlag not in (128, 255)  # 128 = no system battery, 255 = unknown
    pct = None if s.BatteryLifePercent == 255 else int(s.BatteryLifePercent)
    plugged = s.ACLineStatus == 1
    return has, pct, plugged


def read_saver():
    """True while Windows Energy Saver (Battery Saver) is on."""
    s = _SPS()
    return bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)) and s.SystemStatusFlag == 1)


def low_power_wanted(mode, battery, level=30):
    """Charlie's low-power mode: 'on', 'off', or 'auto' = Energy Saver on, or on battery at/below level %."""
    if mode == "on":
        return True
    if mode != "auto":
        return False
    if battery.get("saver"):
        return True
    pct = battery.get("percent")
    return bool(battery.get("has") and not battery.get("plugged") and pct is not None and pct <= level)


class BatteryProvider(Provider):
    """Events: 'battery' {has, percent, plugged}; 'alert' {kind, ...}."""
    name = "battery"

    def __init__(self, reader=read_power, fallback_interval=60.0, saver_reader=read_saver):
        self.read = reader
        self.read_saver = saver_reader
        self.saver = None
        self.rules = BatteryAlerts()
        self.interval = fallback_interval
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.last = None

    def start(self, emit):
        self.emit = emit
        self.check()
        t = threading.Thread(target=self._loop, name="battery-fallback", daemon=True)
        t.start()

    def _loop(self):
        while not self._stop.wait(self.interval):
            try:
                self.check()
            except Exception:
                pass

    def command(self, action, **kw):
        if action == "check":
            self.check()

    def check(self):
        with self._lock:
            has, pct, plugged = self.read()
            try:
                saver = bool(self.read_saver())
            except Exception:
                saver = False
            state = {"has": has, "percent": pct, "plugged": plugged, "saver": saver}
            changed = state != self.last
            self.last = state
            alerts = self.rules.update(pct, plugged) if has else []
            if self.saver is not None and saver != self.saver:
                alerts.append(("saver", {"on": saver}))
            self.saver = saver
        if changed:
            self.emit("battery", state)
        for kind, data in alerts:
            self.emit("alert", dict(data, kind=kind))

    def stop(self):
        self._stop.set()
