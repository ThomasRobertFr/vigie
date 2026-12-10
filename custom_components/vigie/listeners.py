"""Vigie runtime: home Assistant events -> engine calls."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from homeassistant.core import Event, EventStateChangedData, callback
from homeassistant.helpers.event import (
    async_call_later,
)

from .base import VigieBase
from .core import ACTION_VISIT_ALARM, PENDING, TRIGGERED

_LOGGER = logging.getLogger(__package__)


class ListenersMixin(VigieBase):
    """Home Assistant events -> engine calls. Mixed into Vigie (vigie.py)."""

    # ------------------------------------------------------------------ events
    @callback
    def _on_contact(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data.get("old_state"), event.data.get("new_state")
        ent = event.data["entity_id"]
        old_s, new_s = old.state if old else None, new.state if new else None
        if old_s == "off" and new_s == "on" and self.sessions.active is not None:
            self.sessions.record_event({
                "kind": "contact",
                "entity": ent,
                "label": self.cfg.label(ent),
                "main": ent in self.cfg.main_doors,
                "bypassed": ent in self.engine.bypassed,
                "alarm": self.engine.state,
            })
            self._save()
            self.refresh()
        bypassed = ent in self.engine.bypassed
        cmds = self.engine.contact_changed(ent, old_s, new_s)
        if bypassed and ent not in self.engine.bypassed:  # closed: watched again (core/engine.py)
            self.hass.async_create_task(self._log(f"🔒 {self.cfg.label(ent)} closed: no longer bypassed", detail=False))
            self._save()
        if cmds:
            self._run(cmds)
        if old_s != new_s:
            self.refresh()  # binary_sensor.vigie_contacts_open
        if old_s in ("on", "off") and new_s in ("on", "off") and old_s != new_s:
            self._door_event(ent, new_s)  # after the engine: a countdown it starts makes the burst borrow

    @callback
    def _on_sun(self, event: Event[EventStateChangedData]) -> None:
        new = event.data.get("new_state")  # also on each elevation update (every few minutes near dusk)
        dark = None if new is None else self.cfg.entrance_light.is_dark(new.state, new.attributes.get("elevation"))
        if dark is not None:
            self.engine.dark = dark

    def _time_cb(self, fn: Callable[[], list]) -> Callable[[Any], None]:
        @callback
        def _at(_now: Any) -> None:
            if self.drill is not None:
                self._drill_abort("scheduled night arming / wake")
            cmds = fn()
            if cmds:
                self._run(cmds)
        return _at

    def _labels(self, sensors: Any) -> dict[str, str]:
        """'Area – friendly name' for sensors not named in vigie.yaml."""
        from homeassistant.helpers import area_registry as ar
        from homeassistant.helpers import entity_registry as er

        out = {}
        ents = er.async_get(self.hass)
        areas = ar.async_get(self.hass)
        for ent in (sensors or {}):
            st = self.hass.states.get(ent)
            name = st.attributes.get("friendly_name", ent) if st else ent
            entry = ents.async_get(ent)
            area = areas.async_get_area(entry.area_id) if entry and entry.area_id else None
            out[ent] = f"{area.name} – {name}" if area else name
        return out

    @callback
    def _on_person(self, event: Event[EventStateChangedData]) -> None:
        """A zone sensor with `check` changed (a camera's own person detection, a motion sensor…)."""
        ent = event.data["entity_id"]
        room = self._person_rooms[ent]
        sensor = self.cfg.check_sensors()[ent]
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if new is None:
            return
        if new.state != "on":
            unsub = self._stuck.pop(ent, None)
            if unsub:
                unsub()
            return
        if old is not None and old.state == "on":
            return
        # Tapo detections often never turn off: reload the camera integration after a while (`stuck_reload`),
        # so the next detection is a new off -> on.
        if sensor.stuck_reload and ent not in self._stuck:
            self._stuck[ent] = async_call_later(self.hass, self.cfg.person_check.stuck_after, self._stuck_cb(ent))
        cmds = self.engine.person_detected(room, sensor.kind, sensor.check, ent)
        if cmds:  # nothing when disarmed: no image, no history entry (by design)
            self._run(cmds)

    def _stuck_cb(self, ent: str) -> Callable[[Any], None]:
        @callback
        def _fired(_now: Any) -> None:
            self._stuck.pop(ent, None)
            st = self.hass.states.get(ent)
            if st is not None and st.state == "on" and self.engine.state in (PENDING, TRIGGERED):
                # A reload is a new login and setup of the camera: never during an alert (the
                # capture runs; a repeated detection is only a sign anyway). Again later.
                self._stuck[ent] = async_call_later(self.hass, self.cfg.person_check.stuck_after, self._stuck_cb(ent))
                return
            if st is not None and st.state == "on":
                self.hass.async_create_task(self.hass.services.async_call(
                    "homeassistant", "reload_config_entry", target={"entity_id": ent}))
        return _fired

    @callback
    def _on_notif_action(self, event: Event) -> None:
        action = str(event.data.get("action", ""))
        if action == ACTION_VISIT_ALARM:  # « Pas prévu → alarme » on a visit's notification
            self._spawn(self.visit_not_expected(), "visit not expected")
            return
        cmds = self.engine.notification_action(action)
        if cmds:
            self._run(cmds)

    @callback
    def _on_garden(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if new is not None and new.state == "on" and (old is None or old.state != "on"):
            self._run(self.engine.garden_human())

    @callback
    def _on_ping(self, event: Event[EventStateChangedData]) -> None:
        new = event.data.get("new_state")
        if new is None or new.state not in ("on", "off"):
            return  # unavailable / unknown: the ping integration itself is in trouble
        room = self._ping_rooms[event.data["entity_id"]]
        cmds = self.engine.camera_ping(room, new.state == "on")
        if cmds:
            self._run(cmds)
        self.refresh()

    @callback
    def _on_siren(self, event: Event[EventStateChangedData]) -> None:
        """A NEO siren's alarm switch changed: only its availability matters (Zigbee2MQTT's). Its on/off state
        is not trusted (a siren that stopped by itself may keep reading "on"); `unknown` says nothing."""
        new = event.data.get("new_state")
        if new is None or new.state == "unknown":
            return
        # an on/off change of an available siren: the engine sees no change (its last state is kept)
        self._run(self.engine.siren_link(self._siren_keys[event.data["entity_id"]], new.state != "unavailable"))
        self.refresh()

    @callback
    def _on_internet(self, event: Event[EventStateChangedData]) -> None:
        new = event.data.get("new_state")
        if new is None or new.state not in ("on", "off"):
            return
        cmds = self.engine.internet(new.state == "on")
        if cmds:
            self._run(cmds)

    @callback
    def _on_automation(self, event: Event) -> None:
        ent = event.data.get("entity_id")
        if ent:
            self._automation_ctx[event.context.id] = ent
            if len(self._automation_ctx) > 200:
                self._automation_ctx.pop(next(iter(self._automation_ctx)))

    @callback
    def _on_state_changed(self, event: Event[EventStateChangedData]) -> None:
        ent = event.data.get("entity_id", "")
        if not ent.startswith("light.") or self.engine.state != TRIGGERED:
            return
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if old is None or new is None or old.state != "off" or new.state != "on":
            return
        ctx = new.context
        if self.vacation_is_own(ctx):
            return  # the presence simulation's own light (a step that ran just before the alarm)
        parent = self._automation_ctx.get(ctx.parent_id or "") or self._automation_ctx.get(ctx.id)
        cmds = self.engine.light_switched_on(ent, parent)
        if cmds:
            self._run(cmds)

    def _timer_cb(self, name: str) -> Callable[[Any], None]:
        @callback
        def _fired(_now: Any) -> None:
            self._timers.pop(name, None)
            self._run(self.engine.timer_fired(name))
        return _fired
