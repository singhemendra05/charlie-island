"""Bring the app behind a media session to the front (like tapping the island on a phone).

Called on the UI thread right after the user clicks the pill, so Windows lets us move the focus.
"""
import ctypes
import logging
import os
import subprocess
from ctypes import wintypes

from providers.media import is_app_foreground

log = logging.getLogger("charlie.appwindow")
u32 = ctypes.windll.user32
k32 = ctypes.windll.kernel32
dwm = ctypes.windll.dwmapi

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x80
SW_RESTORE = 9
SW_SHOW = 5
DWMWA_CLOAKED = 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
u32.GetWindowLongW.restype = ctypes.c_long


def _exe_path(pid):
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        return buf.value if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        k32.CloseHandle(h)


def _title(hwnd):
    n = u32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    u32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _cloaked(hwnd):
    v = ctypes.c_int(0)
    dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(v), ctypes.sizeof(v))
    return v.value != 0


def find_windows(aumid):
    """Top-level windows of the session's app, front-most first: [(hwnd, title, visible, exe_path)]."""
    found = []
    own = os.getpid()

    def cb(hwnd, _):
        if u32.GetWindow(hwnd, 4):  # GW_OWNER: skip owned pop-ups
            return True
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == own:
            return True
        path = _exe_path(pid.value)
        if not path or not is_app_foreground(aumid, os.path.basename(path)):
            return True
        title = _title(hwnd)
        if not title or u32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return True
        visible = bool(u32.IsWindowVisible(hwnd)) and not _cloaked(hwnd)
        found.append((hwnd, title, visible, path))
        return True

    u32.EnumWindows(EnumProc(cb), 0)
    return found


def _activate(hwnd):
    if u32.IsIconic(hwnd):
        u32.ShowWindow(hwnd, SW_RESTORE)
    elif not u32.IsWindowVisible(hwnd):
        u32.ShowWindow(hwnd, SW_SHOW)
    if u32.SetForegroundWindow(hwnd):
        return True
    # Fallback: share input state with the current foreground thread for a moment.
    fg = u32.GetForegroundWindow()
    a = u32.GetWindowThreadProcessId(fg, None)
    b = k32.GetCurrentThreadId()
    if a and a != b and u32.AttachThreadInput(b, a, True):
        try:
            u32.BringWindowToTop(hwnd)
            return bool(u32.SetForegroundWindow(hwnd))
        finally:
            u32.AttachThreadInput(b, a, False)
    return False


def open_session_app(aumid, media_title=""):
    """Show the app's window; prefer the one whose title mentions what is playing. Returns True if done."""
    wins = find_windows(aumid)
    shown = [w for w in wins if w[2]]
    pick = None
    t = (media_title or "").strip().lower()[:40]
    if t:
        pick = next((w for w in shown if t in w[1].lower()), None)
    pick = pick or (shown[0] if shown else (wins[0] if wins else None))
    if pick and _activate(pick[0]):
        return True
    # No window (e.g. Spotify closed to the tray, or a Store app): start or wake the app itself.
    try:
        if "!" in (aumid or ""):
            subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + aumid])
            return True
        if pick and pick[3]:
            subprocess.Popen([pick[3]])  # single-instance apps such as Spotify show their window
            return True
    except OSError:
        log.debug("could not start %s", aumid, exc_info=True)
    return False
