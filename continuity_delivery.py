"""Bounded, content-free continuity delivery evidence.

A Hub offer is not evidence that a model request included the offered text.
Check the actual outbound system payload, then bind the receipt to the chosen
successful response. Never log text, receipt tokens, chat IDs or API keys.
No change to the wire protocol, prompt, scope or model routing.
"""
from uuid import uuid4

_TRUSTED = {"private", "private_group", "small_group"}
_AI = {"aion", "lucien", "cloudy", "claude", "jasper", "connor"}
_PLATFORMS = {"telegram", "aionshome", "aionshome-group", "mcp", "chatgpt", "claude.ai", "rikkahub"}
_SCOPES = _TRUSTED | {"public_group", "big_group", "group"}
_STATES = {"request", "disabled", "unconfigured", "busy", "timeout",
           "returned", "empty", "no_offer"}
def _known(value, allowed):
    return value if isinstance(value, str) and value in allowed else "unknown"

def _event(value):
    return value if type(value) is int and value > 0 else 0

def source_metadata(receipt, meta, resolved_ai=None):
    if not isinstance(receipt, dict) or not isinstance(meta, dict):
        return receipt
    # Extra fields remain local. hub_ack_continuity sends only its wire fields.
    if "last_id" in receipt and "delivery_token" not in receipt:
        return receipt
    event = _event(meta.get("last_id"))
    if event and "last_id" not in receipt:
        receipt["source_event"] = event
    if _known(meta.get("platform"), _PLATFORMS) != "unknown":
        receipt["source_platform"] = meta["platform"]
    if _known(meta.get("chat_type"), _SCOPES) != "unknown":
        receipt["source_scope"] = meta["chat_type"]
    if _known(resolved_ai, _AI) != "unknown":
        receipt["resolved_ai"] = resolved_ai
    if "block_start" in meta or "block_chars" in meta:
        receipt["block_start"] = meta.get("block_start")
        receipt["block_chars"] = meta.get("block_chars")
    return receipt

def new_trace():
    return uuid4().hex[:12]

def note_read(ai, scope, state, *, text=None, receipt=None, trace="none"):
    if scope not in _TRUSTED:
        return
    receipt = receipt if isinstance(receipt, dict) else {}
    print("[CONTINUITY-READ] "
          f"trace={trace} ai={_known(ai, _AI)} scope={_known(scope, _SCOPES)} "
          f"state={_known(state, _STATES)} chars={len(text) if isinstance(text,str) else 0} "
          f"offer={bool(receipt)} source_event={_event(receipt.get('source_event') or receipt.get('last_id'))} "
          f"resolved_ai={_known(receipt.get('resolved_ai'), _AI)} "
          f"source_platform={_known(receipt.get('source_platform'), _PLATFORMS)} "
          f"source_scope={_known(receipt.get('source_scope'), _SCOPES)}",
          flush=True)

def _normalize(text):
    # Existing sanitizer removes blank lines. Ignore only empty lines and
    # outer whitespace, not dropped words, lines or action artifacts.
    return "\n".join(line for line in str(text or "").splitlines() if line.strip()).strip()

def _system_text(body):
    if not isinstance(body, dict):
        return "", False
    if "system" in body:
        system = body["system"]
        if isinstance(system, str):
            return system, False
        if isinstance(system, list):
            blocks = [b for b in system if isinstance(b, dict) and b.get("type") == "text"
                      and isinstance(b.get("text"), str)]
            return "\n".join(b["text"] for b in blocks), any("cache_control" in b for b in blocks)
        return "", False
    messages = body.get("messages")
    if not isinstance(messages, list):
        return "", False
    return "\n".join(m["content"] for m in messages if isinstance(m,dict)
                     and m.get("role")=="system" and isinstance(m.get("content"),str)), False

class Delivery:
    """One foreground turn; worker attempts never mutate selected-route state."""
    def __init__(self, receipt, text):
        self.trace = receipt.get("local_trace") or new_trace()
        self.event = _event(receipt.get("source_event") or receipt.get("last_id"))
        self.ai = _known(receipt.get("ai_id"), _AI)
        self.scope = _known(receipt.get("chat_type"), _SCOPES)
        self.verified = False
        # New Hub supplies the exact offset/length of the offered block; old
        # Hub requires conservative whole-response verification. Bad span is
        # not treated as an old response.
        has_span = "block_start" in receipt or "block_chars" in receipt
        start, chars = receipt.get("block_start"), receipt.get("block_chars")
        if has_span:
            good = (isinstance(text, str) and type(start) is int and type(chars) is int
                    and start >= 0 and 0 < chars <= 2000 and start + chars <= len(text))
            self.expected = _normalize(text[start:start+chars]) if good else ""
        else:
            self.expected = _normalize(text)
        self.valid = (self.expected.startswith("【刚才在 ") and "\n· " in self.expected)
        self._log("received", "candidate" if self.valid else "unverified_format")

    def _log(self, stage, status, route="none"):
        print("[CONTINUITY-DELIVERY] "
              f"trace={self.trace} ai={self.ai} scope={self.scope} source_event={self.event} "
              f"stage={stage} status={status} route={route}", flush=True)

    def start_model(self):
        self.verified = False

    def payload(self, body, route):
        text, marked = _system_text(body)
        present = bool(self.valid and self.expected in _normalize(text))
        self._log("payload", "present" if present else "missing_or_changed",
                  _known(route, {"openai","anthropic","shared"}) +
                  ("_cache_marked" if marked else "_plain"))
        return present

    def selected(self, reply):
        # Called only by the caller for the chosen, non-late response. The
        # worker's attempt evidence cannot satisfy a different fallback route.
        self.verified = isinstance(reply, dict) and reply.get("_continuity_payload_verified") is True
        self._log("selected_response", "present" if self.verified else "unverified")

    def acknowledge(self, send):
        if not self.verified:
            self._log("ack", "withheld_unverified_payload")
            return False
        accepted = send()
        self._log("ack", "accepted" if accepted else "rejected")
        return accepted
