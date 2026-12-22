"""Music and video through Windows media sessions
(GlobalSystemMediaTransportControlsSessionManager, via the PyWinRT packages).

Event driven: subscribes to the session manager's and each session's change
events; nothing is polled. WinRT runs on its own asyncio thread; snapshots are
emitted to the UI thread through the provider's thread-safe emit().
"""
import asyncio
import logging
import threading
import time

from . import Provider

log = logging.getLogger("charlie.media")

PLAYING, PAUSED = 4, 5           # GlobalSystemMediaTransportControlsSessionPlaybackStatus
TYPE_MUSIC, TYPE_VIDEO = 1, 2    # Windows.Media.MediaPlaybackType

BROWSERS = {"msedge", "chrome", "firefox", "brave", "opera", "operagx", "vivaldi", "arc"}
VIDEO_APPS = {"vlc", "org.videolan.vlc", "microsoft.zunevideo", "mpc-hc", "mpc-hc64", "mpc-be", "mpc-be64",
              "potplayer", "potplayermini64", "netflix", "disney", "primevideo", "plex", "kodi", "mpv"}
MUSIC_APPS = {"spotify", "spotifyab.spotifymusic", "itunes", "applemusic", "foobar2000", "musicbee", "aimp",
              "tidal", "deezer", "amazonmusic", "winamp"}

APP_NAMES = {"msedge": "Edge", "chrome": "Chrome", "firefox": "Firefox", "brave": "Brave", "opera": "Opera",
             "vivaldi": "Vivaldi", "spotify": "Spotify", "spotifyab.spotifymusic": "Spotify",
             "microsoft.zunemusic": "Media Player", "microsoft.zunevideo": "Films & TV", "vlc": "VLC",
             "org.videolan.vlc": "VLC"}
# media session app -> foreground process names that count as "that app is in front"
APP_EXES = {"microsoft.zunemusic": {"microsoft.media.player"}, "microsoft.zunevideo": {"video.ui"},
            "spotifyab.spotifymusic": {"spotify"}, "org.videolan.vlc": {"vlc"}}


def app_key(aumid):
    """'MSEdge' -> 'msedge'; 'Spotify.exe' -> 'spotify'; 'Microsoft.ZuneMusic_8wekyb3d8bbwe!App' -> 'microsoft.zunemusic'."""
    a = (aumid or "").strip().lower()
    a = a.split("!")[0]
    if "_" in a and "." in a.split("_")[0]:
        a = a.split("_")[0]
    a = a.replace("\\", "/").split("/")[-1]
    if a.endswith(".exe"):
        a = a[:-4]
    return a


def app_name(aumid):
    k = app_key(aumid)
    if k in APP_NAMES:
        return APP_NAMES[k]
    base = k.split(".")[-1] if "." in k else k
    return base[:1].upper() + base[1:] if base else "Media"


def classify(aumid, playback_type):
    """'video' or 'music'. Playback type first, then the source app; music when unsure.

    Chromium browsers report every tab (YouTube included) as Music, so for
    browsers only an explicit Video type is trusted and otherwise the browser
    is treated as video.
    """
    k = app_key(aumid)
    if playback_type == TYPE_VIDEO:
        return "video"
    if k in BROWSERS or k in VIDEO_APPS:
        return "video"
    if playback_type == TYPE_MUSIC or k in MUSIC_APPS:
        return "music"
    return "music"


def is_app_foreground(aumid, fg_exe):
    if not fg_exe:
        return False
    fg = fg_exe.lower().removesuffix(".exe")
    k = app_key(aumid)
    return fg == k or fg in APP_EXES.get(k, ()) or (k.split(".")[-1] == fg)


class MediaSelector:
    """Chooses which session the island shows.

    - A session must play for DEBOUNCE seconds before it counts (no flicker from
      previews and autoplay clips).
    - Among playing sessions, the one that started most recently wins.
    - A paused session stays shown for PAUSE_KEEP seconds, then the pill goes idle
      (it is still reachable in the expanded card).
    """
    DEBOUNCE = 2.0
    PAUSE_KEEP = 30.0

    def __init__(self):
        self.info = {}

    def update(self, sessions, now):
        keys = {s["key"] for s in sessions}
        for k in list(self.info):
            if k not in keys:
                del self.info[k]
        for s in sessions:
            i = self.info.setdefault(s["key"], {"playing_since": None, "eligible": False, "started": None,
                                                "paused_at": None, "touched": now})
            if s["status"] == PLAYING:
                if i["playing_since"] is None:          # (re)started playing
                    i["playing_since"] = now
                    i["paused_at"] = None
                    if i["eligible"]:                   # known session resumed: no wait
                        i["started"] = now
                if not i["eligible"] and now - i["playing_since"] >= self.DEBOUNCE:
                    i["eligible"] = True
                    i["started"] = i["playing_since"]
                i["touched"] = now
            else:
                if i["playing_since"] is not None and i["eligible"]:
                    i["paused_at"] = now
                i["playing_since"] = None
        return self.choose(now)

    def choose(self, now):
        playing = [(k, i) for k, i in self.info.items() if i["playing_since"] is not None and i["eligible"]]
        if playing:
            k, i = max(playing, key=lambda kv: kv[1]["started"])
            return k, i["started"]
        paused = [(k, i) for k, i in self.info.items()
                  if i["eligible"] and i["paused_at"] is not None and now - i["paused_at"] < self.PAUSE_KEEP]
        if paused:
            k, i = max(paused, key=lambda kv: kv[1]["paused_at"])
            return k, i["started"] or i["paused_at"]
        return None, None

    def next_check(self, now):
        t = []
        for i in self.info.values():
            if i["playing_since"] is not None and not i["eligible"]:
                t.append(i["playing_since"] + self.DEBOUNCE)
            if i["eligible"] and i["paused_at"] is not None and now - i["paused_at"] < self.PAUSE_KEEP:
                t.append(i["paused_at"] + self.PAUSE_KEEP)
        return min(t) if t else None

    def latest(self):
        """Most recently active session key, for the expanded card when nothing is current."""
        if not self.info:
            return None
        return max(self.info.items(), key=lambda kv: kv[1]["touched"])[0]


def _td(v):
    try:
        return v.total_seconds()
    except Exception:
        return 0.0


class MediaProvider(Provider):
    """Events: 'sessions' {sessions: [dict]}, 'thumb' {key, data(bytes) or None}, 'unavailable' {}."""
    name = "media"

    def __init__(self):
        self.loop = None
        self.manager = None
        self.sessions = {}      # key -> winrt session
        self.tokens = []        # (session, remove_fn_name, token)
        self.thumb_sig = {}
        self._pending = None
        self._mgr_tokens = []

    # ---- thread ----
    def start(self, emit):
        self.emit = emit
        ready = threading.Event()
        self._err = None

        def run():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            ready.set()
            try:
                self.loop.run_until_complete(self._init())
                self.loop.run_forever()
            except Exception as e:
                log.exception("media thread failed")
                self._err = e
                emit("unavailable", {"error": str(e)})

        threading.Thread(target=run, name="media-winrt", daemon=True).start()
        ready.wait(5)

    async def _init(self):
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
        self.manager = await Manager.request_async()
        self._mgr_tokens.append(("remove_sessions_changed", self.manager.add_sessions_changed(lambda *a: self._poke(True))))
        self._poke(True)

    def _poke(self, resubscribe=False):
        """Called from any WinRT thread: refresh soon (debounced)."""
        loop = self.loop
        if loop and not loop.is_closed():
            loop.call_soon_threadsafe(self._schedule, resubscribe)

    def _schedule(self, resubscribe):
        self._resub = getattr(self, "_resub", False) or resubscribe
        if self._pending and not self._pending.done():
            return
        self._pending = asyncio.ensure_future(self._refresh_later())

    async def _refresh_later(self):
        await asyncio.sleep(0.12)
        resub, self._resub = self._resub, False
        try:
            await self._refresh(resub)
        except Exception:
            log.exception("media refresh failed")

    def _unsubscribe(self):
        for s, rm, tok in self.tokens:
            try:
                getattr(s, rm)(tok)
            except Exception:
                pass
        self.tokens = []

    async def _refresh(self, resub):
        raw = list(self.manager.get_sessions())
        seen, sessions = {}, {}
        for s in raw:
            aumid = s.source_app_user_model_id or "unknown"
            n = seen.get(aumid, 0)
            seen[aumid] = n + 1
            sessions[f"{aumid}#{n}"] = s
        if resub or set(sessions) != set(self.sessions):
            self._unsubscribe()
            for s in sessions.values():
                for add, rm in (("add_media_properties_changed", "remove_media_properties_changed"),
                                ("add_playback_info_changed", "remove_playback_info_changed"),
                                ("add_timeline_properties_changed", "remove_timeline_properties_changed")):
                    try:
                        self.tokens.append((s, rm, getattr(s, add)(lambda *a: self._poke())))
                    except Exception:
                        pass
        self.sessions = sessions
        out = []
        for key, s in sessions.items():
            try:
                out.append(await self._snapshot(key, s))
            except Exception:
                log.debug("session %s unreadable", key, exc_info=True)
        for k in list(self.thumb_sig):
            if k not in sessions:
                del self.thumb_sig[k]
        self.emit("sessions", {"sessions": out, "time": time.monotonic()})

    async def _snapshot(self, key, s):
        aumid = s.source_app_user_model_id or ""
        title = artist = album = ""
        ptype = None
        thumb = None
        try:
            p = await s.try_get_media_properties_async()
            if p:
                title, artist, album = p.title or "", p.artist or "", p.album_title or ""
                ptype = p.playback_type
                thumb = p.thumbnail
                if not artist:
                    artist = p.album_artist or p.subtitle or ""
        except Exception:
            pass
        status, can = 0, {}
        try:
            pi = s.get_playback_info()
            status = int(pi.playback_status)
            if ptype is None:
                ptype = pi.playback_type
            c = pi.controls
            can = {"play_pause": bool(c.is_play_pause_toggle_enabled or c.is_play_enabled or c.is_pause_enabled),
                   "next": bool(c.is_next_enabled), "prev": bool(c.is_previous_enabled),
                   "seek": bool(c.is_playback_position_enabled)}
            rate = pi.playback_rate or 1.0
        except Exception:
            rate = 1.0
        try:
            ptype = int(ptype) if ptype is not None else 0
        except Exception:
            ptype = 0
        pos = end = 0.0
        stamp = None
        try:
            t = s.get_timeline_properties()
            pos, end = _td(t.position), _td(t.end_time) - _td(t.start_time)
            stamp = t.last_updated_time.timestamp()
        except Exception:
            pass
        sig = (title, artist, album)
        if self.thumb_sig.get(key) != sig:
            self.thumb_sig[key] = sig
            asyncio.ensure_future(self._send_thumb(key, thumb))
        return {"key": key, "app": aumid, "app_name": app_name(aumid), "title": title, "artist": artist,
                "album": album, "status": status, "type": ptype, "kind": classify(aumid, ptype),
                "can": can, "position": pos, "duration": end, "stamp": stamp, "rate": float(rate or 1.0)}

    async def _send_thumb(self, key, ref):
        data = None
        if ref is not None:
            try:
                from winrt.windows.storage.streams import Buffer, InputStreamOptions
                st = await ref.open_read_async()
                n = int(st.size)
                if 0 < n < 8_000_000:
                    buf = Buffer(n)
                    r = await st.read_async(buf, n, InputStreamOptions.READ_AHEAD)
                    data = bytes(r)
            except Exception:
                data = None
        self.emit("thumb", {"key": key, "data": data})

    @staticmethod
    def _skip_or_seek(s, action):
        """Skip when the app allows it. When it doesn't (e.g. a single YouTube video), Previous restarts
        from the beginning and Next jumps to the end, where YouTube's autoplay moves to the next video."""
        try:
            c = s.get_playback_info().controls
            if (c.is_next_enabled if action == "next" else c.is_previous_enabled) or not c.is_playback_position_enabled:
                return action, None
            t = s.get_timeline_properties()
            end = _td(t.end_time) - _td(t.start_time)
            if action == "prev" or end <= 0:
                return "seek", 0.0
            return "seek", max(0.0, end - 0.7)
        except Exception:
            return action, None

    # ---- commands from the UI ----
    def command(self, action, key=None, seconds=None, **kw):
        s = self.sessions.get(key)
        if not s or not self.loop:
            return
        if action in ("next", "prev"):
            action, seconds = self._skip_or_seek(s, action)
        coro = {
            "play_pause": lambda: s.try_toggle_play_pause_async(),
            "next": lambda: s.try_skip_next_async(),
            "prev": lambda: s.try_skip_previous_async(),
            "seek": lambda: s.try_change_playback_position_async(int(seconds * 10_000_000)),
        }.get(action)
        if coro is None:
            return

        async def go():
            try:
                await coro()
            except Exception:
                log.debug("media command %s failed", action, exc_info=True)

        asyncio.run_coroutine_threadsafe(go(), self.loop)

    def stop(self):
        loop = self.loop
        if not loop:
            return

        def shut():
            self._unsubscribe()
            for rm, tok in self._mgr_tokens:
                try:
                    getattr(self.manager, rm)(tok)
                except Exception:
                    pass
            loop.stop()

        try:
            loop.call_soon_threadsafe(shut)
        except RuntimeError:
            pass
