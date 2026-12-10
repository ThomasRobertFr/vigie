"""When a visit ends (visitor mode: core.Engine's visits; the HA layer keeps the times). Pure.

A visit with an end (`asked`: WhatsApp « visite 2h », the panel's 1 / 2 / 3 h, a visitor code's duration; for
the card, Google and a code without one, its start) ends at the later of `asked` and its last activity (a door,
an indoor person detection) + `visitors.idle`, but never after its ceiling: the later of `asked` and its start
+ `visitors.max`. A visit asked for again while it goes on takes the new end (its ceiling still counts from its
start). The visitors' devices on the Wi-Fi ask for start + `visitors.max`: their visit ends when they leave, at
the latest then. A visit without an end (the panel's plain « on ») has none of these: it ends when turned off.

So a pet sitter's visit ends `idle` after they leave; a long one goes on while someone moves, up to the ceiling;
a duration asked for is guaranteed. A cat taken for a person can't keep the house in a visit beyond the ceiling.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .const import DISARMED, UNKNOWN_STATES

__all__ = ["QUIET_OFF", "QUIET_SILENT", "QUIET_VISIT", "QUIET_MODES", "Quiet", "visit_can_start", "visit_ceiling",
           "visit_end", "visit_start_times"]

QUIET_OFF = "off"
QUIET_SILENT = "silent"  # the silent alarm: it still goes off, but nothing is seen or heard in the house
QUIET_VISIT = "visit"  # a visit: silent too, and nothing sets the alarm off (core.Engine's visitor)
QUIET_MODES = (QUIET_OFF, QUIET_SILENT, QUIET_VISIT)


@dataclass
class Quiet:
    """How the house is kept quiet: off, the silent alarm or a visit, and until when (the HA layer's state,
    in the Store). `asked` and `ceiling` are a visit's (see the module's docstring), None otherwise."""
    mode: str = QUIET_OFF
    until: Optional[float] = None  # epoch s: it ends by itself then; None: no end
    chat: str = ""  # the WhatsApp chat that turned it on (its reminder and end go there)
    asked: Optional[float] = None  # a visit's end asked for; None: none, or no visit
    ceiling: Optional[float] = None  # the latest a visit ends

    @property
    def silent(self) -> bool:
        """Nothing seen or heard in the house: the silent alarm, and a visit."""
        return self.mode != QUIET_OFF

    @property
    def visit(self) -> bool:
        return self.mode == QUIET_VISIT

    def dump(self) -> Optional[dict]:
        if not self.silent:
            return None
        return {"mode": self.mode, "until": self.until, "chat": self.chat, "asked": self.asked, "ceiling": self.ceiling}

    @classmethod
    def load(cls, data: Any) -> "Quiet":
        """From the Store; anything unreadable is off."""
        if not isinstance(data, dict) or data.get("mode") not in (QUIET_SILENT, QUIET_VISIT):
            return cls()
        visit = data["mode"] == QUIET_VISIT
        return cls(mode=data["mode"], until=_num(data.get("until")), chat=str(data.get("chat") or ""),
                   asked=_num(data.get("asked")) if visit else None,
                   ceiling=_num(data.get("ceiling")) if visit else None)


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None



def visit_can_start(state: Optional[str]) -> bool:
    """A visit starts while the alarm is on: arming, armed, and also during the countdown or the alarm (the
    visitor set it off, then typed their code: it stops them). Disarmed or unknown: no (someone who lives here is
    home, nothing to keep quiet)."""
    return state not in (None, DISARMED, *UNKNOWN_STATES)


def visit_ceiling(started: float, asked: float, max_s: float) -> float:
    """The latest a visit can end: its asked end, or its start + visitors.max if later."""
    return max(asked, started + max_s)


def visit_end(asked: float, last: float, idle: float, ceiling: float) -> float:
    """When the visit ends, as known now: the later of its asked end and its last activity + idle, at most its
    ceiling."""
    return min(max(asked, last + idle), ceiling)


def visit_start_times(now: float, asked: Optional[float], started: Optional[float], idle: float,
                      max_s: float) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """(asked, ceiling, planned end) for a visit starting now, or asked for again while going on (`started`: its
    start; the ceiling counts from it). `asked` None: a visit without an end (all three None)."""
    if asked is None:
        return None, None, None
    ceiling = visit_ceiling(started if started is not None else now, asked, max_s)
    return asked, ceiling, visit_end(asked, now, idle, ceiling)
