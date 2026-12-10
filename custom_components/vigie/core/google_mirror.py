"""What Google is told about the alarm (pure: no Home Assistant).

Google compares the state in HA's reply with the command it just sent. HA answers before anything has
changed, so the mirror entity shows the requested state at once (`override`) and Google's "arm" and
"disarm" don't read as errors.

Google only knows one arm level, `armed_away` (the entity's only arm feature): every armed state shows
as that. HA's reply for a disarmed panel names "the first supported arm level" and fails with
`notSupported` ("ce mode n'est pas disponible") when there is none, so there must be exactly one.
Visitor mode shows as "disarmed": for Google, "disarm" turns it on and "arm" turns it off."""

from __future__ import annotations

import json
import re
from typing import Iterable

from .const import ARMED_STATES, ARMING

GOOGLE_ARMED = "armed_away"


def mirror_state(source: str | None, override: str | None, visitor: bool = False) -> str | None:
    """The state to show, from the alarm's state; `override` is the state a
    command just asked for, until things follow; `visitor`: Vigie's visitor mode is on. None means
    unavailable or unknown."""
    if override:
        return override
    if source in (None, "unknown", "unavailable"):
        return None
    if source == "disarming":
        return "disarmed"
    if source in ARMED_STATES or source == ARMING:  # the exit delay: Google already wants "armed"
        return "disarmed" if visitor else GOOGLE_ARMED
    return source  # disarmed, pending (entry delay), triggered


def pin_matches(code: str | None, pin: str | None) -> bool:
    """The code Google collected against the secret PIN. No PIN configured: nothing matches."""
    import hmac
    if not pin or not code:
        return False
    return hmac.compare_digest(str(code).encode(), str(pin).encode())


PIN_RE = re.compile(r"\d{4,8}")


def check_pin(pin: str, keypad_code: str | Iterable[str] = "") -> str:
    """The new Google PIN, or ValueError: 4 to 8 digits, never a keypad code (alarm.codes)."""
    pin = str(pin).strip()
    if not PIN_RE.fullmatch(pin):
        raise ValueError("the PIN must be 4 to 8 digits")
    codes = [keypad_code] if isinstance(keypad_code, str) else list(keypad_code)
    if any(c and pin == str(c) for c in codes):
        raise ValueError("the PIN must not be the keypad code")
    return pin


def set_secret(text: str, key: str, value: str) -> str:
    """secrets.yaml with `key` set to `value` (always quoted: "0123" must stay a string). Only that line
    changes (an end-of-line comment is kept); the key is appended if missing. ValueError if it's there twice."""
    line_re = re.compile(rf"^{re.escape(key)}:[^\n#]*?(\s+#.*)?$", re.M)
    found = line_re.findall(text)
    if len(found) > 1:
        raise ValueError(f"{key} is in secrets.yaml more than once")
    new = f"{key}: {json.dumps(value)}"
    if found:
        return line_re.sub(lambda m: new + (m.group(1) or ""), text, count=1)
    return text + ("" if not text or text.endswith("\n") else "\n") + new + "\n"
