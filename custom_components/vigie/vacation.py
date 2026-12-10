"""Presence simulation while away (vigie.yaml `vacation:`, rules in core/vacation.py). Mixed into Vigie.

Each step of each scenario is scheduled at its own moment (core.plan_around: the plan is drawn from the day,
so a restart or the midnight replan schedules the same steps). At its moment a step runs only while the
alarm is in one of `vacation.when`'s states: never during a countdown or an alarm going off (the alarm turns
every light off then), never disarmed. The silent alarm and visitor mode don't stop it: the house looks lived in
whoever is inside. Its light changes carry Vigie's own context, so a light it switched on is never taken
for a human sign (listeners._on_state_changed)."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional

from homeassistant.core import Context, callback
from homeassistant.helpers.event import async_track_point_in_time, async_track_time_change
from homeassistant.helpers.sun import get_astral_event_date
from homeassistant.util import dt as dt_util

from .base import VigieBase
from .const import COMMAND_TIMEOUT
from .core.const import PENDING, TRIGGERED
from .core.vacation import Planned, Step, describe, plan_around

_LOGGER = logging.getLogger(__package__)


class VacationMixin(VigieBase):
    _vacation_handles: dict[str, Callable[[], None]]
    _vacation_ctx: deque

    def _vacation_start(self) -> None:
        """At startup: today's steps still to come, then the plan again every night (a new day's draws)."""
        if not self.cfg.vacation.scenarios:
            return
        self._vacation_plan()

        @callback
        def _midnight(_now: Any) -> None:
            self._vacation_plan()

        self._unsubs.append(async_track_time_change(self.hass, _midnight, hour=0, minute=0, second=30))

    def _vacation_stop(self) -> None:
        for unsub in self._vacation_handles.values():
            unsub()
        self._vacation_handles.clear()

    def _sun(self, event: str, day: date) -> Optional[datetime]:
        return get_astral_event_date(self.hass, event, day)

    def vacation_plan(self) -> list[Planned]:
        return plan_around(self.cfg.vacation, dt_util.now(), self._sun)

    def _vacation_plan(self) -> None:
        """(Re)schedule every step still to come. The same draws every time, so nothing runs twice."""
        self._vacation_stop()
        for p in self.vacation_plan():
            self._vacation_handles[p.key] = async_track_point_in_time(self.hass, self._vacation_cb(p), p.when)

    def _vacation_cb(self, p: Planned) -> Callable[[Any], None]:
        @callback
        def _fire(_now: Any) -> None:
            self._vacation_handles.pop(p.key, None)
            if self.vacation_active():
                self._spawn(self._vacation_step(p.scenario, p.step), f"vacation {p.scenario}")
        return _fire

    def vacation_active(self) -> bool:
        """The steps run now: the alarm is in one of `vacation.when`'s states (the real one, not a rehearsal's)."""
        return self.drill is None and self.engine.state in self.cfg.vacation.when

    def vacation_is_own(self, context: Any) -> bool:
        """A state change made by a step (its context, or one it caused)."""
        ids = set(self._vacation_ctx)
        return bool(context) and (context.id in ids or (context.parent_id or "") in ids)

    @callback
    def vacation_alarm_changed(self, old: Optional[str], new: str) -> None:
        """From the alarm listener: entering a `when` state journals what comes today."""
        when = self.cfg.vacation.when
        if not self.cfg.vacation.scenarios or new not in when or old in when:
            return
        end = dt_util.start_of_local_day() + timedelta(days=1)
        starts: dict[str, datetime] = {}  # scenario -> its next step today
        for p in self.vacation_plan():
            if p.when < end:
                starts.setdefault(p.scenario, p.when)
        names = [f"{dt_util.as_local(t):%H:%M} {name}" for name, t in starts.items()]
        self._spawn(self._log("🏖️ presence simulation on" + (f", today: {', '.join(names)}" if names
                                                               else ": nothing more today"), detail=False),
                    "vacation log")

    async def vacation_run(self, name: str) -> None:
        """vigie.vacation_run: one scenario now, its waits as written, whatever the alarm state (a test)."""
        sc = next((s for s in self.cfg.vacation.scenarios if s.name == name), None)
        if sc is None:
            await self._log(f"🏖️ vacation: no scenario named {name!r}", detail=False)
            return
        if self.engine.state in (PENDING, TRIGGERED):  # its lights would never count, nor be turned off again
            await self._log(f"🏖️ vacation · {name}: test refused, the alarm is {self.engine.state}", detail=False)
            return
        await self._log(f"🏖️ vacation · {name}: run now (test)", detail=False)
        for st in sc.steps:
            if isinstance(st, Step):
                await self._vacation_step(name, st)
            else:
                await asyncio.sleep(st if isinstance(st, int) else (st[0] + st[1]) / 2)

    async def _vacation_step(self, scenario: str, step: Step) -> None:
        ctx = Context()
        self._vacation_ctx.append(ctx.id)
        calls: list[tuple[str, str, dict]] = []
        if step.kind in ("open", "close"):
            calls.append(("cover", f"{step.kind}_cover", {"entity_id": list(step.entities)}))
        else:
            lights = [e for e in step.entities if e.startswith("light.")]
            others = [e for e in step.entities if not e.startswith("light.")]
            if lights:
                data: dict[str, Any] = {"entity_id": lights}
                if step.brightness is not None:
                    data["brightness_pct"] = step.brightness
                calls.append(("light", step.kind, data))
            if others:
                calls.append(("homeassistant", step.kind, {"entity_id": others}))
        error = ""
        for domain, service, data in calls:
            try:
                await asyncio.wait_for(self.hass.services.async_call(domain, service, data, blocking=True, context=ctx),
                                       COMMAND_TIMEOUT)
            except Exception as err:  # noqa: BLE001 - one failed call never stops the scenario
                _LOGGER.warning("vigie: vacation %s: %s.%s failed: %s", scenario, domain, service, err)
                error = f" ⚠️ {domain}.{service} failed: {err or type(err).__name__}"
        await self._log(f"🏖️ vacation · {scenario}: {describe(step)}{error}", detail=False)
