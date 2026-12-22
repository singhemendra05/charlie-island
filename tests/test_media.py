from providers.media import PAUSED, PLAYING, MediaSelector, app_key, classify, is_app_foreground


def sess(key, status, app="Spotify.exe"):
    return {"key": key, "status": status, "app": app}


def test_classify():
    assert classify("MSEdge", 1) == "video"           # Chromium says Music for YouTube
    assert classify("Chrome", 0) == "video"
    assert classify("Spotify.exe", 1) == "music"
    assert classify("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify", 0) == "music"
    assert classify("Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic", 2) == "video"
    assert classify("Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic", 1) == "music"
    assert classify("VLC", 0) == "video"
    assert classify("something.unknown", 0) == "music"  # unsure: music view


def test_app_key_and_foreground():
    assert app_key("Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic") == "microsoft.zunemusic"
    assert app_key("Spotify.exe") == "spotify"
    assert is_app_foreground("MSEdge", "msedge.exe")
    assert is_app_foreground("Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic", "microsoft.media.player.exe")
    assert not is_app_foreground("MSEdge", "code.exe")
    assert not is_app_foreground("MSEdge", "")


def test_two_second_debounce():
    m = MediaSelector()
    assert m.update([sess("a", PLAYING)], 0.0) == (None, None)
    assert m.next_check(0.0) == 2.0
    assert m.update([sess("a", PLAYING)], 1.9)[0] is None
    assert m.update([sess("a", PLAYING)], 2.0)[0] == "a"


def test_short_preview_never_shows():
    m = MediaSelector()
    m.update([sess("a", PLAYING)], 0.0)
    assert m.update([sess("a", PAUSED)], 1.0) == (None, None)
    assert m.update([], 1.5) == (None, None)


def test_most_recent_start_wins():
    m = MediaSelector()
    m.update([sess("music", PLAYING)], 0)
    m.update([sess("music", PLAYING)], 3)
    m.update([sess("music", PLAYING), sess("video", PLAYING, "MSEdge")], 10)
    assert m.update([sess("music", PLAYING), sess("video", PLAYING, "MSEdge")], 11)[0] == "music"
    assert m.update([sess("music", PLAYING), sess("video", PLAYING, "MSEdge")], 12)[0] == "video"
    # the music is paused and resumed: now it is the most recent
    m.update([sess("music", PAUSED), sess("video", PLAYING, "MSEdge")], 20)
    assert m.update([sess("music", PLAYING), sess("video", PLAYING, "MSEdge")], 21)[0] == "music"


def test_paused_stays_then_goes_idle():
    m = MediaSelector()
    m.update([sess("a", PLAYING)], 0)
    m.update([sess("a", PLAYING)], 2)
    assert m.update([sess("a", PAUSED)], 5)[0] == "a"
    assert m.update([sess("a", PAUSED)], 34)[0] == "a"
    assert m.update([sess("a", PAUSED)], 35.1)[0] is None
    assert m.latest() == "a"


def test_session_removed():
    m = MediaSelector()
    m.update([sess("a", PLAYING)], 0)
    m.update([sess("a", PLAYING)], 2)
    assert m.update([], 3) == (None, None)
    assert m.latest() is None
