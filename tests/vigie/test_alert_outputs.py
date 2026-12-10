"""Engine tests: the entrance light, the camera LEDs, and their config.

Run from the repo root:
    uv run --no-project --with pytest --with pyyaml pytest -p no:cacheprovider tests/vigie -q
"""

import pytest
import copy

import yaml

import vigie_core as E  # noqa: E402 - loaded by conftest.py

MAIN = "binary_sensor.front_door"
WINDOW = "binary_sensor.kitchen_window"
ROOM_LIGHT = "light.lampes_living"
LAMP = "light.lampe_living"

RAW = yaml.safe_load(f"""
alarm: {{codes: [{{name: Alice, code: "1234"}}]}}
language: en
notify:
  targets: [notify.mobile_app_phone]
tts: {{entity: tts.test}}
entry: {{zone: living}}
zones:
  living:
    camera: {{image: camera.living_direct, led: switch.living_led, capture: false}}
    contacts: [{{entity: {MAIN}, name: Front door, main: true}}]
    sirens: [switch.siren_1_alarm, media_player.living_cam]
    speakers: [{{entity: media_player.living, volume: 0.6}}]
  bedroom:
    night: "off"
    camera: {{image: camera.bedroom_direct, led: switch.bedroom_led, capture: false}}
    sirens: [switch.siren_2_alarm, media_player.bedroom_cam]
    speakers: [{{entity: media_player.bedroom, volume: 0.4}}]
  kitchen:
    contacts: [{{entity: {WINDOW}, name: Kitchen window}}]
  garden:
    camera: {{image: camera.garden_direct, privacy_switch: switch.garden_privacy, capture: false}}
gemini: {{api_key: KEY, strong: [gemini-4-carbon]}}
entrance_light: {{light: {ROOM_LIGHT}, after_disarm: 600}}
night: {{zone: bedroom}}
""")


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clk():
    return Clock()


@pytest.fixture
def eng(clk):
    e = E.Engine(E.parse_config(RAW), clock=clk)
    e.alarm_changed(None, E.DISARMED, {})
    e.dark = True
    return e


def arm(eng, mode=E.ARMED_AWAY):
    eng.alarm_changed(E.DISARMED, E.ARMING, {"arm_mode": mode})
    return eng.alarm_changed(E.ARMING, mode, {"arm_mode": mode})


def pending(eng, sensors, mode=E.ARMED_AWAY):
    return eng.alarm_changed(mode, E.PENDING, {"arm_mode": mode, "delay": 120,
                                               "open_sensors": {s: "open" for s in sensors}})


def trigger(eng, mode=E.ARMED_AWAY):
    arm(eng, mode)
    pending(eng, [MAIN], mode)
    return eng.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": mode})


def opened(eng, entity=MAIN):
    return eng.contact_changed(entity, "off", "on")


def kinds(cmds):
    return [type(c).__name__ for c in cmds]


# ----------------------------------------------------------------------- config

def test_config_new_sections():
    cfg = E.parse_config(RAW)
    assert cfg.entrance_light == E.EntranceLight(ROOM_LIGHT, 600, "sun.sun", 5.0)
    assert cfg.retention == E.Retention()  # the defaults
    assert cfg.drive.backfill == 1800 and cfg.drive.cleanup is False
    assert cfg.cameras["garden"].privacy_switch == "switch.garden_privacy"
    assert cfg.leds_for() == [("living", "switch.living_led"), ("bedroom", "switch.bedroom_led")]  # night or not


def test_privacy_block_implies_privacy_switch():
    raw = copy.deepcopy(RAW)
    raw["zones"]["living"]["camera"]["privacy"] = {"switch": "switch.living_privacy"}
    assert E.parse_config(raw).cameras["living"].privacy_switch == "switch.living_privacy"


def test_features_off_by_default():
    raw = copy.deepcopy(RAW)
    del raw["entrance_light"]
    cfg = E.parse_config(raw)
    assert cfg.entrance_light.light is None


def test_zone_name_and_icon():
    raw = copy.deepcopy(RAW)
    assert (E.parse_config(raw).zones["living"].name, E.parse_config(raw).zones["living"].icon) == ("Living", "")  # defaults
    raw["zones"]["living"].update({"name": " Living room ", "icon": "mdi:sofa"})
    z = E.parse_config(raw).zones["living"]
    assert (z.name, z.icon) == ("Living room", "sofa")


@pytest.mark.parametrize("mutate,match", [
    (lambda r: r.update({"flash": {"light": "light.x"}}), "unknown key"),  # not a valid key
    (lambda r: r["entrance_light"].update({"after_disarm": 0}), "after_disarm"),
    (lambda r: r["entrance_light"].update({"light": "switch.x"}), "not a light"),
    (lambda r: r["entrance_light"].update({"dark_below": "dusk"}), "dark_below"),
    (lambda r: r["entrance_light"].update({"dark_below": 45}), "dark_below"),
    (lambda r: r.update({"traces": {"every": 60}}), "unknown key"),  # not a valid key: the capture runs all the time
    (lambda r: r.update({"capture": {"armed": True}}), "unknown key"),
    (lambda r: r.update({"retention": {"full": 0}}), "retention.full"),
    (lambda r: r.update({"retention": {"full": 86400 * 10}}), "full <= thin_until <= keep"),
    (lambda r: r.update({"retention": {"recordings": 86400 * 90}}), "retention.recordings"),
    (lambda r: r.update({"retention": {"forever": 1}}), "unknown key"),
    (lambda r: r["zones"]["living"]["camera"].update({"led": "light.x"}), "not a switch"),
    (lambda r: r["zones"]["living"].update({"name": " "}), "living.name"),
    (lambda r: r["zones"]["living"].update({"icon": "Sofa!"}), "living.icon"),
])
def test_config_errors(mutate, match):
    raw = copy.deepcopy(RAW)
    mutate(raw)
    with pytest.raises(E.ConfigError, match=match):
        E.parse_config(raw)


@pytest.mark.parametrize("state,elevation,dark", [
    ("above_horizon", 4.9, True),   # dusk: before sunset, already dark indoors
    ("above_horizon", 5.0, False),
    ("above_horizon", 20, False),
    ("below_horizon", -4, True),
    ("above_horizon", None, False),  # no elevation: the horizon decides
    ("below_horizon", "bad", True),
    ("unavailable", None, None),     # unusable: keep the last answer
])
def test_entrance_light_dark(state, elevation, dark):
    assert E.parse_config(RAW).entrance_light.is_dark(state, elevation) is dark


def test_entrance_light_dark_below_setting():
    raw = copy.deepcopy(RAW)
    raw["entrance_light"]["dark_below"] = -2
    el = E.parse_config(raw).entrance_light
    assert el.dark_below == -2 and el.is_dark("above_horizon", -1) is False


def test_retention_and_drive_settings():
    raw = copy.deepcopy(RAW)
    raw["retention"] = {"full": 43200, "keep": 30 * 86400}
    raw.setdefault("drive", {}).update({"cleanup": True, "backfill": 600})
    cfg = E.parse_config(raw)
    assert (cfg.retention.full, cfg.retention.thin_until, cfg.retention.keep) == (43200, 86400, 30 * 86400)
    assert cfg.drive.cleanup is True and cfg.drive.backfill == 600


# ----------------------------------------------------------------------- entrance light

def welcome(cmds):
    return [c for c in cmds if isinstance(c, E.WelcomeLight)]


@pytest.mark.parametrize("mode", [E.ARMED_AWAY, E.ARMED_NIGHT])
def test_door_after_dark_armed_turns_the_light_on(eng, mode):
    arm(eng, mode)
    assert welcome(opened(eng)) == [E.WelcomeLight(ROOM_LIGHT)]  # with the countdown it starts


def test_door_after_dark_during_the_countdown(eng):
    arm(eng)
    pending(eng, [MAIN])
    assert welcome(opened(eng)) == [E.WelcomeLight(ROOM_LIGHT)]


def test_door_in_daylight_nothing(eng):
    eng.dark = False
    arm(eng)
    assert welcome(opened(eng)) == []


def test_disarmed_recently_turns_the_light_on(eng, clk):
    arm(eng)
    pending(eng, [MAIN])
    eng.alarm_changed(E.PENDING, E.DISARMED, {})
    clk.t += 300
    assert opened(eng) == [E.WelcomeLight(ROOM_LIGHT)]
    clk.t += 301  # 10 min 1 s after the disarm
    assert opened(eng) == []


def test_disarmed_for_long_or_unknown_nothing(eng, clk):
    assert opened(eng) == []  # disarmed since before Vigie started
    arm(eng)
    eng.alarm_changed(E.ARMED_AWAY, E.DISARMED, {})
    clk.t += 3600
    assert opened(eng) == []


def test_exit_delay_nothing(eng):
    eng.alarm_changed(E.DISARMED, E.ARMING, {"arm_mode": E.ARMED_AWAY})  # leaving: the room stays dark
    assert opened(eng) == []


def test_triggered_nothing(eng):
    trigger(eng)
    assert welcome(opened(eng)) == []


def test_other_contacts_and_other_lights_nothing(eng):
    arm(eng)
    assert welcome(opened(eng, WINDOW)) == []
    assert eng.contact_changed(MAIN, "on", "off") == []


def test_no_light_configured_nothing(clk):
    raw = copy.deepcopy(RAW)
    del raw["entrance_light"]
    e = E.Engine(E.parse_config(raw), clock=clk)
    e.alarm_changed(None, E.DISARMED, {})
    e.dark = True
    arm(e)
    assert welcome(opened(e)) == []


def test_welcome_light_comes_with_the_bypassed_door_logic(eng):
    """A bypassed main door that re-opens still starts a countdown."""
    eng.alarm_changed(E.DISARMED, E.ARMING, {"arm_mode": E.ARMED_AWAY})
    eng.alarm_changed(E.ARMING, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY, "bypassed_sensors": [MAIN]})
    out = opened(eng)
    assert out[0] == E.WelcomeLight(ROOM_LIGHT)
    assert eng.state == E.PENDING and E.StartTimer(E.T_ENTRY, 120) in out


# ----------------------------------------------------------------------- camera LEDs

def leds(cmds):
    return [c for c in cmds if isinstance(c, E.CameraLeds)]


def test_leds_on_at_the_countdown_not_again_when_triggered(eng):
    arm(eng)
    assert leds(pending(eng, [MAIN])) == [E.CameraLeds(True)]
    assert leds(eng.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})) == []  # no off/on toggle
    assert eng.leds


def test_leds_on_when_triggered_without_a_countdown(eng):
    arm(eng)
    out = pending(eng, [WINDOW])  # a window: the entry countdown, Vigie cuts it short
    assert leds(out) == [E.CameraLeds(True)]


def test_leds_at_night_too_and_off_with_it(eng):
    arm(eng, E.ARMED_NIGHT)
    assert leds(pending(eng, [MAIN], E.ARMED_NIGHT)) == [E.CameraLeds(True)]
    out = eng.alarm_changed(E.PENDING, E.DISARMED, {})
    assert leds(out) == [E.CameraLeds(False)]
    assert not eng.leds


def test_leds_off_when_back_to_armed(eng):
    arm(eng)
    pending(eng, [MAIN])
    out = eng.alarm_changed(E.PENDING, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    assert leds(out) == [E.CameraLeds(False)]


def test_leds_off_when_the_alarm_ends_back_to_armed(eng):
    trigger(eng)
    out = eng.alarm_changed(E.TRIGGERED, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    assert leds(out) == [E.CameraLeds(False)]


def test_leds_off_at_disarm_once(eng):
    trigger(eng)
    out = eng.alarm_changed(E.TRIGGERED, E.DISARMED, {})
    assert leds(out) == [E.CameraLeds(False)]
    assert leds(eng.alarm_changed(E.DISARMED, E.ARMING, {"arm_mode": E.ARMED_AWAY})) == []


def test_leds_never_toggled_by_arming_or_a_quiet_disarm(eng):
    assert leds(arm(eng)) == []
    assert leds(eng.alarm_changed(E.ARMED_AWAY, E.DISARMED, {})) == []


def test_leds_back_on_after_a_restart_while_triggered(clk):
    e = E.Engine(E.parse_config(RAW), clock=clk)
    out = e.resume(E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})
    assert leds(out) == [E.CameraLeds(True)]
    e2 = E.Engine(E.parse_config(RAW), clock=clk)
    assert leds(e2.resume(E.PENDING, {"arm_mode": E.ARMED_AWAY})) == [E.CameraLeds(True)]


def test_no_led_camera_no_command(clk):
    raw = copy.deepcopy(RAW)
    for z in raw["zones"].values():
        (z.get("camera") or {}).pop("led", None)
    e = E.Engine(E.parse_config(raw), clock=clk)
    e.alarm_changed(None, E.DISARMED, {})
    arm(e)
    assert leds(pending(e, [MAIN])) == []
