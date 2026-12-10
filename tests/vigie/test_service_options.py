"""The services' choices come from vigie.yaml, not from any house's keys (core/service_options.py)."""

import yaml

import vigie_core as E
from vigie_core.service_options import describe, options, sound_targets

# Another house: no living or bedroom; a siren zone without a camera (attic), a camera zone whose siren is a
# speaker (yard: the alarm sound), a garden warning on that speaker.
RAW = yaml.safe_load("""
alarm: {codes: [{name: Alice, code: "1234"}]}
language: en
notify:
  targets: [notify.mobile_app_phone]
tts: {entity: tts.x}
entry: {zone: lounge}
zones:
  lounge:
    contacts: [{entity: binary_sensor.front, name: Front door, main: true}]
    sirens: [switch.lounge_siren_alarm]
    speakers: [{entity: media_player.lounge, volume: 0.5}]
    camera: {image: camera.lounge, capture: false}
  attic:
    sirens: [switch.attic_siren_alarm]
    speakers: [{entity: media_player.attic, volume: 0.5}]
    contacts: [{entity: binary_sensor.skylight, name: Skylight}]
  yard:
    sirens: [media_player.yard_cam]
    camera: {image: camera.yard, capture: false}
night: {zone: attic}
garden: {zone: yard}
gemini: {api_key: K, strong: [m]}
""")

SERVICES = yaml.safe_load(open(E.__path__[0] + "/../services.yaml"))


def test_choices_follow_the_house():
    cfg = E.parse_config(RAW)
    assert sound_targets(cfg) == ["chime_lounge", "chime_attic", "say_lounge", "say_attic", "say_garden", "alarm_yard"]
    o = options(cfg)
    assert o["check_cameras"]["rooms"] == o["person_check"]["room"] == ["lounge", "yard"]
    assert o["simulate"]["room"] == ["lounge", "yard", "attic"]  # siren_lost / siren_back take the attic's siren
    assert o["test_message"]["speaker"] == ["lounge", "attic", "garden"]
    assert "welcome" in o["test_message"]["message"] and o["whatsapp_test"]["chat"] == []
    assert o["vacation_run"]["scenario"] == []


def test_services_yaml_names_no_house():
    """Every field whose choices depend on the house is left open in services.yaml: no options, entities or
    example of its own, so no house's zones, speakers or chats are written there."""
    d = describe(SERVICES, E.parse_config(RAW))
    filled = [(s, f) for s, v in d.items() for f, fv in (v.get("fields") or {}).items()
              if fv != SERVICES[s]["fields"][f]]
    assert filled  # describe() did fill some
    for s, f in filled:
        raw = SERVICES[s]["fields"][f]
        sel = next(iter(raw.get("selector", {}).values()), None) or {}
        assert "options" not in sel and "include_entities" not in sel and "example" not in raw, (s, f)


def test_describe_fills_the_selectors():
    cfg = E.parse_config(RAW)
    d = describe(SERVICES, cfg)
    assert d["test_sounds"]["fields"]["targets"]["selector"] == {"select": {"options": sound_targets(cfg), "multiple": True}}
    assert d["person_check"]["fields"]["room"]["selector"]["select"]["options"] == ["lounge", "yard"]
    assert d["person_check"]["fields"]["room"]["example"] == "lounge"
    assert d["privacy"]["fields"]["rooms"]["selector"] == {"text": {}}  # no camera with privacy: free text
    assert d["mark_closed"]["fields"]["entity"]["selector"] == {
        "entity": {"include_entities": ["binary_sensor.front", "binary_sensor.skylight"]}}
    assert d["test_sounds"]["description"] == SERVICES["test_sounds"]["description"]  # kept
    assert "select" not in SERVICES["test_sounds"]["fields"]["targets"]["selector"]  # the yaml itself is untouched
