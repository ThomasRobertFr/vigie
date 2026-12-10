"""Phone notifications: Vigie marks each one with a level; this turns it into the Companion app's data for
both Android and iOS (each app ignores the other's fields), so a target needs no per-platform setup.

Levels (`data["level"]`, default "info"):
- "alarm": the alarm itself (countdown, person seen, a likely burglary). Android: the alarm stream channel
  (`alarm_stream`: loud, through Do Not Disturb), high priority, delivered at once. iOS: a critical alert
  (rings through silent mode and Focus; the app must be allowed critical alerts) with `notify.critical`,
  else time-sensitive.
- "important": something to look at now (a camera unreachable, the garden watch). High priority / time-sensitive.
- "info": the default. Nothing added.
- "low": a quiet log (the sirens muted). Low priority / passive.

Other fields pass as they are: `tag` (a later one replaces it), `image`, `actions`, `timeout` (Android) and
`url` (where a tap opens; Android's `clickAction` is set from it)."""

from __future__ import annotations

from typing import Any

__all__ = ["NOTIFY_LEVELS", "platform_data"]

NOTIFY_LEVELS = ("alarm", "important", "info", "low")


def platform_data(data: dict[str, Any], critical: bool = False) -> dict[str, Any]:
    """The Companion app's `data` for a notification marked with `level`. `critical`: iOS alarm-level
    notifications are critical alerts (notify.critical)."""
    out = {k: v for k, v in data.items() if k != "level"}
    level = data.get("level", "info")
    if level not in NOTIFY_LEVELS:
        raise ValueError(f"notification level {level!r}")
    if "url" in out:
        out.setdefault("clickAction", out["url"])
    push: dict[str, Any] = {}
    if level == "alarm":
        out.update(priority="high", ttl=0, channel="alarm_stream")
        push = ({"interruption-level": "critical", "sound": {"name": "default", "critical": 1, "volume": 1.0}}
                if critical else {"interruption-level": "time-sensitive"})
    elif level == "important":
        out.update(priority="high", ttl=0)
        push = {"interruption-level": "time-sensitive"}
    elif level == "low":
        out["priority"] = "low"
        push = {"interruption-level": "passive"}
    if push:
        out["push"] = {**(out.get("push") or {}), **push}
    return out
