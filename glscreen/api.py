"""gllinkd's API, the screen's only source of router data and only way to change anything.

The screen is a paired device of its own ("Router Screen"): its token is in a root-only file,
and it can be revoked from the app like any phone. On the router gllinkd is reached on its
loopback, its certificate pinned; in the lab, over plain HTTP from the VM to the Mac.
"""

import json
import ssl
import threading
import time
import urllib.error
import urllib.request


class ApiError(Exception):
    """A no from gllinkd (its `message` is meant to be shown), or no answer."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class Client:
    def __init__(self, base, token, cert=None, timeout=10):
        self.base = base.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.ctx = None
        if base.startswith("https"):
            # gllinkd's own self-signed certificate, pinned: trusted for this and nothing else.
            self.ctx = ssl.create_default_context(cafile=cert)
            self.ctx.check_hostname = False

    def call(self, method, path, body=None, timeout=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout, context=self.ctx) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            try:
                message = json.loads(e.read()).get("message")
            except Exception:
                message = None
            raise ApiError(message or f"GL-Link said no ({e.code}).", e.code) from None
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            raise ApiError("GL-Link isn't answering.") from e

    def get(self, path):
        return self.call("GET", path)

    def post(self, path, body=None):
        return self.call("POST", path, body if body is not None else {})

    def put(self, path, body):
        return self.call("PUT", path, body)


# What's kept fresh, and how often (seconds) while the screen is on.
SOURCES = {
    "snapshot": ("/v1/snapshot", 5),      # device, system, battery, SIM slots, unread
    "wan": ("/v1/wan", 10),               # uplinks and the SIM choice
    "health": ("/v1/system/health", 30),
    "plans": ("/v1/wan/cellular/settings", 60),
    "sms": ("/v1/sms", 30),
    "settings": ("/v1/system/settings", 60),
}


class Store:
    """The router as last read, refreshed on a thread. `version` changes with every new
    value, so the screen redraws only when something did."""

    def __init__(self, client):
        self.client = client
        self.data = {}
        self.errors = {}
        self.updated = {}
        self.version = 0
        self.last_ok = None
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.paused = False
        threading.Thread(target=self._run, name="store", daemon=True).start()

    def get(self, key, default=None):
        with self.lock:
            return self.data.get(key, default)

    def refresh(self, *keys):
        with self.lock:
            for k in keys or SOURCES:
                self.updated.pop(k, None)
        self.wake.set()

    @property
    def offline(self):
        """No answer for 20 s: say so on screen."""
        return self.last_ok is None or time.monotonic() - self.last_ok > 20

    def _run(self):
        while True:
            if not self.paused:
                now = time.monotonic()
                for key, (path, every) in SOURCES.items():
                    if now - self.updated.get(key, -1e9) < every:
                        continue
                    try:
                        value = self.client.get(path)
                        err = None
                    except ApiError as e:
                        value, err = None, e
                    with self.lock:
                        self.updated[key] = now
                        if err is None:
                            self.last_ok = time.monotonic()
                            if self.data.get(key) != value:
                                self.data[key] = value
                                self.version += 1
                            self.errors.pop(key, None)
                        else:
                            # 503 "collecting": keep what was there, try again soon.
                            self.errors[key] = str(err)
                            if err.status == 503:
                                self.updated[key] = now - every + 3
                            if err.status is None:
                                self.version += 1  # the offline banner may need drawing
            self.wake.wait(1)
            self.wake.clear()
