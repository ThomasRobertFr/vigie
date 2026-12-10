"""A house with cameras and no vision model: the cameras' own detections, `check: trust` or `check: record`."""

import copy

import pytest
import vigie_core as E
from test_engine import MAIN, RAW, Clock, arm, kinds, pending

RAWN = copy.deepcopy(RAW)
RAWN["zones"]["living"]["camera"] = {"image": "camera.living_direct", "capture": False}
RAWN["zones"]["living"]["sensors"] = [{"entity": "binary_sensor.living_person", "kind": "person", "check": "trust"}]
RAWN["zones"]["bedroom"]["camera"] = {"image": "camera.bedroom_direct", "capture": False}
RAWN["zones"]["bedroom"]["sensors"] = [{"entity": "binary_sensor.bedroom_person", "kind": "person", "check": "record"}]
RAWN["zones"]["garden"] = {"night": "check", "camera": {"image": "camera.garden_direct", "capture": False},
                           "sensors": [{"entity": "binary_sensor.garden_person", "kind": "person", "check": "trust"}]}
RAWN["garden"] = {"zone": "garden"}


@pytest.fixture
def clk():
    return Clock()


@pytest.fixture
def eng(clk):
    return E.Engine(E.parse_config(RAWN), clock=clk)


def test_config_without_llm():
    cfg = E.parse_config(RAWN)
    assert not cfg.llm and set(cfg.cameras) == {"living", "bedroom", "garden"}
    assert cfg.check_mode("living") == "trust" and cfg.check_mode("bedroom") == "record" and cfg.check_mode("kitchen") == ""
    raw = copy.deepcopy(RAWN)
    raw["zones"]["living"]["sensors"][0]["check"] = True  # an LLM check with no LLM
    with pytest.raises(E.ConfigError, match="check: true needs a vision model"):
        E.parse_config(raw)
    raw["zones"]["living"]["sensors"][0]["check"] = "maybe"
    with pytest.raises(E.ConfigError, match="trust, record or false"):
        E.parse_config(raw)
    raw["zones"]["living"]["sensors"][0]["check"] = False
    assert "binary_sensor.living_person" not in E.parse_config(raw).check_sensors()


def test_trust_alarms_away(eng):
    arm(eng)
    assert eng.person_detected("living", "person", "trust") == [E.PersonCheck("living", "detect")]
    out = eng.person_result("living", "detect", None, 3, "/media/x.jpg")
    assert out[0] == E.Presence("living") and any(isinstance(c, E.Notify) for c in out)
    assert eng.state == E.PENDING  # Vigie is the alarm: a trusted detection starts the countdown
    # the countdown runs now: the next detection is trusted (a human sign), as for any person sensor
    assert eng.person_detected("living", "person", "trust") == [E.PersonCheck("living", "trusted")]


def test_trust_does_nothing_indoors_at_night(eng):
    arm(eng, E.ARMED_NIGHT)  # night mode: someone is home
    assert eng.person_detected("living", "person", "trust") == []


def test_record_never_alarms(eng):
    arm(eng)
    assert eng.person_detected("bedroom", "person", "record") == [E.PersonCheck("bedroom", "record")]
    out = eng.person_result("bedroom", "record", None, 3, "/media/x.jpg")
    assert kinds(out) == ["Notify"]
    pending(eng, [MAIN])  # during the countdown a person sensor is trusted, whatever its check
    assert eng.person_detected("bedroom", "person", "record") == [E.PersonCheck("bedroom", "trusted")]
    assert eng.person_detected("bedroom", "motion", "record") == [E.PersonCheck("bedroom", "evidence")]


def test_alarm_without_llm_has_tick_but_no_checks_or_summaries(eng):
    arm(eng)
    pending(eng, [MAIN])
    out = eng.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})
    names = [c.name for c in out if isinstance(c, E.StartTimer)]
    assert E.T_TICK in names and E.T_CHECK not in names and E.T_SUMMARY not in names
    assert not any(isinstance(c, (E.CheckCameras, E.Summarize)) for c in out)


def test_sirens_tick_without_cameras(clk):
    eng = E.Engine(E.parse_config(RAW), clock=clk)  # no camera at all: the sustain still stops the sirens
    arm(eng)
    pending(eng, [MAIN])
    out = eng.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})
    assert E.StartTimer(E.T_TICK, E.SIREN_TICK) in out
    clk.t += eng.cfg.triggered.sustain + 1
    assert E.SirensOff() in eng.timer_fired(E.T_TICK)


def test_garden_watch_on_detections(eng, clk):
    arm(eng)
    assert eng.person_detected("garden", "person", "trust")[-1] == E.PersonCheck("garden", "detect")
    out = eng.person_result("garden", "detect", None, 2)
    assert eng.garden_first is not None and E.StartTimer(E.T_GARDEN, eng.cfg.garden.check_every) in out
    clk.t += 30  # each new detection is a sighting (no LLM check): it keeps the watch going
    assert eng.person_detected("garden", "person", "trust")[-1] == E.PersonCheck("garden", "detect")
    eng.person_result("garden", "detect", None, 2)
    clk.t += eng.cfg.garden.check_every
    out = eng.timer_fired(E.T_GARDEN)
    assert not any(isinstance(c, E.CheckGarden) for c in out) and eng.garden_first is not None
    clk.t += eng.cfg.garden.end_after  # nobody detected for end_after: the watch ends
    out = eng.timer_fired(E.T_GARDEN)
    assert eng.garden_first is None and any(isinstance(c, E.Notify) for c in out)


def test_garden_escalates_on_detections(eng, clk):
    arm(eng)
    eng.person_result("garden", "detect", None, 2)
    seen = []
    for _ in range(int(eng.cfg.garden.alarm_after // 20) + 1):  # someone stays: detected every 20 s
        clk.t += 20
        eng.person_detected("garden", "person", "trust")
        seen += eng.person_result("garden", "detect", None, 2)
    assert any(isinstance(c, E.GardenSiren) for c in seen) and any(isinstance(c, E.TriggerAlarm) for c in seen)
