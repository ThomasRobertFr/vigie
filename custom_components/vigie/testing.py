"""Vigie runtime: manual tests: simulated events and test sounds."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from homeassistant.exceptions import ServiceValidationError

from .util import media_url
from .base import VigieBase
from .core.samples import WITH_PICTURE, notification_sample
from .core.service_options import ROOM_SCENARIOS, SIREN_SCENARIOS

_LOGGER = logging.getLogger(__package__)


class TestingMixin(VigieBase):
    """Manual tests: simulated events and test sounds. Mixed into Vigie (vigie.py)."""

    # ------------------------------------------------------------------ services
    async def simulate(self, scenario: str, room: Optional[str], entity: Optional[str]) -> None:
        """Inject an event into the engine, as if it had really happened. `room`: a siren key for the siren
        scenarios, a camera zone for the camera ones (default: the first of vigie.yaml); unused by the others."""
        e, cfg = self.engine, self.cfg
        if scenario in SIREN_SCENARIOS or scenario in ROOM_SCENARIOS:
            keys, what = (cfg.sirens, "siren key") if scenario in SIREN_SCENARIOS else (cfg.cameras, "camera zone")
            room = room or next(iter(keys), None)
            if room not in keys:
                raise ServiceValidationError(f"{scenario}: room must be a {what} of vigie.yaml "
                                             f"({', '.join(keys) or 'none configured'}), not {room!r}")
        door = entity or next(iter(cfg.main_doors), None)
        if scenario == "contact_open" and not door:
            raise ServiceValidationError("contact_open: give an entity (vigie.yaml has no main door)")
        target = entity or (room if scenario in SIREN_SCENARIOS | ROOM_SCENARIOS else None)
        await self._log(f"🧪 simulation: {scenario}" + (f" ({target})" if target else ""))
        cmds = {
            "garden_person": lambda: e.garden_human(),
            "garden_seen": lambda: e.garden_result(True),
            "garden_empty": lambda: e.garden_result(False),
            "camera_lost": lambda: e.camera_ping(str(room), False),
            "camera_back": lambda: e.camera_ping(str(room), True),
            "siren_lost": lambda: e.siren_link(str(room), False),  # room: the siren's key
            "siren_back": lambda: e.siren_link(str(room), True),
            "internet_lost": lambda: e.internet(False),
            "internet_back": lambda: e.internet(True),
            "light_on": lambda: e.light_switched_on(entity or cfg.entrance_light.light or "light.simulated"),
            "person_detected": lambda: e.person_detected(str(room), "person", cfg.check_mode(str(room)) or "llm"),
            "human_seen": lambda: e.human_seen([str(room)], "simulation"),
            "contact_open": lambda: e.contact_changed(str(door), "off", "on"),
        }[scenario]()
        await self.handle(cmds)

    async def test_message(self, key: str, speaker: str, volume: float) -> None:
        """One of the spoken messages (vigie.yaml `messages:`) on one speaker, at a test volume. Ignores the
        mute and silent alarm, like test_sounds. `night_door` gets the first main door's label."""
        text = self.cfg.message(key, label=next(iter(self.cfg.main_doors.values()), self.cfg.t("journal.door_fallback")))
        await self._log(f"🧪 test message «{key}» on {speaker} at {volume:.0%}: {text}")
        await self._say(speaker, text, volume=volume)

    def _latest_picture(self) -> str:
        """A recent picture for the test notifications: the last summary's, else the newest camera event or
        door event."""
        if self.last_summary and self.last_summary.get("image"):
            return str(self.last_summary["image"])
        best: tuple[float, str] = (0.0, "")
        for entries in [*self.history.values(), *self.door_events.values()]:
            for e in list(entries)[-3:]:
                path = e.get("hd") or (e.get("frames") or [None])[-1]
                if path and float(e.get("t") or 0) > best[0]:
                    best = (float(e.get("t") or 0), str(path))
        return best[1]

    async def test_notification(self, kind: str) -> None:
        """One sample of a phone notification (core.samples): its real wording and options, marked as a test,
        with buttons nothing reacts to."""
        room = next(iter(self.cfg.cameras), None) or next(iter(self.cfg.zones), None)  # as the real ones: a zone key
        label = next(iter(self.cfg.main_doors.values()), self.cfg.t("journal.door_fallback"))
        countdown = self.engine._countdown_notify([label], self.cfg.alarm.entry, night=True)
        n = notification_sample(kind, countdown, room, label, lang=self.cfg.language)
        data = dict(n.data)
        if kind in WITH_PICTURE and (pic := self._latest_picture()):
            data["image"] = media_url(pic)
        await self._log(f"🧪 test notification: {kind}")
        await self._notify(n.title, n.message, data)

    async def test_sounds(self, targets: list[str]) -> None:
        """Play each requested sound once (ignores the mute switch). `chime_<siren key>`, `say_<zone>` (or
        say_garden), `alarm_<zone>`: 10 s of the alarm sound (loud or quiet, as set) on that zone's speaker
        sirens, then stopped, the way an alarm plays and stops it. No target: the entry and night zones'
        chimes and messages ("say_garden", heard outdoors, only when asked for)."""
        if not targets:
            zones = dict.fromkeys((self.cfg.entry.zone, self.cfg.night.zone))  # once each, in that order
            targets = [*(f"chime_{k}" for z in zones if z in self.cfg.zones for k in self.cfg.zones[z].sirens),
                       *(f"say_{z}" for z in zones if self.cfg.speakers_of(z))]
        for target in targets:
            kind, _, key = target.partition("_")
            if kind == "chime" and key in self.cfg.sirens:
                await self._log(f"🧪 test chime {key}")
                async with self._siren_lock:
                    await self._siren_sound(key, "chime")
                await asyncio.sleep(3)
            elif kind == "alarm" and key in self.cfg.zones and self.cfg.zones[key].sound_speakers:
                await self._log(f"🧪 test alarm sound {key}: 10 s of {self.sound_url()}")
                async with self._siren_lock:
                    for ent in self.cfg.zones[key].sound_speakers:  # stopped by their own timers, as the garden escalation's
                        await self._sound_on(ent, 10)
                await asyncio.sleep(12)
            elif kind == "say" and self.cfg.speakers_of(key):
                await self._log(f"🧪 test message {key}")
                await self._say(key, self.cfg.message("garden_warning" if key == "garden" else "test"))
                await asyncio.sleep(4)
            else:  # the schema accepts only service_options.sound_targets
                _LOGGER.warning("vigie: unknown test target %s", target)
