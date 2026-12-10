"""The choices Vigie's services offer, from vigie.yaml (no I/O, no Home Assistant).

services.yaml documents the services without any house's keys; at setup the integration fills its selectors
with these lists (`describe`) and validates the calls against the same lists, so the developer tools show
this house's zones, sirens, speakers, messages and chats, and another house needs no edit.
"""

from __future__ import annotations

import copy
from typing import Any

from .config import Config
from .const import GARDEN_SPEAKER
from .samples import KINDS

# Keep in sync with testing.py (what each does). ROOM_SCENARIOS take a camera's zone; SIREN_SCENARIOS a siren key.
SCENARIOS = ["garden_person", "garden_seen", "garden_empty", "camera_lost", "camera_back", "siren_lost", "siren_back",
             "internet_lost", "internet_back", "light_on", "person_detected", "human_seen", "contact_open"]
SIREN_SCENARIOS = {"siren_lost", "siren_back"}
ROOM_SCENARIOS = {"camera_lost", "camera_back", "person_detected", "human_seen"}


def message_speakers(cfg: Config) -> list[str]:
    """test_message's speakers: every zone with speakers, then the garden warning's (heard outdoors)."""
    return [*cfg.speakers, *([GARDEN_SPEAKER] if cfg.garden.speakers else [])]


def sound_targets(cfg: Config) -> list[str]:
    """test_sounds' targets, in vigie.yaml's zone order: a chime per siren, a message per speaker target,
    the alarm sound per zone with speaker sirens."""
    return [*(f"chime_{k}" for k in cfg.sirens),
            *(f"say_{k}" for k in message_speakers(cfg)),
            *(f"alarm_{k}" for k, z in cfg.zones.items() if z.sound_speakers)]


def whatsapp_chats(cfg: Config) -> list[str]:
    """whatsapp_test's chat kinds that are configured, the test chat first: the default must never be an
    alert group (their conversation)."""
    wa = cfg.whatsapp
    return (["test"] if wa.test_chat else []) + (["visitor"] if wa.visitor_chats else []) + (
        ["alert"] if wa.alert_chats else [])


def simulate_rooms(cfg: Config) -> list[str]:
    """simulate's `room`: a camera's zone, or a siren's key (siren_lost / siren_back)."""
    return list(dict.fromkeys([*cfg.cameras, *cfg.sirens]))


def options(cfg: Config) -> dict[str, dict[str, list[str]]]:
    """service -> field -> the values this house offers (selector options, and what the schema accepts)."""
    cams = list(cfg.cameras)
    privacy = [c.key for c in cfg.privacy]
    return {
        "test_sounds": {"targets": sound_targets(cfg)},
        "check_cameras": {"rooms": cams},
        "person_check": {"room": cams},
        "simulate": {"scenario": SCENARIOS, "room": simulate_rooms(cfg)},
        "privacy": {"rooms": privacy},
        "capture_test": {"rooms": cams},
        "test_message": {"message": list(cfg.messages), "speaker": message_speakers(cfg)},
        "test_notification": {"kind": list(KINDS)},
        "whatsapp_test": {"chat": whatsapp_chats(cfg)},
        "vacation_run": {"scenario": [s.name for s in cfg.vacation.scenarios]},
    }


MULTIPLE = {("test_sounds", "targets"), ("check_cameras", "rooms"), ("privacy", "rooms"), ("capture_test", "rooms")}


def describe(yaml_services: dict[str, Any], cfg: Config) -> dict[str, dict[str, Any]]:
    """services.yaml's descriptions with this house's choices: each listed field becomes a dropdown of its
    values (a text field when there are none), with the first one as its example; `mark_closed` offers only
    vigie.yaml's contacts; a service without a name gets its key's ("Test sounds"). Fields not listed are left
    as written."""
    out = copy.deepcopy(yaml_services)
    for service, desc in out.items():  # HA writes an empty name when a description is set without one
        if isinstance(desc, dict):
            desc.setdefault("name", service.replace("_", " ").capitalize())
    for service, fields in options(cfg).items():
        desc = out.get(service)
        if not desc:
            continue
        for name, values in fields.items():
            f = desc.setdefault("fields", {}).setdefault(name, {})
            multiple = (service, name) in MULTIPLE
            if values:
                f["selector"] = {"select": {"options": list(values), **({"multiple": True} if multiple else {})}}
                f["example"] = f'["{values[0]}"]' if multiple else values[0]
            else:
                f["selector"] = {"text": {}}
                f.pop("example", None)
    if desc := out.get("mark_closed"):
        contacts = [*cfg.main_doors, *cfg.other_contacts]
        desc.setdefault("fields", {}).setdefault("entity", {})["selector"] = {
            "entity": {"include_entities": contacts} if contacts else {"domain": "binary_sensor"}}
    return out
