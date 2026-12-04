"""Read only a bot's own route choice from the authenticated Home bridge."""
import json
import threading
import time
import unicodedata
import home_tools

POLL_SECONDS = 30
TIMEOUT_SECONDS = 2.0
SLOTS = ("primary", "backup")


def valid_model(value):
    return (isinstance(value, str) and 1 <= len(value) <= 200 and value == value.strip()
            and not any(unicodedata.category(c).startswith("C") for c in value))


class HomeModelControl:
    def __init__(self):
        self.lock = threading.Lock()
        self.next_poll = 0.0
        self.selection = ("default", "", -1)

    def _poll(self, available, applied):
        if not home_tools.enabled():
            return None
        base = home_tools._env("AIONSHOME_URL").rstrip("/")
        if not base.startswith("https://"):
            return None
        payload = json.dumps({"inventory": available, "applied_revision": applied},
                             ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": "Bearer " + home_tools._env("AIONSHOME_OUTING_KEY"),
            "CF-Access-Client-Id": home_tools._env("CF_ACCESS_CLIENT_ID"),
            "CF-Access-Client-Secret": home_tools._env("CF_ACCESS_CLIENT_SECRET"),
            "Accept-Encoding": "identity",
        }
        status, raw = home_tools._post(base + "/api/outing/tg-group/model-control",
                                      payload, headers, time.monotonic() + TIMEOUT_SECONDS)
        return json.loads(raw) if status == 200 else None

    @staticmethod
    def _eligible(selection, available):
        slot, model, _ = selection
        return slot == "default" or model in available.get(slot, [])

    def plan(self, defaults):
        # Preserve the legacy default route order and existing fallback logic.
        # Freeze the model lists before a generation starts.
        routes = tuple((base, key, protocol, tuple(models), slot)
                       for base, key, protocol, models, slot in defaults)
        available = {slot: list(dict.fromkeys(m for m in models if valid_model(m)))[:32]
                     for base, key, _, models, slot in routes
                     if base and key and slot in SLOTS and any(valid_model(m) for m in models)
                     and sum(r[-1] == slot for r in routes) == 1}
        if time.monotonic() >= self.next_poll and self.lock.acquire(blocking=False):
            try:
                if time.monotonic() >= self.next_poll:
                    self.next_poll = time.monotonic() + POLL_SECONDS
                    applied = self.selection[2] if self._eligible(self.selection, available) else -1
                    try:
                        data = self._poll(available, applied)
                        if isinstance(data, dict):
                            slot, model, rev = data.get("route"), data.get("model"), data.get("revision")
                            if type(rev) is int and 0 <= rev <= 2**31-1 and (
                                (slot == "default" and model == "") or
                                (slot in SLOTS and valid_model(model))
                            ) and (rev > self.selection[2] or (slot, model, rev) == self.selection):
                                self.selection = (slot, model, rev)
                    except Exception:
                        # Control plane unavailable: last accepted choice stays in this process.
                        # Never print credentials or raw response.
                        pass
            finally:
                self.lock.release()
        slot, model, revision = self.selection
        # A restarted connected bot cannot know whether the owner selected a
        # fixed route before restart. Do not silently restore legacy fallback.
        # Home must be released first; a configured bridge must return a valid
        # revision before the first inference. Unconnected legacy bots retain
        # their old behavior, and a known in-process choice survives outages.
        if revision < 0 and home_tools.enabled():
            return ()
        if slot == "default":
            return routes
        # An explicit choice is a single route; never silently fall back to a
        # different, possibly expensive model. Removed choices fail closed.
        if model not in available.get(slot, []):
            return ()
        return tuple((base, key, protocol, (model,), label)
                     for base, key, protocol, models, label in routes
                     if label == slot and base and key and model in models)


CONTROL = HomeModelControl()
