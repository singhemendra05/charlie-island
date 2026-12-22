"""App notifications and incoming calls, read through Windows'
UserNotificationListener (Windows asks for permission the first time).

An app without a Store package gets no live "notification changed" event,
so the list is checked every 2 seconds and compared by id. Nothing is
stored or sent anywhere: the text is shown once in the pill and forgotten.
"""
import asyncio
import logging
import re
import threading
import time

from . import Provider

log = logging.getLogger("charlie.notify")

CALL_RE = re.compile(r"\b(incoming (voice |video )?call|is calling|calling you|voice call|video call|"
                     r"call from|ringing)\b", re.I)
CALL_APPS = {"whatsapp", "teams", "microsoft teams", "phone link", "skype", "zoom", "telegram", "discord",
             "signal", "messenger", "google meet"}


def is_call(app, texts):
    """Calls arrive as ordinary notifications; recognise them by their wording."""
    blob = " ".join(texts)
    if CALL_RE.search(blob):
        return True
    return app.lower() in CALL_APPS and bool(re.search(r"\bcall", blob, re.I)) and not re.search(
        r"missed|ended|declined", blob, re.I)


def is_missed(texts):
    return bool(re.search(r"\bmissed\b", " ".join(texts), re.I))


class NotificationsProvider(Provider):
    """Events: 'alert' {kind:'notify', app, title, body}; 'call' {id, app, caller};
    'call_end' {id}; 'status' {access}."""
    name = "notifications"
    INTERVAL = 2.0

    def __init__(self, ignore=(), calls=True, notifications=True):
        self.ignore = {a.strip().lower() for a in ignore if a.strip()}
        self.calls = calls
        self.notifications = notifications
        self.seen = None
        self.active_calls = {}
        self._stop = threading.Event()

    def start(self, emit):
        self.emit = emit
        threading.Thread(target=self._run, name="notifications", daemon=True).start()

    def command(self, action, **kw):
        if action == "configure":
            self.ignore = {a.strip().lower() for a in kw.get("ignore", ()) if a.strip()}
            self.calls = kw.get("calls", self.calls)
            self.notifications = kw.get("notifications", self.notifications)
            if "interval" in kw:
                self.INTERVAL = float(kw["interval"])

    def _run(self):
        try:
            asyncio.run(self._main())
        except Exception as e:
            log.exception("notification listener stopped")
            self.emit("status", {"access": "error", "error": str(e)})

    async def _main(self):
        from winrt.windows.ui.notifications import KnownNotificationBindings, NotificationKinds
        from winrt.windows.ui.notifications.management import UserNotificationListener
        listener = UserNotificationListener.current
        access = int(await listener.request_access_async())  # 1 = allowed
        self.emit("status", {"access": "allowed" if access == 1 else "denied"})
        if access != 1:
            return
        while not self._stop.is_set():
            try:
                items = list(await listener.get_notifications_async(NotificationKinds.TOAST))
                current = {}
                for n in items:
                    nid = n.id
                    current[nid] = n
                ids = set(current)
                if self.seen is None:
                    self.seen = ids  # do not replay what was already in the Action Center
                else:
                    for nid in ids - self.seen:
                        self._handle(current[nid], KnownNotificationBindings)
                    self.seen = ids
                for cid in list(self.active_calls):
                    if cid not in ids or time.time() - self.active_calls[cid] > 90:
                        del self.active_calls[cid]
                        self.emit("call_end", {"id": cid})
            except Exception:
                log.debug("notification read failed", exc_info=True)
            self._stop.wait(self.INTERVAL)

    def _handle(self, n, bindings):
        try:
            app = n.app_info.display_info.display_name or "App"
        except Exception:
            app = "App"
        if app.lower() in self.ignore:
            return
        texts = []
        try:
            b = n.notification.visual.get_binding(bindings.toast_generic)
            if b:
                texts = [t.text for t in b.get_text_elements() if t.text]
        except Exception:
            pass
        title = texts[0] if texts else app
        body = " ".join(texts[1:]) if len(texts) > 1 else ""
        if self.calls and is_call(app, texts) and not is_missed(texts):
            self.active_calls[n.id] = time.time()
            self.emit("call", {"id": n.id, "app": app, "caller": title if title != app else body or "Unknown caller"})
            return
        if self.notifications:
            self.emit("alert", {"kind": "notify", "app": app, "title": title, "body": body})

    def stop(self):
        self._stop.set()
