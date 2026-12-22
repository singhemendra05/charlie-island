from conftest import FakeClock
from state import ALERT, COMPACT, EXPANDED, HIDDEN, IDLE, LINE, IslandState


def make(style="line"):
    c = FakeClock()
    return IslandState(style, clock=c), c


def test_idle_then_line_after_5s():
    s, c = make()
    s.tick()
    assert s.view().mode == IDLE
    c.advance(4.9); s.tick()
    assert s.view().mode == IDLE
    c.advance(0.2); s.tick()
    assert s.view().mode == LINE


def test_pill_style_never_lines():
    s, c = make("pill")
    c.advance(60); s.tick()
    assert s.view().mode == IDLE


def test_hover_wakes_line_and_restarts_countdown():
    s, c = make()
    c.advance(6); s.tick()
    assert s.view().mode == LINE
    s.set_hover(True); s.tick()
    assert s.view().mode == IDLE
    c.advance(30); s.tick()
    assert s.view().mode == IDLE  # stays awake while hovered
    s.set_hover(False); s.tick()
    c.advance(4); s.tick()
    assert s.view().mode == IDLE
    c.advance(1.5); s.tick()
    assert s.view().mode == LINE


def test_priorities_timer_over_media():
    s, c = make()
    s.set_activity("media", "media")
    s.tick()
    assert s.view().mode == COMPACT and s.view().activity.kind == "media"
    s.set_activity("timer", "timer")
    assert s.view().activity.kind == "timer"
    s.clear_activity("timer")
    assert s.view().activity.kind == "media"


def test_alert_shows_then_returns():
    s, c = make()
    s.set_activity("media", "media")
    s.push_alert("charger", 3.0)
    assert s.view().mode == ALERT
    c.advance(3.01); s.tick()
    assert s.view().mode == COMPACT


def test_alerts_queue_never_overlap_and_priority_order():
    s, c = make()
    s.push_alert("charger", 3.0)            # starts at once
    s.push_alert("low_battery", 3.0)
    s.push_alert("timer_done", 5.0)
    assert s.view().alert.kind == "charger"  # the running alert is never cut short
    c.advance(3.0); s.tick()
    assert s.view().mode != ALERT            # short gap between alerts
    c.advance(s.ALERT_GAP); s.tick()
    assert s.view().alert.kind == "timer_done"  # highest priority waiting goes next
    c.advance(5.0); s.tick()
    c.advance(s.ALERT_GAP); s.tick()
    assert s.view().alert.kind == "low_battery"
    c.advance(3.0); s.tick()
    assert s.view().mode in (IDLE, LINE)


def test_newer_charger_alert_replaces_waiting_one():
    s, c = make()
    s.push_alert("timer_done", 5.0)
    s.push_alert("charger", 3.0, {"plugged": True})
    s.push_alert("charger", 3.0, {"plugged": False})
    assert len(s.queue) == 1 and s.queue[0].data["plugged"] is False


def test_expanded_holds_alerts_except_timer_done():
    s, c = make()
    s.expand(); s.tick()
    s.push_alert("charger", 3.0)
    assert s.view().mode == EXPANDED
    s.push_alert("timer_done", 5.0)
    s.tick()
    assert s.view().mode == ALERT and s.view().alert.kind == "timer_done"


def test_hidden_holds_alerts_until_shown():
    s, c = make()
    s.set_hidden(True)
    s.push_alert("timer_done", 5.0)
    c.advance(20); s.tick()
    assert s.view().mode == HIDDEN
    s.set_hidden(False); s.tick()
    assert s.view().mode == ALERT


def test_line_ok_activity_shows_line_unless_hovered():
    s, c = make()
    s.set_activity("media", "media", line_ok=True)
    assert s.view().mode == LINE
    s.set_hover(True)
    assert s.view().mode == COMPACT


def test_collapse_and_deadline():
    s, c = make()
    s.expand(); s.tick()
    assert s.view().mode == EXPANDED
    s.collapse(); s.tick()
    assert s.view().mode == IDLE
    assert abs(s.next_deadline() - (c.t + 5.0)) < 1e-6
    s.push_alert("charger", 3.0)
    assert s.next_deadline() == s.alert.started + 3.0


def test_messages_arriving_together_all_get_shown():
    c = FakeClock()
    s = IslandState(clock=c)
    for who in ("A", "B", "C"):
        s.push_alert("notify", 4.0, {"title": who})
    shown = []
    for _ in range(40):
        s.tick()
        if s.alert and (not shown or shown[-1] is not s.alert):
            shown.append(s.alert)
        c.advance(0.5)
    assert [a.data["title"] for a in shown] == ["A", "B", "C"]


def test_message_waits_while_hidden_and_shows_after():
    c = FakeClock()
    s = IslandState(clock=c)
    s.push_alert("notify", 4.0, {"title": "A"})
    assert s.alert and s.alert.data["title"] == "A"
    c.advance(1)
    s.set_hidden(True)      # e.g. stepping aside for a NitroSense pop-up
    c.advance(10)
    s.tick()
    assert s.alert is None and s.waiting() == 1
    s.set_hidden(False)
    c.advance(1)
    s.tick()
    assert s.alert and s.alert.data["title"] == "A"


def _run(s, c, secs, step=0.25):
    modes = []
    for _ in range(int(secs / step)):
        s.tick()
        modes.append(s.view().mode)
        c.advance(step)
    return modes


def test_thin_line_style_shrinks_music_after_a_few_seconds_and_stays_thin():
    c = FakeClock()
    s = IslandState(idle_style="line", clock=c)
    s.set_activity("media", "media")
    modes = _run(s, c, 12)
    assert modes[0] == COMPACT                       # shown first
    assert modes[-1] == LINE                         # then thin
    first_line = modes.index(LINE)
    assert all(m == LINE for m in modes[first_line:])  # no flicker back
    s.set_hover(True)
    s.tick()
    assert s.view().mode == COMPACT                  # hover brings it back
    s.set_hover(False)
    assert _run(s, c, 7)[-1] == LINE


def test_small_pill_style_and_calls_stay_visible():
    c = FakeClock()
    s = IslandState(idle_style="pill", clock=c)
    s.set_activity("timer", "timer")
    assert _run(s, c, 10)[-1] == COMPACT
    s2 = IslandState(idle_style="line", clock=c)
    s2.set_activity("call:1", "call")
    assert _run(s2, c, 10)[-1] == COMPACT


def test_new_activity_shows_before_shrinking():
    c = FakeClock()
    s = IslandState(idle_style="line", clock=c)
    s.set_activity("timer", "timer")
    _run(s, c, 8)
    s.set_activity("media", "media", priority=99)  # music starts: becomes the main pill
    s.tick()
    assert s.view().mode == COMPACT
