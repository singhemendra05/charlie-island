"""Reminders you set yourself (in Settings > Reminders).

A reminder is a dict:
    {"id": "r1", "text": "Drink water", "on": True,
     "kind": "once" | "daily" | "every",
     "at": "18:30",              # once / daily
     "date": "2026-12-24",       # once (empty = today or tomorrow, whichever comes first)
     "days": [0, 1, 2, 3, 4],    # daily: weekdays (Mon=0); empty = every day
     "every_min": 45,            # every
     "from": "09:00", "to": "18:00",   # every: only inside these hours
     "last": 0.0, "snooze_until": 0.0}
"""
import datetime as dt
import threading
import time
import uuid

from . import Provider


def _hm(s, default=(0, 0)):
    try:
        h, m = str(s).split(":")
        h, m = int(h), int(m)
        if 0 <= h < 24 and 0 <= m < 60:
            return h, m
    except Exception:
        pass
    return default


def _at(day, hm):
    return dt.datetime.combine(day, dt.time(*hm))


def next_due(r, now):
    """Next time (datetime) the reminder should fire after `now`, or None."""
    if not r.get("on", True):
        return None
    last = dt.datetime.fromtimestamp(r["last"]) if r.get("last") else None
    snooze = r.get("snooze_until") or 0
    if snooze and snooze > now.timestamp():
        return dt.datetime.fromtimestamp(snooze)
    kind = r.get("kind", "once")
    if kind == "once":
        hm = _hm(r.get("at"), None)
        if hm is None:
            return None
        if r.get("date"):
            try:
                day = dt.date.fromisoformat(r["date"])
            except ValueError:
                return None
            t = _at(day, hm)
        else:
            created = dt.datetime.fromtimestamp(r.get("created") or now.timestamp())
            t = _at(created.date(), hm)
            if t < created:
                t += dt.timedelta(days=1)
        if last and last >= t:
            return None  # already done
        return t
    if kind == "daily":
        hm = _hm(r.get("at"), None)
        if hm is None:
            return None
        days = r.get("days") or list(range(7))
        start = max(now, last + dt.timedelta(seconds=61)) if last else now
        for i in range(0, 8):
            day = start.date() + dt.timedelta(days=i)
            t = _at(day, hm)
            if day.weekday() in days and t >= start.replace(second=0, microsecond=0):
                if last and t <= last:
                    continue
                return t
        return None
    if kind == "every":
        step = max(1, int(r.get("every_min") or 0)) * 60
        lo, hi = _hm(r.get("from"), (0, 0)), _hm(r.get("to"), (23, 59))
        base = last or dt.datetime.fromtimestamp(r.get("created") or now.timestamp())
        t = base + dt.timedelta(seconds=step)
        if t < now and not last:
            t = now + dt.timedelta(seconds=step)
        for _ in range(3):
            w0, w1 = _at(t.date(), lo), _at(t.date(), hi)
            if t < w0:
                t = w0
            elif t > w1:
                t = _at(t.date() + dt.timedelta(days=1), lo)
                continue
            return t
        return t
    return None


def describe(r):
    k = r.get("kind", "once")
    if k == "once":
        return f"Once at {r.get('at', '?')}" + (f" on {r['date']}" if r.get("date") else "")
    if k == "daily":
        days = r.get("days") or []
        names = "Mon Tue Wed Thu Fri Sat Sun".split()
        d = "every day" if not days or len(days) == 7 else ", ".join(names[i] for i in sorted(days))
        return f"Daily at {r.get('at', '?')} ({d})"
    return f"Every {r.get('every_min', '?')} min, {r.get('from', '00:00')}-{r.get('to', '23:59')}"


def new_reminder(text, kind="once", **kw):
    r = {"id": uuid.uuid4().hex[:8], "text": text, "on": True, "kind": kind, "at": "", "date": "",
         "days": [], "every_min": 45, "from": "09:00", "to": "21:00", "last": 0.0, "snooze_until": 0.0,
         "created": time.time()}
    r.update(kw)
    return r


class RemindersProvider(Provider):
    """Events: 'alert' {kind:'reminder', id, text}; 'save' {reminders}; 'upcoming' {items}."""
    name = "reminders"

    def __init__(self, reminders, clock=dt.datetime.now):
        self.items = [dict(r) for r in reminders]
        self.clock = clock
        self._wake = threading.Event()
        self._stop = False
        self._lock = threading.Lock()

    def start(self, emit):
        self.emit = emit
        threading.Thread(target=self._loop, name="reminders", daemon=True).start()

    def _loop(self):
        while not self._stop:
            now = self.clock()
            fired, soonest = [], None
            with self._lock:
                for r in self.items:
                    t = next_due(r, now)
                    if t is None:
                        continue
                    if t <= now:
                        if now - t < dt.timedelta(minutes=30):  # skip ones missed long ago (PC off)
                            fired.append(dict(r))
                        r["last"] = now.timestamp()
                        r["snooze_until"] = 0.0
                    elif soonest is None or t < soonest:
                        soonest = t
            if fired:
                self.emit("save", {"reminders": self.snapshot()})
                for r in fired:
                    self.emit("alert", {"kind": "reminder", "id": r["id"], "text": r["text"]})
                continue
            self.emit("upcoming", {"next": soonest.timestamp() if soonest else None})
            wait = 60.0 if soonest is None else max(0.5, min(60.0, (soonest - now).total_seconds()))
            self._wake.wait(wait)
            self._wake.clear()

    def snapshot(self):
        with self._lock:
            return [dict(r) for r in self.items]

    def command(self, action, **kw):
        with self._lock:
            if action == "set":
                self.items = [dict(r) for r in kw["reminders"]]
            elif action == "snooze":
                for r in self.items:
                    if r["id"] == kw["id"]:
                        r["snooze_until"] = time.time() + 60 * kw.get("minutes", 10)
            elif action == "done":
                pass  # firing already recorded it
        if action == "snooze":
            self.emit("save", {"reminders": self.snapshot()})
        self._wake.set()

    def stop(self):
        self._stop = True
        self._wake.set()
