"""Who is in the house. Mixed into Vigie.

- **Residents** (`arming.residents`): each one's last known state (a glitch keeps the previous one); the
  engine's automatic arming gets the household's state (core.household): home while any of them is home.
- **Visitors** (`visitors.devices`): their phones on the Wi-Fi (a ping tracker) turn visitor mode on while the
  alarm is armed away or vacation (core.VisitorWatch has the rules); Vigie's Store keeps whether the Wi-Fi turned it on.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable, Optional

from homeassistant.core import Event, EventStateChangedData, callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event

from .base import VigieBase
from .core import AWAY_MODES, DISARMED, OFF, ON, QUIET_OFF, QUIET_VISIT, UNKNOWN_STATES, household, is_present


class HouseholdMixin(VigieBase):
    _resident_states: dict[str, Optional[str]]
    _visitor_timer: Optional[Callable[[], None]]
    _visitor_lock: asyncio.Lock

    def _household_listen(self) -> None:
        """At setup: the residents' and the visitors' devices' states now, then their changes."""
        hass, cfg = self.hass, self.cfg
        self._resident_states = {}
        for ent in cfg.arming.residents:
            st = hass.states.get(ent)
            if st is not None and is_present(st.state) is not None:
                self._resident_states[ent] = st.state
        state = household(self._resident_states)
        if state is not None:
            self.engine.person_state = state
        if cfg.arming.residents:
            self._unsubs.append(async_track_state_change_event(hass, list(cfg.arming.residents), self._on_resident))
        if cfg.visitors.devices:
            now = time.time()
            for ent in cfg.visitors.devices:
                st = hass.states.get(ent)
                self.visitor_watch.update(ent, st.state if st else None, now)
            self._unsubs.append(async_track_state_change_event(hass, list(cfg.visitors.devices), self._on_visitor_device))

    @callback
    def _on_resident(self, event: Event[EventStateChangedData]) -> None:
        new = event.data.get("new_state")
        state = new.state if new is not None else None
        if is_present(state) is None:
            return  # a tracker glitch: keep its last known position
        old_house = household(self._resident_states)
        self._resident_states[event.data["entity_id"]] = state
        house = household(self._resident_states)
        if house == old_house:
            return  # someone else still home, or a move between zones
        if self.drill is not None:
            self._drill_abort(f"residents: {house}")  # a departure must arm the real house
        cmds = self.engine.person_changed(house)
        if cmds:
            self._run(cmds)
        self.refresh()

    @callback
    def _on_visitor_device(self, event: Event[EventStateChangedData]) -> None:
        new = event.data.get("new_state")
        self.visitor_watch.update(event.data["entity_id"], new.state if new is not None else None, time.time())
        self.visitors_sync()

    @callback
    def visitors_sync(self) -> None:
        """Run the visitor rules now (a device or the alarm changed, the off_after delay ran out)."""
        if self.cfg.visitors.devices:
            self._spawn(self._visitors_sync(), "visitor rules")

    def visitors_present(self) -> list[str]:
        w = self.visitor_watch
        return [label for ent, label in self.cfg.visitors.devices.items() if w.present.get(ent)]

    async def _visitors_sync(self) -> None:
        async with self._visitor_lock:  # an arming and a device at once: one decision after the other
            await self._visitors_decide()

    async def _visitors_decide(self) -> None:
        w, now = self.visitor_watch, time.time()
        # the alarm not known yet (startup): nothing decided; a rehearsal's alarm isn't a real one
        if self.drill is None and self.engine.state not in (None, *UNKNOWN_STATES):
            e = self.engine  # away: armed away / vacation, its exit delay, a countdown (arm_mode is kept then)
            away = e.state != DISARMED and e.arm_mode in AWAY_MODES
            act = w.decide(away=away, silent=self.quiet.silent, visitor=self.quiet.visit, until=self.quiet.until, now=now)
            if act is not None:
                names = ", ".join(self.visitors_present())
                if act == OFF:
                    why = (f"none on the Wi-Fi for {round(self.cfg.visitors.off_after / 60)} min" if away
                           else "disarmed" if e.state == DISARMED else "night mode")
                    await self._log(f"📶 visitors' devices: {why}, visitor mode ends",
                        detail=False)
                else:
                    await self._log(f"📶 on the Wi-Fi: {names}", detail=False)
                # A visit while they are here, at most visitors.max from its start (a longer time already asked for
                # is kept): its ceiling ends it even if a device stays (then `blocked` until they leave).
                until = (max((e.visit_started or now) + self.cfg.visitors.max, self.quiet.asked or 0.0)
                         if act == ON else None)
                await self.set_quiet(QUIET_VISIT if act == ON else QUIET_OFF, until, self.quiet.chat if act == ON else "",
                                     source=f"Wi-Fi, {names}", by_wifi=True)
        self._save(1)
        if self._visitor_timer is not None:
            self._visitor_timer()
            self._visitor_timer = None
        due = w.due_in(time.time())
        if due is not None:
            @callback
            def _due(_now: Any) -> None:
                self._visitor_timer = None
                self.visitors_sync()

            self._visitor_timer = async_call_later(self.hass, due + 1, _due)

    def _visitors_mode_changed(self, by_wifi: bool) -> None:
        """From set_quiet, after any change: who turned it on or off (core.VisitorWatch.mode_changed). Changed
        another way: the rules run again (a timed visit while a device is here is taken over at once)."""
        self.visitor_watch.mode_changed(by_wifi=by_wifi, visitor=self.quiet.visit, until=self.quiet.until)
        if not by_wifi:
            self.visitors_sync()

    def household_state(self) -> dict:
        """The panel's header: the residents, the household, the visitors' devices."""
        return {
            "state": household(self._resident_states),
            "residents": [{"entity": e, "state": self._resident_states.get(e)} for e in self.cfg.arming.residents],
            "visitors": [{"entity": e, "label": label, "present": bool(self.visitor_watch.present.get(e))}
                         for e, label in self.cfg.visitors.devices.items()],
            "visitor_wifi": self.visitor_watch.owned,
        }
