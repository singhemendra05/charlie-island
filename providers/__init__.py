"""Providers feed the island. They all share one small interface so new ones
(for example a voice assistant with listening / thinking / speaking states)
can be added later without touching the window code.

    provider.start(emit)   emit(event: str, data: dict) is thread-safe
    provider.command(action, **kw)
    provider.stop()

A provider that raises is caught by ProviderHost and disabled; it never
crashes the app.
"""
import logging
import traceback

log = logging.getLogger("charlie.providers")


class Provider:
    name = "provider"

    def start(self, emit):
        self.emit = emit

    def command(self, action, **kw):
        pass

    def stop(self):
        pass


class ProviderHost:
    """Starts providers and shields the app from their failures.

    `post` must run a callable on the UI thread (thread-safe); `on_event` is
    called there with (provider_name, event, data).
    """

    def __init__(self, post, on_event):
        self.post = post
        self.on_event = on_event
        self.providers = {}
        self.failed = {}

    def add(self, provider):
        name = provider.name

        def emit(event, data=None):
            self.post(lambda: self._deliver(name, event, data or {}))

        try:
            provider.start(emit)
            self.providers[name] = provider
        except Exception:
            self._fail(name, "start")

    def _deliver(self, name, event, data):
        if name in self.failed:
            return
        try:
            self.on_event(name, event, data)
        except Exception:
            log.error("event %s/%s failed:\n%s", name, event, traceback.format_exc())

    def command(self, name, action, **kw):
        p = self.providers.get(name)
        if not p:
            return None
        try:
            return p.command(action, **kw)
        except Exception:
            log.error("command %s/%s failed:\n%s", name, action, traceback.format_exc())
            return None

    def get(self, name):
        return self.providers.get(name)

    def remove(self, name):
        p = self.providers.pop(name, None)
        if p:
            try:
                p.stop()
            except Exception:
                log.error("stop %s failed:\n%s", name, traceback.format_exc())

    def stop_all(self):
        for name in list(self.providers):
            self.remove(name)

    def _fail(self, name, where):
        self.failed[name] = traceback.format_exc()
        log.error("provider %s failed in %s:\n%s", name, where, self.failed[name])
