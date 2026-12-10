"""Vigie: an alarm for Home Assistant, with its deterrence layer.

Enabled by a `vigie:` key in configuration.yaml; settings live in
`/config/vigie.yaml`. The logic is in `core/` (pure, unit-tested); the runtime (HA
events -> engine -> commands executed) is `vigie.py` and its mixins. This file only
loads the configuration, creates Vigie and registers the services (`services.py`).
Behaviour: README.md and docs/how-it-works.md; code layout: docs/development.md. Code changes need a restart.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import probatio as vol  # HA's voluptuous (it installs probatio under that name too)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.discovery import async_load_platform
from homeassistant.helpers.typing import ConfigType
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.util.yaml import Secrets, load_yaml

from .const import CONFIG_FILE, DOMAIN
from .core import parse_config
from .core.config import SOUNDS_URL

CARDS_URL = "/vigie_static/cards"
CARDS_FILE = "vigie-cards.js"
from .services import async_register_services
from .vigie import Vigie

_LOGGER = logging.getLogger(__name__)


CONFIG_SCHEMA = vol.Schema({DOMAIN: vol.Any(None, dict)}, extra=vol.ALLOW_EXTRA)

async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    if DOMAIN not in config:
        return True
    path = hass.config.path(CONFIG_FILE)
    try:
        secrets = Secrets(Path(hass.config.config_dir))
        raw = await hass.async_add_executor_job(load_yaml, path, secrets)
        cfg = parse_config(raw)
    except Exception as err:  # noqa: BLE001 - ConfigError, missing file, bad YAML or a bad number
        _LOGGER.error("vigie: invalid %s: %s", CONFIG_FILE, err)
        from homeassistant.components import persistent_notification
        persistent_notification.async_create(
            hass, f"Vigie : {CONFIG_FILE} invalide : {err}", title="Vigie", notification_id="vigie_config")
        return False

    # The alarm sound files the speakers play (sounds.alarm.speaker's defaults): public, as /local/ is.
    await hass.http.async_register_static_paths(
        [StaticPathConfig(SOUNDS_URL, str(Path(__file__).parent / "sounds"), cache_headers=True)])
    # The dashboard cards (cards/vigie-cards.js: custom:vigie-keypad-card, custom:vigie-sensors-card), loaded
    # on every dashboard; the file's hash in the URL, so a changed file is fetched again after the restart.
    cards = Path(__file__).parent / "cards" / CARDS_FILE
    stamp = hashlib.sha1(await hass.async_add_executor_job(cards.read_bytes)).hexdigest()[:10]
    await hass.http.async_register_static_paths([StaticPathConfig(CARDS_URL, str(cards.parent), cache_headers=False)])
    add_extra_js_url(hass, f"{CARDS_URL}/{CARDS_FILE}?v={stamp}")

    vigie = Vigie(hass, cfg)
    hass.data[DOMAIN] = vigie
    await vigie.load_journal()
    await vigie.setup_clients()
    vigie.start()

    from .panel import async_setup_panel
    async_setup_panel(hass)

    hass.async_create_task(async_load_platform(hass, Platform.BINARY_SENSOR, DOMAIN, {}, config))
    hass.async_create_task(async_load_platform(hass, Platform.SENSOR, DOMAIN, {}, config))
    # the alarm (alarm_control_panel.vigie), and with google_assistant: its Google mirror
    hass.async_create_task(async_load_platform(hass, Platform.ALARM_CONTROL_PANEL, DOMAIN, {}, config))
    hass.async_create_task(async_load_platform(hass, Platform.SWITCH, DOMAIN, {}, config))

    await async_register_services(hass, vigie)
    return True

