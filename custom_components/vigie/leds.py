"""Vigie runtime: the cameras' indicator LEDs, lit while the alarm is pending or triggered.

They go on with the capture (a countdown or the alarm) and off when it ends, whatever they were before;
pending then triggered doesn't toggle them. Done in the background, at most twice per camera; the capture
leaves the camera alone meanwhile. Skipped in the silent alarm and visits.
"""

from __future__ import annotations

from .base import VigieBase


class LedsMixin(VigieBase):
    """Camera indicator LEDs. Mixed into Vigie (vigie.py)."""

    def request_leds(self, on: bool) -> None:
        """In the background (a slow camera must not delay the countdown messages); the latest request
        replaces one still running, a repeat of the current one is ignored."""
        task = self._leds_task
        if on == self._leds_want and task is not None and not task.done():
            return
        if task is not None and not task.done():
            task.cancel()
        self._leds_want = on
        self._leds_task = self._spawn(self._leds(on), "camera LEDs")

    async def _leds(self, on: bool) -> None:
        targets = self.cfg.leds_for()
        if not targets:
            return
        word = "on" if on else "off"
        await self._log(f"💡 camera LEDs {word}: {', '.join(room for room, _ in targets)}", detail=False)
        await self._each(f"LED {word}", {room: self._led(room, entity, on) for room, entity in targets})

    async def _led(self, room: str, entity: str, on: bool) -> None:
        async with self._urgent([room]):  # no image request while the camera is being told
            await self.hass.services.async_call("switch", "turn_on" if on else "turn_off",
                                                target={"entity_id": entity}, blocking=True)
