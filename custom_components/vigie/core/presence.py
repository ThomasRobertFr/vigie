"""Who is in the house: the residents (automatic arming) and the visitors' devices (visitor mode).

- `household`: the residents' last known states -> "home" while any of them is home, "not_home" once
  every known one is away, None while none is known. The engine's automatic arming works on that one
  value (core.Engine.person_changed): the first resident back disarms, the last one leaving arms.
- `VisitorWatch`: a visitor's phone on the Wi-Fi turns visitor mode on while the alarm is armed away (or
  vacation); it goes off `off_after` s after the last device left, or at the disarm / night mode, only if the
  Wi-Fi turned it on.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

_UNKNOWN = (None, "", "unknown", "unavailable")


def is_present(state: Optional[str]) -> Optional[bool]:
    """person / device_tracker: "home"; binary_sensor (a ping): "on". None: not known (a glitch)."""
    if state in _UNKNOWN:
        return None
    return state in ("home", "on")


def household(states: dict[str, Optional[str]]) -> Optional[str]:
    """The residents' states (their last known one each) -> "home" / "not_home" / None (none known)."""
    known = [p for p in map(is_present, states.values()) if p is not None]
    if not known:
        return None
    return "home" if any(known) else "not_home"


ON, OFF = "on", "off"


@dataclass
class VisitorWatch:
    """Visitor mode from the visitors' devices. Pure: the HA layer feeds the device states and the mode,
    and runs what `decide` returns (`set_quiet`, then `mode_changed(by_wifi=True, ...)`).

    - A device present while the alarm is armed away or vacation (its exit delay, a countdown too; not night
      mode: a guest staying the night would make a real break-in a visit) and no silent alarm on: a visit,
      ending when they leave and at the latest at its ceiling (the HA layer asks for start + `visitors.max`).
      A timed visit turned on another way (the NFC card, Google, WhatsApp) is taken over the same way.
    - Off only if the Wi-Fi turned it on (`owned`): `off_after` s after the last device left, or once not
      away any more (disarmed: someone who lives here is back; night mode). A visit turned on another way is never ended here.
    - Turned off by someone else while a device is present (the panel, Google « arme », its ceiling reached):
      `blocked`, not turned on again until every device has been gone `off_after` s, or the next disarm / night
      mode.
    - plain silent alarm (the panel) is left alone.
    """

    off_after: float
    present: dict[str, bool] = field(default_factory=dict)
    owned: bool = False
    blocked: bool = False
    gone_since: Optional[float] = None

    @property
    def any_present(self) -> bool:
        return any(self.present.values())

    def update(self, entity: str, state: Optional[str], now: float) -> None:
        """A device's state. Not known (unavailable) counts as gone: the off_after delay covers a glitch."""
        self.present[entity] = bool(is_present(state))
        if self.any_present:
            self.gone_since = None
        elif self.gone_since is None:
            self.gone_since = now

    def due_in(self, now: float) -> Optional[float]:
        """Seconds until `decide` must run again for the off_after delay (None: nothing pending)."""
        if self.any_present or self.gone_since is None or not (self.owned or self.blocked):
            return None
        return max(0.0, self.gone_since + self.off_after - now)

    def decide(self, *, away: bool, silent: bool, visitor: bool, until: Optional[float],
               now: float) -> Optional[str]:
        """ON, OFF or None (nothing to do)."""
        if not away:  # disarmed or night mode
            self.blocked = False  # the next away arming starts afresh
            return OFF if self.owned and visitor else None
        if not self.any_present:
            if self.gone_since is not None and now - self.gone_since >= self.off_after:
                self.blocked = False
                if self.owned and visitor:
                    return OFF
            return None
        if self.blocked:
            return None
        if not silent:
            return ON
        if visitor and until is not None and not self.owned:
            return ON  # a timed visit turned on another way: taken over (it ends when they leave)
        return None

    def mode_changed(self, *, by_wifi: bool, visitor: bool, until: Optional[float]) -> None:
        """Silent alarm / visitor mode changed (after `set_quiet`)."""
        if by_wifi:
            self.owned = visitor
            return
        self.owned = False
        if not visitor and self.any_present:
            self.blocked = True
