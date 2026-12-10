"""The alarm codes (vigie.yaml `alarm.codes`, the values in secrets.yaml) and the wrong-code lockout.

A keypad code works at the panel (the dashboards, the wall iPhone): a resident's disarms, a visitor's (`visitor`)
starts a visit instead (it never disarms). The `google` one only through the Google entity, which never disarms
either (a visit): it is said aloud to a speaker. Its value is Google Assistant's PIN,
changed live from the panel, so it is passed in at each check rather than read from the config.

Every code is compared, in constant time, whatever matches first. After MAX_FAILURES wrong codes in a row,
every code is refused for LOCKOUT s (a right one too). Pure: the HA layer journals and notifies the results.
"""

from __future__ import annotations

import hmac
import time as _time
from dataclasses import dataclass
from typing import Callable, Optional

__all__ = ["CodeCheck", "CodeResult", "MAX_FAILURES", "LOCKOUT"]

MAX_FAILURES = 5
LOCKOUT = 120  # s


@dataclass(frozen=True)
class CodeResult:
    name: Optional[str]  # the code's name when it matched
    reason: str = ""  # "" (matched), "missing", "wrong", "locked"
    locked_until: Optional[float] = None  # set when this check started a lockout, or one is running
    visitor: Optional[int] = None  # a visitor's code: the s its visit lasts at least (0: while there is activity)

    @property
    def ok(self) -> bool:
        return self.name is not None


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


class CodeCheck:
    def __init__(self, codes: tuple = (), clock: Optional[Callable[[], float]] = None):
        self.codes = tuple(codes)  # config.AlarmCode
        self.clock = clock or _time.time
        self.failures = 0
        self.locked_until = 0.0

    def check(self, code: Optional[str], google_pin: str = "", via_google: bool = False) -> CodeResult:
        """The name of the code typed (or said, `via_google`), or why not. A missing code counts as a
        failure only when it isn't the first thing a dashboard sends (no code at all is not a guess)."""
        now = self.clock()
        if now < self.locked_until:
            return CodeResult(None, "locked", self.locked_until)
        code = "" if code is None else str(code).strip()
        if not code:
            return CodeResult(None, "missing")
        found = None
        for c in self.codes:
            value = google_pin if c.google else c.code
            if value and c.google == via_google and _same(code, str(value)) and found is None:
                found = c
        if found is not None:
            self.failures = 0
            return CodeResult(found.name, visitor=found.visitor)
        self.failures += 1
        if self.failures >= MAX_FAILURES:
            self.failures = 0
            self.locked_until = now + LOCKOUT
            return CodeResult(None, "wrong", self.locked_until)
        return CodeResult(None, "wrong")
