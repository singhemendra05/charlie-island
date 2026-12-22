"""System status providers: volume and brightness levels, camera and
microphone in use, Wi-Fi and Bluetooth changes, finished downloads, and the
calendar heads-up. Each is a separate provider so one failing never stops
the others."""
import asyncio
import ctypes
import datetime as dt
import logging
import os
import threading
import time
import winreg

from . import Provider

log = logging.getLogger("charlie.system")


# ------------------------------------------------------------ volume + brightness
class LevelsProvider(Provider):
    """Events: 'alert' {kind:'level', what:'volume'|'brightness', value 0..100, muted}."""
    name = "levels"

    def __init__(self):
        self._stop = threading.Event()
        self.last = {}

    def start(self, emit):
        self.emit = emit
        threading.Thread(target=self._volume, name="volume", daemon=True).start()
        threading.Thread(target=self._brightness, name="brightness", daemon=True).start()

    def _report(self, what, value, muted=False):
        key = (round(value), muted)
        if self.last.get(what) == key:
            return
        first = what not in self.last
        self.last[what] = key
        if not first:
            self.emit("alert", {"kind": "level", "what": what, "value": int(round(value)), "muted": muted})

    def _volume(self):
        """Event driven: IAudioEndpointVolume change callbacks (through pycaw)."""
        try:
            import comtypes
            from pycaw.callbacks import AudioEndpointVolumeCallback
            from pycaw.pycaw import AudioUtilities
            comtypes.CoInitialize()
            provider = self

            class CB(AudioEndpointVolumeCallback):
                def on_notify(self, new_volume, new_mute, event_context, channels, channel_volumes):
                    provider._report("volume", new_volume * 100, bool(new_mute))

            dev = AudioUtilities.GetSpeakers()
            ep = dev.EndpointVolume
            self._report("volume", ep.GetMasterVolumeLevelScalar() * 100, bool(ep.GetMute()))
            cb = CB()
            ep.RegisterControlChangeNotify(cb)
            self._stop.wait()
            ep.UnregisterControlChangeNotify(cb)
        except Exception:
            log.info("volume events unavailable", exc_info=True)

    def _brightness(self):
        """Event driven: WMI WmiMonitorBrightnessEvent (laptop screens only)."""
        try:
            import pythoncom
            import win32com.client
            pythoncom.CoInitialize()
            wmi = win32com.client.GetObject("winmgmts:\\\\.\\root\\wmi")
            for b in wmi.InstancesOf("WmiMonitorBrightness"):
                self._report("brightness", int(b.CurrentBrightness))
                break
            watcher = wmi.ExecNotificationQuery("SELECT * FROM WmiMonitorBrightnessEvent")
            while not self._stop.is_set():
                try:
                    ev = watcher.NextEvent(2000)
                    self._report("brightness", int(ev.Brightness))
                except Exception:  # timeout: check the stop flag again
                    pass
        except Exception:
            log.info("brightness events unavailable", exc_info=True)

    def stop(self):
        self._stop.set()


# ------------------------------------------------------------ camera / microphone in use
CAM_MIC_KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"


def _in_use(cap):
    """True when any app is using this capability right now (LastUsedTimeStop == 0)."""
    def walk(path):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
                try:
                    if winreg.QueryValueEx(k, "LastUsedTimeStop")[0] == 0 and \
                            winreg.QueryValueEx(k, "LastUsedTimeStart")[0] > 0:
                        return True
                except FileNotFoundError:
                    pass
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(k, i)
                    except OSError:
                        return False
                    if walk(path + "\\" + sub):
                        return True
                    i += 1
        except OSError:
            return False
    return walk(CAM_MIC_KEY + "\\" + cap)


class PrivacyProvider(Provider):
    """Events: 'privacy' {camera: bool, mic: bool}. Waits on registry change notifications."""
    name = "privacy"

    def __init__(self):
        self._stop = threading.Event()

    def start(self, emit):
        self.emit = emit
        threading.Thread(target=self._loop, name="privacy", daemon=True).start()

    def _loop(self):
        adv = ctypes.windll.advapi32
        k32 = ctypes.windll.kernel32
        last = None
        hkey = ctypes.c_void_p()
        if adv.RegOpenKeyExW(ctypes.c_void_p(0x80000001), CAM_MIC_KEY, 0, 0x20019, ctypes.byref(hkey)) != 0:
            return
        ev = k32.CreateEventW(None, False, False, None)
        try:
            while not self._stop.is_set():
                state = {"camera": _in_use("webcam"), "mic": _in_use("microphone")}
                if state != last:
                    last = state
                    self.emit("privacy", state)
                # REG_NOTIFY_CHANGE_LAST_SET | NAME, whole subtree, async
                adv.RegNotifyChangeKeyValue(hkey, True, 0x5, ev, True)
                k32.WaitForSingleObject(ev, 5000)
        finally:
            adv.RegCloseKey(hkey)
            k32.CloseHandle(ev)

    def stop(self):
        self._stop.set()


# ------------------------------------------------------------ Wi-Fi and Bluetooth
class NetworkProvider(Provider):
    """Events: 'alert' {kind:'net', what:'wifi'|'bluetooth', on: bool, name}."""
    name = "network"

    def __init__(self):
        self.loop = None
        self.wifi = None
        self.bt = {}
        self.bt_ready = False

    def start(self, emit):
        self.emit = emit
        threading.Thread(target=self._run, name="network", daemon=True).start()

    def _run(self):
        self.loop = asyncio.new_event_loop()
        try:
            self.loop.run_until_complete(self._init())
            self.loop.run_forever()
        except Exception:
            log.info("network events unavailable", exc_info=True)

    async def _init(self):
        try:
            from winrt.windows.networking.connectivity import NetworkInformation
            self._net = NetworkInformation
            self.wifi = self._wifi_state()
            self._tok = NetworkInformation.add_network_status_changed(
                lambda *a: self.loop.call_soon_threadsafe(self._check_wifi))
        except Exception:
            log.info("wifi events unavailable", exc_info=True)
        try:
            from winrt.windows.devices.bluetooth import BluetoothConnectionStatus, BluetoothDevice
            from winrt.windows.devices.enumeration import DeviceInformation
            sel = BluetoothDevice.get_device_selector_from_connection_status(BluetoothConnectionStatus.CONNECTED)
            w = DeviceInformation.create_watcher_aqs_filter(sel)
            w.add_added(lambda _w, info: self.loop.call_soon_threadsafe(self._bt_added, info.id, info.name))
            w.add_removed(lambda _w, upd: self.loop.call_soon_threadsafe(self._bt_removed, upd.id))
            w.add_enumeration_completed(lambda *a: self.loop.call_soon_threadsafe(self._bt_done))
            w.start()
            self._watcher = w
        except Exception:
            log.info("bluetooth events unavailable", exc_info=True)

    def _wifi_state(self):
        p = self._net.get_internet_connection_profile()
        if p is None:
            return (False, "")
        name = ""
        try:
            if p.is_wlan_connection_profile:
                name = p.wlan_connection_profile_details.get_connected_ssid() or ""
            else:
                name = p.profile_name or ""
        except Exception:
            pass
        return (True, name)

    def _check_wifi(self):
        try:
            st = self._wifi_state()
        except Exception:
            return
        if st != self.wifi:
            old, self.wifi = self.wifi, st
            if old is not None and (st[0] != old[0] or (st[0] and st[1] != old[1])):
                self.emit("alert", {"kind": "net", "what": "wifi", "on": st[0], "name": st[1] or old[1]})

    def _bt_added(self, did, name):
        self.bt[did] = name
        if self.bt_ready:
            self.emit("alert", {"kind": "net", "what": "bluetooth", "on": True, "name": name})

    def _bt_removed(self, did):
        name = self.bt.pop(did, None)
        if name and self.bt_ready:
            self.emit("alert", {"kind": "net", "what": "bluetooth", "on": False, "name": name})

    def _bt_done(self):
        self.bt_ready = True

    def stop(self):
        try:
            self._watcher.stop()
        except Exception:
            pass
        if self.loop:
            self.loop.call_soon_threadsafe(self.loop.stop)


# ------------------------------------------------------------ downloads
PARTIAL = (".crdownload", ".part", ".tmp", ".download", ".partial", ".opdownload")


def downloads_dir():
    """The user's real Downloads folder (FOLDERID_Downloads), even if it was moved."""
    try:
        import uuid
        guid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID("374DE290-123F-4565-9164-39C4925E467B").bytes_le)
        buf = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(buf)) == 0:
            path = buf.value
            ctypes.windll.ole32.CoTaskMemFree(buf)
            if path and os.path.isdir(path):
                return path
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), "Downloads")


class DownloadsProvider(Provider):
    """Events: 'alert' {kind:'download', name, size, path}. Waits on folder change notifications."""
    name = "downloads"

    def __init__(self, folder=None):
        self.folder = folder or downloads_dir()
        self._stop = threading.Event()

    def start(self, emit):
        self.emit = emit
        threading.Thread(target=self._loop, name="downloads", daemon=True).start()

    def _listing(self):
        out = {}
        try:
            for e in os.scandir(self.folder):
                if e.is_file() and not e.name.lower().endswith(PARTIAL) and not e.name.startswith("~$"):
                    out[e.name] = e.stat().st_size
        except OSError:
            pass
        return out

    def _loop(self):
        k32 = ctypes.windll.kernel32
        k32.FindFirstChangeNotificationW.restype = ctypes.c_void_p
        h = k32.FindFirstChangeNotificationW(self.folder, False, 0x1 | 0x8)  # file name | size
        if not h or h == ctypes.c_void_p(-1).value:
            return
        known = self._listing()
        try:
            while not self._stop.is_set():
                r = k32.WaitForSingleObject(ctypes.c_void_p(h), 2000)
                if r != 0:
                    continue
                time.sleep(0.8)  # let the browser finish its rename
                now = self._listing()
                for name in now.keys() - known.keys():
                    if now[name] > 0:
                        self.emit("alert", {"kind": "download", "name": name, "size": now[name],
                                            "path": os.path.join(self.folder, name)})
                known = now
                k32.FindNextChangeNotification(ctypes.c_void_p(h))
        finally:
            k32.FindCloseChangeNotification(ctypes.c_void_p(h))

    def stop(self):
        self._stop.set()


# ------------------------------------------------------------ calendar heads-up
def parse_ics(text, now=None):
    """Very small iCalendar reader: single (non-repeating) timed events -> [(start datetime local, title)]."""
    events, cur = [], None
    lines = text.replace("\r\n ", "").replace("\n ", "").splitlines()
    for ln in lines:
        if ln == "BEGIN:VEVENT":
            cur = {}
        elif ln == "END:VEVENT" and cur is not None:
            if "start" in cur and "RRULE" not in cur:
                events.append((cur["start"], cur.get("title", "Event")))
            cur = None
        elif cur is not None and ":" in ln:
            key, val = ln.split(":", 1)
            name = key.split(";")[0]
            if name == "SUMMARY":
                cur["title"] = val.replace("\\,", ",").replace("\\;", ";")
            elif name == "RRULE":
                cur["RRULE"] = True
            elif name == "DTSTART" and "VALUE=DATE" not in key and "T" in val:
                try:
                    if val.endswith("Z"):
                        t = dt.datetime.strptime(val, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
                        cur["start"] = t.astimezone().replace(tzinfo=None)
                    else:  # floating or TZID time: treated as local time
                        cur["start"] = dt.datetime.strptime(val[:15], "%Y%m%dT%H%M%S")
                except ValueError:
                    pass
    return events


class CalendarProvider(Provider):
    """Events: 'alert' {kind:'meeting', title, start, minutes}.

    Sources: Outlook (only if it is already running; it is never started) and an
    optional iCalendar (.ics) link. Checked every 5 minutes; alerts 5 minutes before.
    """
    name = "calendar"
    LEAD = 5

    def __init__(self, ics_url=""):
        self.ics_url = ics_url.strip()
        self.events = []
        self.fired = set()
        self._stop = threading.Event()

    def start(self, emit):
        self.emit = emit
        threading.Thread(target=self._loop, name="calendar", daemon=True).start()

    def _outlook(self):
        out = []
        try:
            import pythoncom
            import win32com.client
            pythoncom.CoInitialize()
            app = win32com.client.GetActiveObject("Outlook.Application")  # never launches Outlook
            items = app.GetNamespace("MAPI").GetDefaultFolder(9).Items
            items.IncludeRecurrences = True
            items.Sort("[Start]")
            now = dt.datetime.now()
            end = now + dt.timedelta(hours=12)
            f = "[Start] >= '{}' AND [Start] <= '{}'".format(now.strftime("%m/%d/%Y %H:%M"), end.strftime("%m/%d/%Y %H:%M"))
            for it in items.Restrict(f):
                if getattr(it, "AllDayEvent", False):
                    continue
                s = it.Start
                out.append((dt.datetime(s.year, s.month, s.day, s.hour, s.minute), it.Subject or "Meeting"))
        except Exception:
            pass
        return out

    def _ics(self):
        if not self.ics_url:
            return []
        try:
            import urllib.request
            req = urllib.request.Request(self.ics_url, headers={"User-Agent": "CharlieIsland/1.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                return parse_ics(r.read(2_000_000).decode("utf-8", "replace"))
        except Exception:
            log.info("calendar link could not be read", exc_info=True)
            return []

    def _loop(self):
        last_fetch = 0
        while not self._stop.is_set():
            if time.time() - last_fetch > 300:
                self.events = self._outlook() + self._ics()
                last_fetch = time.time()
            now = dt.datetime.now()
            soon = None
            for start, title in self.events:
                lead = (start - now).total_seconds() / 60
                key = (start, title)
                if 0 <= lead <= self.LEAD and key not in self.fired:
                    self.fired.add(key)
                    self.emit("alert", {"kind": "meeting", "title": title, "start": start.strftime("%H:%M"),
                                        "minutes": max(0, int(round(lead)))})
                elif lead > self.LEAD:
                    soon = lead if soon is None else min(soon, lead)
            wait = 30 if soon is None else max(5, min(30, (soon - self.LEAD) * 60))
            self._stop.wait(wait)

    def command(self, action, **kw):
        if action == "configure":
            self.ics_url = kw.get("ics", "").strip()

    def stop(self):
        self._stop.set()
