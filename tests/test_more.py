import datetime as dt

from conftest import FakeClock
from providers.notifications import is_call, is_missed
from providers.system import parse_ics
from providers.timer import TimerProvider
from state import ALERT, IslandState


def test_call_detection():
    assert is_call("WhatsApp", ["Mom", "Incoming voice call"])
    assert is_call("Phone Link", ["+91 98xxxx", "is calling"])
    assert is_call("Microsoft Teams", ["Rahul", "Teams call"])
    assert not is_call("Outlook", ["New mail", "Budget review"])
    assert is_missed(["Missed voice call"])


def test_parse_ics():
    ics = ("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:Standup\r\nDTSTART:20261222T093000\r\nEND:VEVENT\r\n"
           "BEGIN:VEVENT\r\nSUMMARY:All day\r\nDTSTART;VALUE=DATE:20261222\r\nEND:VEVENT\r\n"
           "BEGIN:VEVENT\r\nSUMMARY:Weekly\r\nDTSTART:20261222T110000\r\nRRULE:FREQ=WEEKLY\r\nEND:VEVENT\r\nEND:VCALENDAR")
    ev = parse_ics(ics)
    assert ev == [(dt.datetime(2026, 12, 22, 9, 30), "Standup")]


def test_second_pill_and_swap():
    s = IslandState(clock=FakeClock())
    s.set_activity("media", "media")
    s.set_activity("timer", "timer")
    assert s.top_activity().key == "timer" and s.second_activity().key == "media"
    s.prefer("media")
    assert s.top_activity().key == "media" and s.second_activity().key == "timer"
    s.set_activity("call:1", "call")
    assert s.top_activity().key == "call:1"  # a call always wins


def test_level_alert_updates_in_place_and_stale_alerts_drop():
    c = FakeClock()
    s = IslandState(clock=c)
    s.push_alert("level", 1.6, {"value": 10})
    a = s.alert
    c.advance(0.5)
    s.push_alert("level", 1.6, {"value": 20})
    assert s.alert is a and a.data["value"] == 20 and not s.queue
    s.set_hidden(True)
    s.push_alert("notify", 4.0, {})
    c.advance(120)
    s.set_hidden(False)
    s.tick()
    assert s.view().mode != ALERT  # a two-minute-old notification is not shown late


def test_pomodoro_cycles_and_stopwatch():
    c = FakeClock(0)
    ev = []
    p = TimerProvider(clock=c)
    p.start(lambda e, d=None: ev.append((e, d)))
    p.command("pomodoro", work=25, brk=5)
    assert p.model.total == 1500
    c.advance(1500)
    p.command("check")
    done = [d for e, d in ev if e == "done"]
    assert done[-1]["pomodoro"] == "break" and done[-1]["count"] == 1
    assert p.model.total == 300 and p.model.running
    p.command("cancel")
    assert p.pomo is None
    p.command("sw_start")
    c.advance(10)
    p.command("sw_pause")
    c.advance(100)
    assert abs(p.snapshot()["sw"]["elapsed"] - 10) < 1e-6
    p.command("sw_reset")
    assert p.snapshot()["sw"]["elapsed"] == 0
    p.stop()
