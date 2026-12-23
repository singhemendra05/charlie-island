import pytest

import island


@pytest.fixture
def screen(monkeypatch):
    """A foreground window that covers the whole screen; returns a setter for its exe name."""
    monkeypatch.setattr(island, "is_fullscreen", lambda fg, mon: True)
    monkeypatch.setattr(island, "presentation_busy", lambda: True)
    return lambda exe: monkeypatch.setattr(island, "exe_of", lambda h: exe)


def test_snipping_tool_does_not_hide_charlie(screen):
    screen("snippingtool.exe")
    assert island.should_hide_for(1, 2, 0, was_hidden=False) is False


def test_snipping_over_a_game_keeps_charlie_hidden(screen):
    screen("snippingtool.exe")
    assert island.should_hide_for(1, 2, 0, was_hidden=True) is True


def test_full_screen_game_still_hides_charlie(screen):
    screen("game.exe")
    assert island.should_hide_for(1, 2, 0, was_hidden=False) is True
    assert island.should_hide_for(2, 2, 0, was_hidden=True) is False  # Charlie himself in front


@pytest.mark.parametrize("recording, hidden", [(True, False), (False, True)])
def test_busy_is_ignored_only_while_recording(monkeypatch, recording, hidden):
    """An ordinary window in front, Windows says "busy": hide, unless Snipping Tool is the reason."""
    monkeypatch.setattr(island, "exe_of", lambda h: "msedge.exe")
    monkeypatch.setattr(island, "is_fullscreen", lambda fg, mon: False)
    monkeypatch.setattr(island, "presentation_busy", lambda: True)
    monkeypatch.setattr(island, "capture_tool_open", lambda: recording)
    assert island.should_hide_for(1, 2, 0, was_hidden=False) is hidden


def test_full_screen_game_hides_charlie_while_recording(screen, monkeypatch):
    screen("game.exe")
    monkeypatch.setattr(island, "capture_tool_open", lambda: True)
    assert island.should_hide_for(1, 2, 0, was_hidden=False) is True
