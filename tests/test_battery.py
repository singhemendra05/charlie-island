from providers.battery import BatteryAlerts, BatteryProvider


def kinds(out):
    return [k for k, _ in out]


def test_no_charger_alert_on_first_reading():
    b = BatteryAlerts()
    assert b.update(80, True) == []


def test_charger_connect_and_remove():
    b = BatteryAlerts()
    b.update(80, False)
    out = b.update(80, True)
    assert kinds(out) == ["charger"] and out[0][1]["plugged"] is True
    out = b.update(80, False)
    assert kinds(out) == ["charger"] and out[0][1]["plugged"] is False
    assert b.update(80, False) == []


def test_low_alerts_once_each():
    b = BatteryAlerts()
    b.update(25, False)
    assert kinds(b.update(20, False)) == ["low_battery"]
    assert b.update(19, False) == []
    assert b.update(15, False) == []
    out = b.update(10, False)
    assert kinds(out) == ["low_battery"] and out[0][1]["level"] == 10
    assert b.update(5, False) == []


def test_rearm_only_after_charging_above_level():
    b = BatteryAlerts()
    b.update(20, False)                      # fires 20
    b.update(20, True)                       # plug in
    b.update(20, False)                      # unplugged again at 20: no repeat
    assert "low_battery" not in kinds(b.update(19, False))
    b.update(21, True)                       # charged above 20
    b.update(21, False)
    assert kinds(b.update(20, False)) == ["low_battery"]


def test_starting_below_both_levels_gives_one_alert():
    b = BatteryAlerts()
    out = b.update(8, False)
    assert kinds(out) == ["low_battery"] and out[0][1]["level"] == 10
    assert b.update(7, False) == []


def test_no_low_alert_while_plugged():
    b = BatteryAlerts()
    assert b.update(5, True) == []


def test_provider_reports_no_battery_and_no_alerts():
    events = []
    p = BatteryProvider(reader=lambda: (False, None, True), fallback_interval=3600)
    p.start(lambda e, d=None: events.append((e, d)))
    assert events == [("battery", {"has": False, "percent": None, "plugged": True})]
    p.stop()


def test_provider_emits_alerts_on_change():
    state = {"v": (True, 50, False)}
    events = []
    p = BatteryProvider(reader=lambda: state["v"], fallback_interval=3600)
    p.start(lambda e, d=None: events.append((e, d)))
    state["v"] = (True, 50, True)
    p.command("check")
    assert ("alert", {"plugged": True, "percent": 50, "kind": "charger"}) in events
    p.stop()

