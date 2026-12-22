import threading

import pytest

from conftest import FakeClock
from providers.timer import TimerModel, TimerProvider, fmt_clock, parse_duration


def test_start_pause_resume_cancel():
    c = FakeClock(0)
    t = TimerModel(c)
    t.start(300)
    c.advance(100)
    assert t.remaining() == 200 and abs(t.progress() - 1 / 3) < 1e-9
    t.pause()
    c.advance(1000)
    assert t.paused and t.remaining() == 200
    t.resume()
    c.advance(50)
    assert t.remaining() == 150
    t.cancel()
    assert not t.active and t.remaining() == 0


def test_finished_and_persistence_across_restart():
    c = FakeClock(0)
    t = TimerModel(c)
    t.start(60)
    saved = t.to_dict()
    t2 = TimerModel(c)          # "restart"
    t2.load(saved)
    c.advance(30)
    assert t2.remaining() == 30
    c.advance(31)               # e.g. the PC slept past the end
    assert t2.finished()


def test_paused_persistence():
    c = FakeClock(0)
    t = TimerModel(c)
    t.start(60)
    c.advance(10)
    t.pause()
    t2 = TimerModel(c)
    t2.load(t.to_dict())
    c.advance(999)
    assert t2.paused and t2.remaining() == 50


def test_bad_length():
    with pytest.raises(ValueError):
        TimerModel().start(0)


@pytest.mark.parametrize("text,secs", [("7", 420), ("7:30", 450), ("1h20", 4800), ("5mabc", None), ("5 min", 300), ("2 hours", 7200), ("1h5m", 3900), ("1h20m", 4800), ("90s", 90),
                                       ("1h 5m", 3900), ("0", None), ("abc", None), ("", None), ("25", 1500),
                                       ("1:00:00", 3600)])
def test_parse_duration(text, secs):
    assert parse_duration(text) == secs


def test_fmt_clock():
    assert fmt_clock(0) == "0:00"
    assert fmt_clock(0.2) == "0:01"
    assert fmt_clock(125) == "2:05"
    assert fmt_clock(3725) == "1:02:05"


def test_provider_finishes_late_after_restart():
    c = FakeClock(1000)
    events = []
    saved = {"end": 900.0, "total": 300.0}  # ended while the app was closed
    store = {}
    p = TimerProvider(saved=saved, save=lambda d: store.__setitem__("t", d), clock=c)
    p.start(lambda e, d=None: events.append((e, d)))
    assert events[0][0] == "done" and events[0][1]["late"] is True
    assert store["t"] is None


def test_provider_fires_done_once():
    events = []
    done = threading.Event()

    def emit(e, d=None):
        events.append(e)
        if e == "done":
            done.set()

    p = TimerProvider()
    p.start(emit)
    p.command("start", seconds=0.15)
    assert done.wait(2)
    p.command("check")
    assert events.count("done") == 1
    p.stop()
