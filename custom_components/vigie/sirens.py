"""Vigie runtime: the zones' sirens, by kind: Zigbee2MQTT ones (NEO), HA's siren domain, and speakers playing
the alarm sound (the cameras'). How each kind makes the alarm and the chime: `sounds` in vigie.yaml.

HA siren-domain sirens (`siren.*`): `siren.turn_on` with the sound's data (tone, volume_level, duration),
`siren.turn_off`. Their liveness is their availability in HA, like the NEOs'.

Zigbee sirens (made for the NEO NAS-AB02B2) are driven only through their HA entities (number duration,
select melody / volume, switch alarm). HA skips a service call to an unavailable entity without a word: a
siren HA has unavailable is journalled as not sounded. Their liveness (tampering) is that availability:
`listeners._on_siren`, `engine.siren_link`. The order matters: the duration first, alone (in one message
with melody and volume, the NAS-AB02B2 applies those and drops the duration), ~0.5 s later the melody and
volume, ~0.5 s later the alarm switch on. Never the switch first, so a chime can't play with the previous
(loud) settings. The duration is always set on the device, so a siren stops by itself if HA disappears.
The alarm switch's on/off state is not trusted (a siren that stopped by itself can read "on" for hours).

Each target (siren, speaker) runs on its own with a 15 s cap: one failing never stops the others. One lock
serialises sirens on, off, the chime, the garden's alarm sound and its timed stop, so a quick disarm can't
be overtaken by a pending "on".

Cameras' built-in sirens are not used (a Tapo plays its manual alarm only ~1-2 s per trigger, whatever its
siren duration: tapo_control issues #850, #920). Instead each camera's speaker plays an alarm
sound file (`sounds.alarm.speaker`, loud or quiet as chosen on the panel: `camera_loud`, in Vigie's
Store), 5 min long, played again at each siren refresh and stopped at "off". tapo_control streams it with
HA's ffmpeg into the camera's talk session (PCMA 8 kHz, after 1 s of silence); `media_stop` ends it at
once, and the sound ends with HA too. Playing audio doesn't slow the camera's image requests, so it
doesn't mark the camera `urgent`.

`_sounding`: speaker -> the token of the alarm sound it plays now. Only these are stopped at "off"; a
spoken message to one of them is skipped (`tts.py`) rather than cut it; the garden escalation's timer
stops its own sound only (same token); a speaker that falls idle while it should sound (the Tapo app's
two-way audio, a dropped session) plays again (`_on_speaker`, at most every SOUND_RETRY s).
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable, Optional

from homeassistant.core import Event, EventStateChangedData, callback
from homeassistant.helpers.event import async_call_later

from .base import VigieBase

_LOGGER = logging.getLogger(__package__)

SOUND_RETRY = 10  # s: a speaker that stopped by itself plays again at most this often


class SirensMixin(VigieBase):
    """NEO sirens (their Zigbee2MQTT entities) and the camera speakers' alarm sound. Mixed into Vigie (vigie.py)."""

    async def _siren_set(self, key: str, what: str, value: Any) -> None:
        """One setting of a NEO (duration, melody, volume, alarm) through its HA entity. HA skips it silently
        when it has the entity unavailable: journalled for "alarm" (once per command)."""
        siren = self.cfg.sirens[key]
        ent, domain, service, data = {
            "duration": (siren.duration, "number", "set_value", {"value": value}),
            "melody": (siren.melody, "select", "select_option", {"option": str(value)}),
            "volume": (siren.volume, "select", "select_option", {"option": str(value)}),
            "alarm": (siren.entity, "switch", "turn_on" if value else "turn_off", {}),
        }[what]
        st = self.hass.states.get(ent)
        if what == "alarm" and (st is None or st.state == "unavailable"):  # once per command
            await self._log(f"⚠️ siren {key}: {ent} unavailable in HA, not {'sounded' if value else 'stopped'}",
                            rooms=[siren.zone])
        await self.hass.services.async_call(domain, service, data, target={"entity_id": ent}, blocking=True)

    async def _siren_sound(self, key: str, purpose: str) -> None:
        """One siren makes a sound of `sounds` ("alarm", "chime"), its kind's way; nothing if its kind has none."""
        siren = self.cfg.sirens[key]
        sound = getattr(getattr(self.cfg.sounds, purpose), siren.kind)
        if sound is None:
            return
        if siren.kind == "siren":
            await self.hass.services.async_call("siren", "turn_on", dict(sound), target={"entity_id": siren.entity},
                                                blocking=True)
            return
        await self._zigbee_on(key, **sound)

    async def _siren_stop(self, key: str) -> None:
        if self.cfg.sirens[key].kind == "siren":
            await self.hass.services.async_call("siren", "turn_off", target={"entity_id": self.cfg.sirens[key].entity},
                                                blocking=True)
            return
        await self._siren_set(key, "alarm", False)

    async def _zigbee_on(self, key: str, melody: int, volume: str, duration: int) -> None:
        # Settings first, then the alarm: never "alarm on" with the previous (possibly loud)
        # settings. The duration goes alone: sent with melody and volume in one message, the
        # NAS-AB02B2 applies those two and drops it, keeping its old duration.
        await self._siren_set(key, "duration", duration)
        await asyncio.sleep(0.5)
        await self._siren_set(key, "melody", melody)
        await self._siren_set(key, "volume", volume)
        await asyncio.sleep(0.5)
        await self._siren_set(key, "alarm", True)

    async def _each(self, what: str, jobs: dict[str, Any]) -> None:
        """Run independent targets together; one failing (or hanging past 15 s) never stops the others."""
        async def one(coro: Any) -> None:
            async with asyncio.timeout(15):
                await coro

        names = list(jobs)
        results = await asyncio.gather(*(one(jobs[n]) for n in names), return_exceptions=True)
        for name, res in zip(names, results):
            if isinstance(res, BaseException):
                _LOGGER.error("vigie: %s %s failed: %r", what, name, res)
                await self._log(f"⚠️ {what} {name} failed: {type(res).__name__} {res}".strip())

    # ------------------------------------------------------------------ on / off (under _siren_lock)
    async def _sirens_on(self, group: str) -> None:
        cfg = self.cfg
        neos, speakers = cfg.sirens_for(group)
        jobs: dict[str, Any] = {k: self._siren_sound(k, "alarm") for k in neos}
        for ent in speakers:
            jobs[ent] = self._sound_on(ent)
        await self._each("siren on", jobs)

    async def _sirens_off(self) -> None:
        jobs: dict[str, Any] = {k: self._siren_stop(k) for k in self.cfg.sirens}
        for ent in list(self._sounding):
            jobs[ent] = self._sound_off(ent)
        await self._each("siren off", jobs)

    async def _garden_siren(self, seconds: int) -> None:
        """The alarm sound on the garden zone's speaker sirens, for `seconds`."""
        zone = self.cfg.zones.get(self.cfg.garden.zone)
        for ent in (zone.sound_speakers if zone else ()):
            await self._sound_on(ent, seconds)

    # ------------------------------------------------------------------ one speaker
    def sound_url(self) -> str:
        return (self.cfg.sounds.alarm.speaker or {})["loud" if self.camera_loud else "quiet"]

    async def _sound_on(self, entity: str, seconds: Optional[float] = None) -> None:
        """The alarm sound on this speaker, from the start of the file: until `_sound_off`, or for
        `seconds` once it plays (the garden escalation, a test). Replaces what it played: opening the
        camera's talk session takes ~3 s, plus its 1 s of silence (a refresh leaves a ~4 s gap)."""
        token = object()
        self._sounding[entity] = token
        self._cancel_sound_timer(entity)
        await self._play_sound(entity)
        if seconds and self._sounding.get(entity) is token:  # counted from when it plays, not from the request
            self._sound_timers[entity] = async_call_later(self.hass, seconds, self._sound_timer_cb(entity, token))

    async def _play_sound(self, entity: str) -> None:
        self._sound_played[entity] = time.monotonic()
        try:  # the speaker's volume follows the player's: someone may have lowered it (the panel, a test)
            await self.hass.services.async_call("media_player", "volume_set", {"volume_level": 1.0},
                                                target={"entity_id": entity}, blocking=True)
        except Exception as err:  # noqa: BLE001 - never blocks the sound itself
            _LOGGER.warning("vigie: volume_set on %s failed: %s", entity, err)
        await self.hass.services.async_call(
            "media_player", "play_media", {"media_content_id": self.sound_url(), "media_content_type": "music"},
            target={"entity_id": entity}, blocking=True)

    async def _sound_off(self, entity: str) -> None:
        self._sounding.pop(entity, None)  # first: the watchdog leaves this stop alone
        self._cancel_sound_timer(entity)
        await self.hass.services.async_call("media_player", "media_stop", target={"entity_id": entity},
                                            blocking=True)

    def _cancel_sound_timer(self, entity: str) -> None:
        unsub = self._sound_timers.pop(entity, None)
        if unsub:
            unsub()

    def _sound_timer_cb(self, entity: str, token: object) -> Callable[[Any], None]:
        @callback
        def fire(_now: Any) -> None:
            self._sound_timers.pop(entity, None)
            self._spawn(self._sound_timeout(entity, token), "alarm sound end")
        return fire

    async def _sound_timeout(self, entity: str, token: object) -> None:
        async with self._siren_lock:
            if self._sounding.get(entity) is token:  # else the full alarm took the speaker over: it goes on
                await self._sound_off(entity)

    # ------------------------------------------------------------------ watchdog
    @callback
    def _on_speaker(self, event: Event[EventStateChangedData]) -> None:
        """A speaker that should play the alarm sound fell idle (the Tapo app's two-way audio, a dropped
        session): it plays again, at most every SOUND_RETRY s."""
        entity = event.data["entity_id"]
        new, old = event.data.get("new_state"), event.data.get("old_state")
        if (entity not in self._sounding or new is None or new.state == "playing"
                or old is None or old.state != "playing"):
            return
        if time.monotonic() - self._sound_played.get(entity, 0) < SOUND_RETRY:
            return
        self._spawn(self._sound_again(entity, self._sounding[entity]), "alarm sound again")

    async def _sound_again(self, entity: str, token: object) -> None:
        async with self._siren_lock:
            if self._sounding.get(entity) is not token:
                return
            await self._log(f"🔁 alarm sound stopped by itself on {entity}: played again",
                            rooms=[k for k, z in self.cfg.zones.items() if entity in z.sound_speakers])
            await self._play_sound(entity)
