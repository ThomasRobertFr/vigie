"""Area events: the journal's events that happened somewhere, on that zone's timeline.

Every zone has a timeline (its camera's when it has one, a zone-only card's otherwise): a door opening
there is on it (`door_events`), and so is everything below, resolved from the event recorded in the
journal (`SessionManager.record_event`, hook `on_record`):
- tampering: a camera unreachable or back (its zone), cameras unreachable at arming (each one's zone),
  a siren unreachable or back, or unreachable at arming (its zone), a light switched on during the
  alarm (the zone of the light's HA area);
- the garden watch (the garden zone);
- Vigie's own actions with `rooms` (lights, sirens, chimes: `JournalMixin._log(rooms=...)`), but not the cameras'
  privacy moves (`action` "privacy"): low level, they stay in the journal's details.
The events record their zone when they happen (`room`, or `rooms` for several): a later change to
vigie.yaml or to the HA areas doesn't move them.
Not here: camera events (the camera's history), contacts (door_events), and what has no place
(internet, the alarm's state, summaries)."""

from __future__ import annotations

from typing import Any, Iterable

from .sessions import STATUS_TRACE

__all__ = ["AREA_MODE", "area_rooms", "area_entry", "siren_rooms"]

AREA_MODE = "area"  # the timeline entries' `mode` (beside "contact" for doors)
_PRIVACY_MSG = ("🙈 cameras private", "👁️ cameras active")  # privacy logs from before their `action` tag


def _off_timeline(ev: dict) -> bool:
    """A camera going private or active: in the journal only."""
    return ev.get("action") == "privacy" or str(ev.get("msg") or "").startswith(_PRIVACY_MSG)


def area_rooms(ev: dict, zones: Iterable[str]) -> list[str]:
    """The zone timelines this journal event goes on (the zone it recorded: `room` / `rooms`), in order,
    without duplicates (`zones`: every zone's key)."""
    kind, out = ev.get("kind"), []
    if ev.get("room") and kind in ("tamper", "garden"):
        out = [ev["room"]]
    if ev.get("rooms") and kind in ("tamper", "action") and not _off_timeline(ev):
        out = list(ev["rooms"])
    known = set(zones)
    seen: list[str] = []
    for r in out:
        if isinstance(r, str) and r in known and r not in seen:
            seen.append(r)
    return seen


def area_entry(ev: dict, room: str) -> dict:
    """The timeline entry of a journal event on `room`'s timeline: shaped like a door event (a camera
    event without pictures: the panel shows the capture's image at that moment), `area` = its kind."""
    out: dict[str, Any] = {
        "t": ev.get("t"), "kind": "camera", "room": room, "mode": AREA_MODE, "area": ev.get("kind"),
        "status": STATUS_TRACE, "frames": [], "hd": None, "verdict": None, "first": None, "burglary": False,
        "alarm": ev.get("alarm"), "ref": ev.get("id"),
    }
    for k in ("event", "milestone", "level", "entity", "msg", "action", "siren"):
        if ev.get(k) is not None:
            out[k] = ev[k]
    return out


def siren_rooms(cfg: Any, group: str) -> list[str]:
    """The zone timelines whose sirens a full-siren group sounds."""
    neos, speakers = cfg.sirens_for(group)
    return [k for k, z in cfg.zones.items() if set(z.sirens) & set(neos) or set(z.sound_speakers) & set(speakers)]
