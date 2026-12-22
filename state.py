"""Island states, priorities and the alert queue. No Qt.

The window asks `view()` what to show; providers feed activities (ongoing
things such as music or a running timer) and alerts (short pop-ups).
"""
import time
from dataclasses import dataclass, field

IDLE, LINE, COMPACT, EXPANDED, ALERT, HIDDEN = "idle", "line", "compact", "expanded", "alert", "hidden"

# Higher wins. Spec order: timer finished > low battery > charger change > music > idle.
# A running timer is not in that list; it sits just above media (simplest choice).
PRIORITY = {
    "call": 60,
    "saver": 29,
    "timer_done": 50,
    "meeting": 47,
    "reminder": 46,
    "low_battery": 40,
    "level": 35,
    "charger": 30,
    "notify": 28,
    "timer": 25,
    "stopwatch": 24,
    "net": 22,
    "download": 21,
    "media": 20,
    "clip": 12,
}
# alerts that are only worth showing while fresh (seconds); older ones are dropped
MAX_AGE = {"level": 2.0, "clip": 3.0, "notify": 60.0, "net": 30.0, "download": 120.0}
REPLACING = {"charger", "low_battery", "clip", "level", "saver"}
PREEMPT_EXPANDED = 50  # only a finished timer interrupts an open card


@dataclass
class Alert:
    kind: str
    priority: int
    duration: float
    data: dict = field(default_factory=dict)
    created: float = 0.0
    started: float = 0.0


@dataclass
class Activity:
    key: str
    kind: str
    priority: int
    data: dict = field(default_factory=dict)
    since: float = 0.0
    line_ok: bool = False  # e.g. a video whose app is in front: shrink to the line


@dataclass
class View:
    mode: str
    activity: Activity = None
    alert: Alert = None


class IslandState:
    LINE_DELAY = 5.0
    ACTIVITY_LINE_DELAY = 5.0  # thin-line style: music, video, timers... also shrink to the line after this
    STAY_VISIBLE = ("call",)   # an incoming call never shrinks away
    ALERT_GAP = 0.35

    def __init__(self, idle_style="line", clock=time.monotonic):
        self.clock = clock
        self.idle_style = idle_style
        self.activities = {}
        self.queue = []
        self.alert = None
        self.alert_ended = -1e9
        self.expanded = False
        self.hover = False
        self.hidden = False
        self.idle_since = clock()
        self._last_mode = IDLE

    # ---- inputs ----
    def set_activity(self, key, kind, priority=None, data=None, since=None, line_ok=False):
        old = self.activities.get(key)
        self.activities[key] = Activity(
            key, kind, PRIORITY.get(kind, 10) if priority is None else priority, data or {},
            since if since is not None else (old.since if old else self.clock()), line_ok)

    def clear_activity(self, key):
        self.activities.pop(key, None)

    def push_alert(self, kind, duration=3.0, data=None, priority=None, replace=None):
        now = self.clock()
        if kind == "level" and self.alert and self.alert.kind == "level":
            self.alert.data = data or {}  # dragging the volume slider updates the live pill
            self.alert.started = now
            return self.alert
        if replace is None:  # only status alerts replace an older one of their kind; messages all queue
            replace = kind in REPLACING
        if replace:  # a newer charger alert replaces an older one still waiting
            self.queue = [a for a in self.queue if a.kind != kind]
        a = Alert(kind, PRIORITY.get(kind, 10) if priority is None else priority, duration, data or {}, now)
        self.queue.append(a)
        # stable: highest priority first, then oldest first
        self.queue.sort(key=lambda x: (-x.priority, x.created))
        if self.expanded and a.priority >= PREEMPT_EXPANDED and not self.hidden:
            self.expanded = False
        self.tick(now)
        return a

    def expand(self):
        if not self.hidden:
            self.expanded = True

    def collapse(self):
        if self.expanded:
            self.expanded = False
            self.idle_since = self.clock()

    def waiting(self):
        """How many messages are still waiting to be shown (not counting volume/clipboard)."""
        return sum(1 for a in self.queue if a.kind not in ("level", "clip"))

    def dismiss_alert(self):
        if self.alert:
            self.alert = None
            self.alert_ended = self.clock()

    def set_hover(self, on):
        if self.hover != on:
            self.hover = on
            if not on:
                self.idle_since = self.clock()

    def set_hidden(self, on):
        if self.hidden != on:
            self.hidden = on
            if on:
                self.expanded = False
                if self.alert and self.alert.kind not in ("level", "clip"):  # show it again when back
                    self.queue.insert(0, self.alert)
                    self.alert = None
            else:
                self.idle_since = self.clock()

    def set_idle_style(self, style):
        self.idle_style = style

    # ---- time ----
    def tick(self, now=None):
        now = self.clock() if now is None else now
        if self.alert and now >= self.alert.started + self.alert.duration:
            ended = self.alert
            self.alert = None
            self.alert_ended = now
            nxt = next((a for a in self.queue if now - a.created <= MAX_AGE.get(a.kind, 1e9)), None)
            if nxt and nxt.kind == ended.kind and not self.hidden and not self.expanded:
                self.queue.remove(nxt)  # same kind next (e.g. 3 messages): swap the text, keep the pill open
                self.alert = nxt
                nxt.started = now
        self.queue = [a for a in self.queue if now - a.created <= MAX_AGE.get(a.kind, 1e9)]
        level_now = self.queue and self.queue[0].kind == "level"
        if (self.alert is None and self.queue and not self.hidden and not self.expanded
                and (now >= self.alert_ended + self.ALERT_GAP or level_now)):
            self.alert = self.queue.pop(0)
            self.alert.started = now
        top = self.top_activity()
        top_key = top.key if top else None
        if top_key != getattr(self, "_top_key", None):  # something new to show: show it before shrinking
            self._top_key = top_key
            self.top_since = now
        if self._last_mode in (ALERT, EXPANDED, HIDDEN) and self._mode(now) in (LINE, COMPACT):
            self.top_since = now  # after a message or the card: show the pill again for a moment
        mode = self._mode(now)
        if mode in (IDLE, LINE) and self._last_mode not in (IDLE, LINE) and not top:
            self.idle_since = now
            mode = self._mode(now)
        changed = mode != self._last_mode
        self._last_mode = mode
        return changed

    def next_deadline(self, now=None):
        """Monotonic time at which tick() may change the view, or None."""
        now = self.clock() if now is None else now
        t = []
        if self.alert:
            t.append(self.alert.started + self.alert.duration)
        elif self.queue and not self.hidden and not self.expanded:
            t.append(max(now, self.alert_ended + self.ALERT_GAP))
        if self._mode(now) == IDLE and self.idle_style == "line" and not self.hover:
            t.append(self.idle_since + self.LINE_DELAY)
        if self._mode(now) == COMPACT and self._act_shrinks():
            t.append(self._act_line_at())
        return min(t) if t else None

    # ---- output ----
    def prefer(self, key):
        """Swap the two pills: the given activity becomes the main one."""
        self.preferred = key

    def _ranked(self):
        pref = getattr(self, "preferred", None)
        acts = sorted(self.activities.values(), key=lambda a: (a.priority, a.since), reverse=True)
        if pref and pref in self.activities and acts and acts[0].priority < PRIORITY["call"]:
            acts.sort(key=lambda a: a.key != pref)
        return acts

    def top_activity(self):
        r = self._ranked()
        return r[0] if r else None

    def second_activity(self):
        """The next activity, shown as a small second pill beside the main one."""
        r = self._ranked()
        return r[1] if len(r) > 1 else None

    def _mode(self, now):
        if self.hidden:
            return HIDDEN
        if self.alert:
            return ALERT
        if self.expanded:
            return EXPANDED
        act = self.top_activity()
        if act:
            if not self.hover and (act.line_ok or (self._act_shrinks() and now >= self._act_line_at())):
                return LINE
            return COMPACT
        if self.idle_style == "line" and not self.hover and now - self.idle_since >= self.LINE_DELAY:
            return LINE
        return IDLE

    def _act_shrinks(self):
        act = self.top_activity()
        return bool(act) and self.idle_style == "line" and act.kind not in self.STAY_VISIBLE and not self.hover

    def _act_line_at(self):
        return max(getattr(self, "top_since", 0.0), self.idle_since) + self.ACTIVITY_LINE_DELAY

    def view(self, now=None):
        now = self.clock() if now is None else now
        mode = self._mode(now)
        return View(mode, self.top_activity(), self.alert if mode == ALERT else None)
