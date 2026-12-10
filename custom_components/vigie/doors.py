"""Vigie runtime: doors and windows on the zone timelines, with a burst of pictures. Mixed into Vigie.

A contact opens or closes (any alarm state) -> an event on its zone's timeline (`door_events`, apart
from the camera events: 30 kitchen-door openings a day stay out of the person checks' history), and,
when the zone has a camera, pictures of it over DOOR_SHOTS slots, DOOR_SPACING s apart. Rules in core/doors.py:
- another contact of the same zone within DOOR_MERGE s joins the event: no new burst;
- the capture takes that camera (always, unless its shutter is closed) or a person check does: its
  images are borrowed (every capture image from 1 s before the event to the burst's last slot, ~9 s
  after); none by the third picture (~4 s): the burst takes its own, through capture.py's `_snap`;
- skipped (privacy, unreachable, backoff, urgent action, HD frame stuck): the event is still recorded.
Pictures it took itself go to Drive only during an incident."""

from __future__ import annotations

import asyncio
import time
from typing import Optional

from homeassistant.util import dt as dt_util

from .base import VigieBase
from .core import (DOOR_SHOTS, PENDING, STATUS_TRACE, TRIGGERED, contact_camera, door_joins, door_mode,
                   door_slot)
from .util import contact_area


class DoorsMixin(VigieBase):
    def _contact_room(self, entity: str) -> Optional[str]:
        """The zone an entity is in (a contact's own, else its HA area's), or None."""
        return contact_camera(entity, self.cfg.contact_rooms, contact_area(self.hass, self.cfg, entity),
                              self.cfg.zones)

    def _door_event(self, entity: str, state: str) -> None:
        """A contact changed to `state` (on: opened, off: closed). Called from the contact listener."""
        room = self._contact_room(entity)
        if room is None:
            return
        now = time.time()
        item = {"t": now, "entity": entity, "label": self.cfg.label(entity), "state": state}
        last = self._door_last.get(room)
        if door_joins(last["t"] if last else None, room in self._door_busy, now):
            assert last is not None
            last["contacts"].append(item)
            self._save()
            self.refresh()
            return
        entry = {"t": now, "kind": "camera", "room": room, "mode": "contact", "why": "contact",
                 "status": STATUS_TRACE, "frames": [], "hd": None, "verdict": None, "first": None,
                 "burglary": False, "alarm": self.engine.state, "contacts": [item]}
        self.door_events[room].append(entry)
        self._door_last[room] = entry
        if room not in self.cfg.cameras:  # a zone without a camera: the event alone
            entry["done"] = now
            self._save()
            self.refresh()
            return
        self._door_busy.add(room)
        self._save()
        self.refresh()
        self._spawn(self._door_burst(room, entry), "door pictures")

    def _capturing(self, room: str) -> bool:
        return self.is_capturing(room) or self.engine.state in (PENDING, TRIGGERED)

    def _snap_skip(self, room: str) -> Optional[str]:
        """Why this camera can't take a picture of its own now (None: go)."""
        if self._private(room):
            return "privacy mode (or its switch doesn't answer)"
        if self.engine.cam_up.get(room) is False:
            return "unreachable"
        kind = "hd" if self.cfg.cameras[room].hd else "direct"
        return "busy" if self._leave_alone(self._cam(room), kind) else None

    async def _door_burst(self, room: str, entry: dict) -> None:
        start, frames = entry["t"], entry["frames"]
        base = f"{self.cfg.storage.root}/{room}_{dt_util.now().strftime('%Y%m%d_%H%M%S')}_door"
        taken: list[str] = []  # by this burst (borrowed ones are already on Drive)
        try:
            for i, kind in enumerate(DOOR_SHOTS):
                await asyncio.sleep(door_slot(start, i, time.time()))
                if kind == "hd" and not self.cfg.cameras[room].hd:
                    kind = "direct"  # a camera without HD frames
                mode = door_mode(self._capturing(room), room in self._person_busy,
                                 self._snap_skip(room), i, bool(frames))
                if mode == "borrow":
                    cap = self._capture
                    if cap is not None and room in cap["rooms"]:  # every capture image since just before the event
                        found = [(path, t) for t, path, _r, _hd in self.capture_paths(start - 1, time.time(), [room])]
                    else:  # a person check's pictures (or the capture is starting): the latest ones
                        found = sorted(self._cam(room).latest.values(), key=lambda x: x[1])
                    for path, t in found:
                        if t >= start - 1 and path not in frames:
                            frames.append(path)
                elif mode == "snap":
                    path = f"{base}_{i + 1}{'_hd' if kind == 'hd' else ''}.jpg"
                    if await self._snap(room, kind, path):
                        frames.append(path)
                        taken.append(path)
                self.refresh()
            entry["done"] = time.time()
            n_hd = sum(p.endswith("_hd.jpg") for p in frames)
            entry["shots"] = f"{len(frames) - n_hd} SD + {n_hd} HD"
            self._evidence(taken, quiet=True)
        finally:
            self._door_busy.discard(room)
            self._save()
            self.refresh()
