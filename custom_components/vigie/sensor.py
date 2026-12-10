"""sensor.vigie_level: the deterrence level (0 quiet, 1 countdown, 2 garden, 3 alarm)."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .util import VigieEntity, iso



async def async_setup_platform(hass: HomeAssistant, config, async_add_entities: AddEntitiesCallback,
                               discovery_info=None) -> None:
    if discovery_info is None or DOMAIN not in hass.data:
        return
    async_add_entities([LevelSensor(hass.data[DOMAIN])])


class LevelSensor(VigieEntity, SensorEntity):
    _attr_unique_id = "vigie_level"
    _attr_icon = "mdi:shield-alert-outline"

    def __init__(self, vigie) -> None:
        super().__init__(vigie)
        self.entity_id = "sensor.vigie_level"
        self._attr_name = vigie.cfg.t("entities.level")

    def _read(self) -> None:
        self._attr_native_value = self._vigie.engine.level()
        snap = self._vigie.engine.snapshot()
        self._attr_extra_state_attributes = {
            "label": self._vigie.cfg.t(f"entities.level_{snap['level']}"),
            "incident": snap["incident"],
            "sirens_on": snap["sirens_on"],
            "sustain_until": iso(snap["sustain_until"]),
            "garden_level": snap["garden"]["level"],
            "cameras_lost": snap["lost"],
            "sirens_lost": snap["sirens_lost"],
            "internet_up": snap["internet_up"],
            "sounds_on": self._vigie.sounds_on,
        }
