"""The settings the Vigie tools panel edits: validation, the YAML rewrite (comments kept), the live merge."""

import copy

import pytest
import yaml

from test_engine import RAW
import vigie_core as E  # noqa: E402 - loaded by conftest.py

TEXT = """# header
cameras:
  doorbell:
    summary: false   # nor in the summaries

triggered:
  siren: {melody: 11, volume: high, duration: 300}   
  sustain: 300               # away: sirens go on
  strong_sustain: 600        # 10 min after a strong sign
  check_every: 30            # Gemini check of every camera

# Summaries
summary:
  first_after: 30
  every: 120
traces:
  every: 600
"""


def test_set_values_keeps_comments_and_other_keys():
    out = E.set_yaml_values(TEXT, {"triggered.sustain": 240, "summary.every": 90, "traces.every": 0})
    assert "  sustain: 240               # away: sirens go on" in out
    assert "  strong_sustain: 600        # 10 min after a strong sign" in out  # not `sustain` by substring
    assert "  every: 90\n" in out and "traces:\n  every: 0" in out
    assert "    summary: false   # nor in the summaries" in out  # the camera's `summary:` is not the section
    assert out.count("\n") == TEXT.count("\n")
    assert yaml.safe_load(out)["triggered"]["siren"] == {"melody": 11, "volume": "high", "duration": 300}


def test_set_values_longer_value_keeps_a_space_before_the_comment():
    out = E.set_yaml_values(TEXT, {"triggered.check_every": 1200})
    assert "  check_every: 1200          # Gemini check of every camera" in out


def test_set_values_adds_a_missing_key_or_section():
    out = E.set_yaml_values(TEXT, {"summary.max_images": 8})
    assert yaml.safe_load(out)["summary"] == {"max_images": 8, "first_after": 30, "every": 120}
    out = E.set_yaml_values(TEXT, {"capture.every": 5, "person_check.confirm_threshold": 0.65})
    assert yaml.safe_load(out)["capture"] == {"every": 5}
    assert yaml.safe_load(out)["person_check"] == {"confirm_threshold": 0.65}
    assert out.startswith(TEXT.rstrip("\n") + "\n\ncapture:")


HOUSE = """alarm:
  entry: 120
  codes: [{name: Alex, code: "1234"}]
notify:
  targets: [notify.mobile_app_phone]
tts:
  entity: tts.test
entry:
  zone: living
night:
  zone: living
arming:
  residents: [person.alex]
garden:
  zone: garden
zones:
  living:
    camera: {image: camera.living}
    sensors: [{entity: binary_sensor.living_person, kind: person, check: true}]
    contacts: [{entity: binary_sensor.front_door, name: Front door, main: true}]
    speakers: [media_player.living]
  garden:
    camera: {image: camera.garden}
gemini:
  api_key: x
  fast: [m1]
  strong: [m2]
person_check:
  confirm_threshold: 0.5   # a comment
"""


def test_settings_with_another_yaml_name_round_trip():
    text = HOUSE
    out = E.set_yaml_values(text, E.check_settings({"person_check.confirm_threshold": 0.65,
                                                    "person_check.escalate_threshold": 0.25,
                                                    "alarm.entry": 90}))
    cfg = E.parse_config(yaml.safe_load(out))
    values = E.settings_values(cfg)
    assert (cfg.person_check.confirm, cfg.person_check.escalate, cfg.alarm.entry) == (0.65, 0.25, 90)
    assert values["person_check.confirm_threshold"] == 0.65 and values["alarm.entry"] == 90
    assert "confirm:" not in out  # the YAML key, not the field's name
    assert "  confirm_threshold: 0.65  # a comment" in out


def test_available_settings_follow_the_features():
    raw = yaml.safe_load(HOUSE)
    ids = {s.id for s in E.available(E.parse_config(raw))}
    assert "alarm.entry" in ids and "person_check.lock" in ids and "garden.alarm_after" in ids
    assert not any(i.startswith("whatsapp.") for i in ids)  # no WhatsApp here
    raw.pop("garden")
    raw.pop("gemini")
    raw["zones"]["living"]["sensors"][0]["check"] = "trust"
    ids = {s.id for s in E.available(E.parse_config(raw))}
    assert not any(i.startswith(("garden.", "person_check.")) for i in ids)


def test_a_section_on_one_line_is_refused_plainly():
    text = HOUSE.replace("arming:\n  residents: [person.alex]", "arming: {residents: [person.alex]}   # one line")
    with pytest.raises(ValueError, match="written on one line"):
        E.set_yaml_values(text, {"arming.leave_after": 90})
    assert "leave_after: 90" in E.set_yaml_values(HOUSE, {"arming.leave_after": 90})


def test_check_settings():
    assert E.check_settings({"summary.every": 90.0}) == {"summary.every": 90}
    assert E.check_settings({"person_check.confirm_threshold": 0.651}) == {"person_check.confirm_threshold": 0.65}
    assert E.check_settings({"capture.every": 3.33}) == {"capture.every": 3.3}
    for bad in ({"summary.every": -1}, {"summary.every": "90"}, {"summary.every": 1.5}, {"gemini.api_key": 1},
                {"summary.max_images": 17}, {"summary.every": True}, {"person_check.confirm": 0.5},
                {"person_check.confirm_threshold": 1.5}):
        with pytest.raises(ValueError):
            E.check_settings(bad)


def test_apply_settings_takes_only_the_editable_fields():
    raw = copy.deepcopy(RAW)
    running = E.parse_config(raw)
    raw2 = yaml.safe_load(yaml.safe_dump(raw))
    raw2.setdefault("summary", {})["every"] = 90
    raw2.setdefault("triggered", {})["strong_sustain"] = 900  # not editable: needs a restart
    raw2.setdefault("night", {})["at"] = "23:00"
    new = E.apply_settings(running, E.parse_config(raw2))
    assert new.summary.every == 90
    assert new.triggered.strong_sustain == running.triggered.strong_sustain and new.night == running.night
    assert E.settings_values(new)["summary.every"] == 90
    assert {s.id for s in E.EDITABLE} >= {"triggered.sustain", "summary.first_after", "capture.hd_every"}
