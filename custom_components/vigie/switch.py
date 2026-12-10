"""Vigie switches.

- switch.vigie_privacy: house privacy, for guests (Vigie's Store). On: every camera goes private at each
  disarm (and now, if disarmed). Off: none does (the private ones open now, if disarmed). Visitor mode
  doesn't touch it.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .util import VigieEntity


async def async_setup_platform(hass: HomeAssistant, config, async_add_entities: AddEntitiesCallback,
                               discovery_info=None) -> None:
    if discovery_info is None or DOMAIN not in hass.data:
        return
    async_add_entities([HousePrivacySwitch(hass.data[DOMAIN])])


class HousePrivacySwitch(VigieEntity, SwitchEntity):
    _attr_unique_id = "vigie_privacy"

    def __init__(self, vigie) -> None:
        super().__init__(vigie)
        self.entity_id = "switch.vigie_privacy"
        self._attr_name = vigie.cfg.t("entities.privacy")
        self._read()

    def _read(self) -> None:
        self._attr_is_on = bool(self._vigie.house_privacy)
        self._attr_icon = "mdi:eye-off" if self._attr_is_on else "mdi:eye"

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._vigie.set_house_privacy(True, "Home Assistant")

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._vigie.set_house_privacy(False, "Home Assistant")
