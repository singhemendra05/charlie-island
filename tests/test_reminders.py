import datetime as dt

from providers.reminders import RemindersProvider, describe, new_reminder, next_due

D = dt.datetime


def test_once_today_then_done():
    now = D(2026, 12, 22, 10, 0)
    r = new_reminder("Call mom", "once", at="18:30", created=now.timestamp())
    assert next_due(r, now) == D(2026, 12, 22, 18, 30)
    r["last"] = D(2026, 12, 22, 18, 30, 5).timestamp()
    assert next_due(r, D(2026, 12, 22, 19, 0)) is None


def test_once_time_already_passed_goes_to_tomorrow():
    now = D(2026, 12, 22, 20, 0)
    r = new_reminder("x", "once", at="18:30", created=now.timestamp())
    assert next_due(r, now) == D(2026, 12, 23, 18, 30)


def test_once_on_date():
    r = new_reminder("Gift", "once", at="09:00", date="2026-12-24")
    assert next_due(r, D(2026, 12, 22, 9)) == D(2026, 12, 24, 9, 0)


def test_daily_weekdays_only():
    r = new_reminder("Standup", "daily", at="10:00", days=[0, 1, 2, 3, 4])
    fri = D(2026, 12, 25, 11, 0)                    # a Friday, after 10:00
    assert next_due(r, fri) == D(2026, 12, 28, 10, 0)  # next Monday
    r["last"] = D(2026, 12, 28, 10, 0, 3).timestamp()
    assert next_due(r, D(2026, 12, 28, 10, 1)) == D(2026, 12, 29, 10, 0)


def test_every_respects_hours():
    created = D(2026, 12, 22, 20, 30)
    r = new_reminder("Water", "every", every_min=45, created=created.timestamp(), **{"from": "09:00", "to": "21:00"})
    assert next_due(r, created) == D(2026, 12, 22, 21, 0) or next_due(r, created) == D(2026, 12, 23, 9, 0)
    r["last"] = D(2026, 12, 22, 20, 50).timestamp()
    assert next_due(r, D(2026, 12, 22, 20, 51)) == D(2026, 12, 23, 9, 0)
    r["last"] = D(2026, 12, 23, 9, 0).timestamp()
    assert next_due(r, D(2026, 12, 23, 9, 1)) == D(2026, 12, 23, 9, 45)


def test_off_and_snooze():
    now = D(2026, 12, 22, 10, 0)
    r = new_reminder("x", "daily", at="11:00")
    r["on"] = False
    assert next_due(r, now) is None
    r["on"] = True
    r["snooze_until"] = (now + dt.timedelta(minutes=10)).timestamp()
    assert next_due(r, now) == now + dt.timedelta(minutes=10)


def test_bad_time_is_ignored():
    assert next_due(new_reminder("x", "daily", at="25:99"), D(2026, 1, 1)) is None


def test_describe():
    assert "Daily at 10:00" in describe(new_reminder("x", "daily", at="10:00", days=[0, 1]))
    assert describe(new_reminder("x", "every", every_min=30)).startswith("Every 30 min")


def test_provider_fires_due_reminder():
    now = D(2026, 12, 22, 10, 0, 30)
    r = new_reminder("Stretch", "once", at="10:00", created=D(2026, 12, 22, 9).timestamp())
    events = []
    p = RemindersProvider([r], clock=lambda: now)
    p.emit = lambda e, d=None: events.append((e, d))
    p._stop = False
    # run one pass of the loop by hand
    import threading
    t = threading.Thread(target=p._loop, daemon=True)
    t.start()
    import time
    time.sleep(0.3)
    p.stop()
    kinds = [e for e, _ in events]
    assert "alert" in kinds and kinds.count("alert") == 1
