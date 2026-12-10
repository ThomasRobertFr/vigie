"""Vigie runtime: spoken messages.

One engine (`tts.entity`, with `tts.options`), no fallback. A message not said within `tts.timeout`
(10 s) is given up and logged. The fixed messages, and the night message for every contact, are
generated at startup, so they play without internet. Messages run in the background, one at a time per
speaker. While a speaker plays the alarm sound, a message to it is skipped and journalled (sirens.py).
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from typing import Optional

from homeassistant.components.tts import async_get_media_source_audio
from homeassistant.components.tts.media_source import generate_media_source_id

from .base import VigieBase
from .core import ENTRY_WARNING_PREFIX, GARDEN_SPEAKER

_LOGGER = logging.getLogger(__package__)


class TtsMixin(VigieBase):
    """Spoken messages. Mixed into Vigie (vigie.py)."""

    async def _say(self, speaker_key: str, text: str, volume: Optional[float] = None) -> None:
        """On every speaker of `speaker_key` (a zone, or GARDEN_SPEAKER), together.
        `volume`: instead of the speakers' own (the panel's message test plays at 0.2)."""
        await asyncio.gather(*(self._say_one(speaker_key, spk, text, volume)
                               for spk in self.cfg.speakers_of(speaker_key)))

    async def _say_one(self, speaker_key: str, spk, text: str, volume: Optional[float]) -> None:
        if volume is not None:
            spk = dataclasses.replace(spk, volume=volume)
        if spk.entity in self._sounding:  # a camera speaker playing the alarm sound: a message would cut it
            await self._log(f"🔇 not said on {speaker_key} (it plays the alarm sound): \"{text}\"")
            return
        if speaker_key == GARDEN_SPEAKER:  # the garden camera's own speaker: no image request meanwhile
            async with self._urgent([self.cfg.garden.zone]):
                await self._say_on(spk, text)
            return
        await self._say_on(spk, text)

    async def _say_on(self, spk, text: str) -> None:
        try:
            await self.hass.services.async_call("media_player", "volume_set",
                                                {"volume_level": spk.volume},
                                                target={"entity_id": spk.entity}, blocking=True)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("vigie: volume_set on %s failed: %s", spk.entity, err)
        try:  # a slow or unreachable engine gives up rather than hold the speaker's queue
            async with asyncio.timeout(self.cfg.tts.timeout):
                await self.hass.services.async_call(
                    "tts", "speak", {"media_player_entity_id": spk.entity, "message": text, "cache": True,
                                     "options": self.cfg.tts.options},
                    target={"entity_id": self.cfg.tts.entity}, blocking=True)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("vigie: %s failed (%s): \"%s\" not said on %s", self.cfg.tts.entity, err, text, spk.entity)

    async def _precache_tts(self) -> None:
        """Generate the fixed messages once, so they play without internet."""
        keys = ["welcome", "disarmed", "intrusion", "night_intrusion", "lights_off", "garden_night"]
        keys += [k for k in self.cfg.messages if k.startswith(ENTRY_WARNING_PREFIX)]  # entry.warnings
        if self.cfg.garden.speakers:
            keys.append("garden_warning")
        texts = [self.cfg.message(k) for k in keys]
        # "<contact> ouverte, alarme de nuit.": one per contact, so a night opening plays offline too
        texts += sorted({self.cfg.message("night_door", label=label)
                         for label in [*self.cfg.main_doors.values(), *self.cfg.other_contacts.values()]})
        for text in texts:
            try:
                msid = generate_media_source_id(self.hass, text, engine=self.cfg.tts.entity,
                                                options=self.cfg.tts.options, cache=True)
                await async_get_media_source_audio(self.hass, msid)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("vigie: pre-generating « %s » failed: %s", text, err)
        _LOGGER.info("vigie: %d messages pre-generated", len(texts))
