import json

import settings as S


def test_missing_file_gives_defaults(tmp_path):
    s = S.Settings(str(tmp_path / "settings.json"))
    assert s.data == S.DEFAULTS


def test_damaged_file_falls_back_and_is_kept(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("{not json", encoding="utf-8")
    s = S.Settings(str(p))
    assert s.data == S.DEFAULTS
    assert (tmp_path / "settings.json.bad").exists()


def test_wrong_types_and_values_are_ignored(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"sound": "yes", "idle_style": "sparkles", "size": "huge", "position": "x",
                             "features": {"media": False, "bogus": 1}, "unknown": 5, "timer": {"end": "soon"}}))
    s = S.Settings(str(p))
    assert s["sound"] is True and s["idle_style"] == "line" and s["size"] == "normal"
    assert s["position"] is None and s["timer"] is None
    assert s.feature("media") is False and "bogus" not in s["features"] and "unknown" not in s.data


def test_round_trip(tmp_path):
    p = tmp_path / "sub" / "settings.json"
    s = S.Settings(str(p))
    s["position"] = [960, 0]
    s["timer"] = {"end": 123.0, "total": 60}
    s.set_feature("battery", False)
    s2 = S.Settings(str(p))
    assert s2["position"] == [960, 0] and s2["timer"]["total"] == 60 and not s2.feature("battery")


def test_top_level_not_object(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("[1,2,3]")
    assert S.Settings(str(p)).data == S.DEFAULTS


def test_autostart_adds_and_removes_cleanly():
    name = "CharlieIslandTest"
    try:
        S.set_autostart(True, name)
        assert S.autostart_enabled(name)
    finally:
        S.set_autostart(False, name)
    assert not S.autostart_enabled(name)
    S.set_autostart(False, name)  # removing twice is fine
