"""Doors and windows on the zone timelines (doors.py): the rules, without Home Assistant.

A contact opens or closes -> an event on its zone's timeline (`contact_camera`: the zone it is listed in)
and, when the zone has a camera, a burst of pictures of it: DOOR_SHOTS,
DOOR_SPACING s apart (from the previous one's end when it ran late: one request at a time per camera).
Another contact of the same zone within DOOR_MERGE s of the event's start joins it: no new marker, no
new burst. While the capture runs (pending, triggered) or a person check is taking this camera's pictures,
no new request: the event takes those images instead (`door_mode`)."""

from __future__ import annotations

from typing import Iterable, Mapping, Optional

__all__ = ["DOOR_SHOTS", "DOOR_SPACING", "DOOR_MERGE", "DOOR_BORROW_GRACE", "contact_camera", "door_joins", "door_mode",
           "door_slot"]

DOOR_SHOTS = ("direct", "hd", "direct", "hd", "direct")  # ~9 s: SD at once, HD frames between
DOOR_SPACING = 2.0  # s between two pictures' starts
DOOR_MERGE = 30.0  # s: another contact of the same camera joins the event (its burst covers it)


def contact_camera(entity: str, rooms: Mapping[str, str], area: Optional[str],
                   cameras: Iterable[str]) -> Optional[str]:
    """The zone timeline that shows this contact: its zone's (`rooms`: contact -> zone), else `area` (a zone),
    when it is one of `cameras` (the zones with a timeline: every zone), else None. (Named when the
    timelines were the cameras'.)"""
    cams = set(cameras)
    room = rooms.get(entity) or area
    return room if room in cams else None


def door_joins(last_start: Optional[float], running: bool, now: float, merge: float = DOOR_MERGE) -> bool:
    """A contact event joins the zone's latest door event (instead of a new one with its burst)."""
    return running or (last_start is not None and now - last_start < merge)


DOOR_BORROW_GRACE = 2  # pictures (~4 s): borrowing that long without an image -> the burst takes its own


def door_mode(capturing: bool, person_check: bool, skip: Optional[str], i: int = 0, borrowed: bool = True) -> str:
    """How picture `i` (0-based) of a burst is had: "borrow" (the capture's or the person check's
    images: no new request), "skip" (privacy, unreachable, backoff, urgent action, HD frame stuck: nothing) or "snap".
    `borrowed`: images were borrowed already; if none came by picture DOOR_BORROW_GRACE (a capture
    starting late, a camera it doesn't take), the burst takes its own pictures from then on."""
    if (capturing or person_check) and (borrowed or i < DOOR_BORROW_GRACE):
        return "borrow"
    return "skip" if skip else "snap"


def door_slot(start: float, i: int, now: float, spacing: float = DOOR_SPACING) -> float:
    """Seconds to wait before picture `i` (0-based): its slot `start + i * spacing`, or none if that's past."""
    return max(0.0, start + i * spacing - now)
