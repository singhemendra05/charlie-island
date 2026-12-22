"""Countdown timer. Stores the wall-clock end time, so it stays right after
sleep or a restart."""
import re
import threading
import time

from . import Provider


class TimerModel:
    """Pure timer state. `clock` returns wall-clock seconds (time.time)."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.end = None          # epoch seconds while running
        self.paused_left = None  # seconds left while paused
        self.total = 0.0

    @property
    def running(self):
        return self.end is not None

    @property
    def paused(self):
        return self.paused_left is not None

    @property
    def active(self):
        return self.running or self.paused

    def start(self, seconds):
        seconds = float(seconds)
        if seconds <= 0:
            raise ValueError("timer length must be positive")
        self.total = seconds
        self.end = self.clock() + seconds
        self.paused_left = None

    def pause(self):
        if self.running:
            self.paused_left = max(0.0, self.end - self.clock())
            self.end = None

    def resume(self):
        if self.paused:
            self.end = self.clock() + self.paused_left
            self.paused_left = None

    def cancel(self):
        self.end = self.paused_left = None
        self.total = 0.0

    def remaining(self):
        if self.running:
            return max(0.0, self.end - self.clock())
        if self.paused:
            return self.paused_left
        return 0.0

    def progress(self):
        """Fraction of the timer already elapsed, 0..1."""
        if not self.active or self.total <= 0:
            return 0.0
        return min(1.0, max(0.0, 1 - self.remaining() / self.total))

    def finished(self):
        return self.running and self.clock() >= self.end

    def to_dict(self):
        if self.running:
            return {"end": self.end, "total": self.total}
        if self.paused:
            return {"paused_left": self.paused_left, "total": self.total}
        return None

    def load(self, d):
        self.cancel()
        if not d:
            return
        self.total = float(d.get("total", 0))
        if d.get("end") is not None:
            self.end = float(d["end"])
        elif d.get("paused_left") is not None:
            self.paused_left = float(d["paused_left"])


def fmt_clock(sec):
    sec = int(sec + 0.999)  # 0.2 s left still reads 0:01
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def parse_duration(text):
    """'7' -> 7 min, '7:30' -> 7m30s, '1h20', '90s', '1h 5m'. Returns seconds or None."""
    t = text.strip().lower()
    if not t:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", t):
        v = float(t) * 60
    elif re.fullmatch(r"\d+:\d{1,2}", t):
        m, s = t.split(":")
        v = int(m) * 60 + int(s)
    elif re.fullmatch(r"\d+:\d{1,2}:\d{1,2}", t):
        h, m, s = t.split(":")
        v = int(h) * 3600 + int(m) * 60 + int(s)
    elif re.fullmatch(r"\d+\s*h\s*\d{1,2}", t):  # '1h20' = 1 h 20 min
        h, m = re.split(r"\s*h\s*", t)
        v = int(h) * 3600 + int(m) * 60
    else:
        unit = r"(\d+(?:\.\d+)?)\s*(h|m|s)(?:ours?|rs?|in|ins|inutes?|ecs?|econds?)?(?![a-z])"
        parts = [(n, u) for n, u in re.findall(unit, t)]
        rest = re.sub(unit, "", t).strip()
        if not parts or rest:
            return None
        v = sum(float(n) * {"h": 3600, "m": 60, "s": 1}[u] for n, u in parts)
    if v <= 0 or v > 24 * 3600:
        return None
    return v


class TimerProvider(Provider):
    """Events: 'timer' {remaining, total, running, paused, progress} and 'done' {late}."""
    name = "timer"

    def __init__(self, saved=None, save=None, clock=time.time, extra=None, save_extra=None):
        self.model = TimerModel(clock)
        self.clock = clock
        self.save = save or (lambda d: None)
        self.save_extra = save_extra or (lambda d: None)
        self._saved = saved
        extra = extra or {}
        self.pomo = extra.get("pomo")       # {"phase": "work"|"break", "count": n, "work": s, "brk": s}
        self.sw = extra.get("sw") or {"start": None, "acc": 0.0}
        self._wake = None
        self._lock = threading.Lock()

    def start(self, emit):
        self.emit = emit
        self.model.load(self._saved)
        if self.model.finished():  # ended while the app was closed or asleep
            self._finish(late=True)
        else:
            self._publish()
            self._arm()

    def command(self, action, **kw):
        with self._lock:
            m = self.model
            if action == "start":
                m.start(kw["seconds"])
            elif action == "pause":
                m.pause()
            elif action == "resume":
                m.resume()
            elif action == "cancel":
                m.cancel()
            elif action == "check":   # after sleep / resume
                pass
            elif action == "pomodoro":
                self.pomo = {"phase": "work", "count": 0, "work": kw.get("work", 25) * 60, "brk": kw.get("brk", 5) * 60}
                m.start(self.pomo["work"])
            elif action in ("sw_start", "sw_pause", "sw_reset"):
                now = self.clock()
                if action == "sw_start" and self.sw["start"] is None:
                    self.sw["start"] = now
                elif action == "sw_pause" and self.sw["start"] is not None:
                    self.sw["acc"] += now - self.sw["start"]
                    self.sw["start"] = None
                elif action == "sw_reset":
                    self.sw = {"start": None, "acc": 0.0}
                self.save_extra(self.extra())
                self._publish()
                return
            else:
                return
            if action == "cancel" or (action == "start" and not kw.get("keep_pomo")):
                self.pomo = None if action != "pomodoro" else self.pomo
            self.save_extra(self.extra())
        if self.model.finished():
            self._finish(late=action == "check")
            return
        self.save(self.model.to_dict())
        self._publish()
        self._arm()

    def extra(self):
        return {"pomo": self.pomo, "sw": self.sw}

    def snapshot(self):
        m = self.model
        sw_el = self.sw["acc"] + (self.clock() - self.sw["start"] if self.sw["start"] is not None else 0)
        return {"remaining": m.remaining(), "total": m.total, "running": m.running,
                "paused": m.paused, "active": m.active, "progress": m.progress(),
                "pomo": dict(self.pomo) if self.pomo else None,
                "sw": {"running": self.sw["start"] is not None, "elapsed": sw_el,
                       "active": self.sw["start"] is not None or self.sw["acc"] > 0}}

    def _publish(self):
        self.emit("timer", self.snapshot())

    def _arm(self):
        if self._wake:
            self._wake.cancel()
            self._wake = None
        if self.model.running:
            # wake at the end, but at least every 30 s to re-read the wall clock
            delay = min(self.model.remaining(), 30.0) + 0.01
            self._wake = threading.Timer(delay, self._on_wake)
            self._wake.daemon = True
            self._wake.start()

    def _on_wake(self):
        if self.model.finished():
            self._finish()
        else:
            self._arm()

    def _finish(self, late=False):
        with self._lock:
            if not self.model.finished():  # another thread already finished it
                return
            total = self.model.total
            self.model.cancel()
        self.save(None)
        pomo = self.pomo
        if pomo:  # Pomodoro: the next phase starts by itself
            if pomo["phase"] == "work":
                pomo["count"] += 1
                pomo["phase"] = "break"
                nxt = pomo["brk"]
            else:
                pomo["phase"] = "work"
                nxt = pomo["work"]
            self.emit("done", {"late": late, "total": total, "pomodoro": pomo["phase"], "count": pomo["count"]})
            with self._lock:
                self.model.start(nxt)
            self.save(self.model.to_dict())
            self.save_extra(self.extra())
            self._publish()
            self._arm()
            return
        self.emit("done", {"late": late, "total": total})
        self._publish()

    def stop(self):
        if self._wake:
            self._wake.cancel()
