"""TG chat routing via the existing authenticated home bridge.

Only route slots and model IDs cross the bridge; provider credentials remain
in bot env vars. Original model fallback stays intact in default mode.
"""
from __future__ import annotations

import json
import re
import threading
import time

import home_tools

MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@+\-]{0,159}$")
POLL_SECONDS = 30
TIMEOUT_SECONDS = 2.0


class HomeModelControl:
    def __init__(self):
        self._lock = threading.Lock()
        self._next_poll = 0.0
        self._selection = ("default", "", -1)

    def _poll(self, inventory, applied):
        if not home_tools.enabled():
            return None
        base = home_tools._env("AIONSHOME_URL").rstrip("/")
        if not base.startswith("https://"):
            return None
        payload = json.dumps({"inventory": inventory, "applied_revision": applied}).encode("utf-8")
        headers = {
            "Authorization": "Bearer " + home_tools._env("AIONSHOME_OUTING_KEY"),
            "CF-Access-Client-Id": home_tools._env("CF_ACCESS_CLIENT_ID"),
            "CF-Access-Client-Secret": home_tools._env("CF_ACCESS_CLIENT_SECRET"),
            "Accept-Encoding": "identity",
        }
        status, body = home_tools._post(base + "/api/outing/tg-group/model-control",
                                        payload, headers, time.monotonic() + TIMEOUT_SECONDS)
        if status == 200:
            return json.loads(body)
        return None

    def plan(self, defaults):
        """defaults: (slot, base, secret, protocol, list of model IDs).
        Return immutable per-call routing snapshot, without mutating globals.
        A failed poll keeps last accepted selection in this process.
        """
        routes = tuple((slot, base, key, protocol, tuple(models))
                       for slot, base, key, protocol, models in defaults
                       if base and key and models)
        inventory = {slot: list(models) for slot, _, _, _, models in routes}
        if time.monotonic() >= self._next_poll and self._lock.acquire(blocking=False):
            try:
                if time.monotonic() >= self._next_poll:
                    self._next_poll = time.monotonic() + POLL_SECONDS
                    try:
                        data = self._poll(inventory, self._selection[2])
                        if isinstance(data, dict):
                            slot, model, rev = data.get("route"), data.get("model"), data.get("revision")
                            if type(rev) is int and 0 <= rev <= 2**31-1 and (
                                (slot == "default" and model == "") or
                                (slot in inventory and isinstance(model, str) and MODEL_ID.fullmatch(model))
                            ):
                                self._selection = (slot, model, rev)
                    except Exception:
                        pass  # home unavailable; never log keys or request body
            finally:
                self._lock.release()
        slot, model, _ = self._selection
        if slot == "default":
            return routes
        return tuple((s, base, key, protocol, (model,)) for s, base, key, protocol, _ in routes if s == slot)


CONTROL = HomeModelControl()
