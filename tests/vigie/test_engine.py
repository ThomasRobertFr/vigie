"""Unit tests for the vigie engine (no Home Assistant needed).

Run from the repo root:
    uv run --no-project --with pytest --with pyyaml pytest -p no:cacheprovider tests/vigie -q
"""

import copy

import pytest
import yaml

import vigie_core as E  # noqa: E402 - loaded by conftest.py

MAIN = "binary_sensor.front_door"
GLASS = "binary_sensor.glass_door"
WINDOW = "binary_sensor.kitchen_window"
PRESENCE = "binary_sensor.presence_living"

RAW = yaml.safe_load(f"""
alarm: {{codes: [{{name: Alice, code: "1234"}}]}}
language: en
notify:
  targets: [notify.mobile_app_phone]
tts: {{entity: tts.test}}
entry: {{zone: living}}
zones:
  living:
    contacts:
      - {{entity: {MAIN}, name: Front door, main: true}}
      - {{entity: {GLASS}, name: Glass door, main: true}}
    sirens: [switch.siren_1_alarm]
    speakers: [{{entity: media_player.living, volume: 0.6}}]
  bedroom:
    sirens: [switch.siren_2_alarm]
    speakers: [{{entity: media_player.bedroom, volume: 0.4}}]
  kitchen:
    contacts:
      - {{entity: {WINDOW}, name: Kitchen window}}
night: {{zone: bedroom}}
""")


@pytest.fixture
def eng():
    return E.Engine(E.parse_config(RAW))


def arm(eng, mode=E.ARMED_AWAY, bypassed=None):
    eng.alarm_changed(E.DISARMED, E.ARMING, {"arm_mode": mode})
    return eng.alarm_changed(E.ARMING, mode, {"arm_mode": mode, "bypassed_sensors": bypassed})


def pending(eng, sensors, mode=E.ARMED_AWAY, delay=120):
    return eng.alarm_changed(mode, E.PENDING, {"arm_mode": mode, "delay": delay,
                                               "open_sensors": {s: "open" for s in sensors}})


def kinds(cmds):
    return [type(c).__name__ for c in cmds]


# ----------------------------------------------------------------------- config

def test_config_defaults():
    cfg = E.parse_config(RAW)
    assert cfg.sounds.chime.zigbee == {"melody": 1, "volume": "low", "duration": 1}
    assert cfg.sounds.chime.speaker is None and cfg.sounds.chime.siren is None  # neither chimes
    assert [w.before for w in cfg.entry.warnings] == [60, 30]
    assert cfg.label(WINDOW) == "Kitchen window"
    assert cfg.message("night_door", label="Door X") == "Door X open, night alarm."


@pytest.mark.parametrize("mutate,match", [
    (lambda r: r.pop("alarm"), "alarm"),
    (lambda r: r["zones"]["kitchen"]["contacts"].append({"entity": MAIN, "name": "dup"}), "already in zones"),
    (lambda r: r["zones"]["living"]["contacts"].append({"entity": "light.x", "name": "bad"}), "contacts\\[2\\].entity: a binary_sensor"),
    (lambda r: r["zones"]["living"]["contacts"].append({"entity": "binary_sensor.x", "main": True}), r"contacts\[2\]\.name: missing"),
    (lambda r: r["zones"]["living"]["contacts"].append({"entity": "binary_sensor.x", "name": "P", "primary": True}),
     "contacts\\[2\\]: unknown key"),
    (lambda r: r["zones"]["living"]["contacts"].append({"entity": "binary_sensor.x", "label": "P"}), "unknown key"),  # name now
    (lambda r: r["zones"]["living"]["contacts"].append("binary_sensor.x"), "expected {entity"),
    (lambda r: r["zones"]["living"].update({"contacts": {MAIN: "Porte"}}), "contacts: a list"),  # a mapping is not accepted
    (lambda r: [c.update({"main": False}) for c in r["zones"]["living"]["contacts"]], "at least one contact with main: true"),
    (lambda r: r.update({"entry": {"zone": "kitchen"}}), "has no speakers"),
    (lambda r: r.update({"entry": {"zone": "garage"}}), "unknown zone"),
    (lambda r: r.update({"night": {"zone": "garage"}}), "night.zone: unknown zone"),
    (lambda r: r.update({"entry": {"speaker": "living"}}), "entry: unknown key"),
    (lambda r: r.update({"sounds": {"chime": {"zigbee": {"volume": "loud"}}}}), "sounds.chime.zigbee.volume"),
    (lambda r: r.update({"sounds": {"chime": {"speaker": {"loud": "/x.wav"}}}}), "sounds.chime: unknown key"),
    (lambda r: r.update({"sounds": {"alarm": {"siren": {"volume_level": 3}}}}), "sounds.alarm.siren.volume_level"),
    (lambda r: r.update({"sounds": {"alarm": {"siren": {"melody": 3}}}}), "sounds.alarm.siren: unknown key"),
    (lambda r: r.update({"sounds": {"bell": {}}}), "sounds: unknown key"),
    (lambda r: r.update({"entry": {"chime": {"volume": "low"}}}), "entry: unknown key"),
    (lambda r: r.update({"entry": {"chime_volume": "low"}}), "entry: unknown key"),
    (lambda r: r["zones"]["living"].update({"sirens": [{"z2m": "Siren 1"}]}), "sirens\\[0\\]: unknown key"),
    (lambda r: r["zones"]["living"].update({"sirens": [{"entity": "switch.x_alarm", "z2m": "S"}]}), "unknown key"),  # not a valid key
    (lambda r: r["zones"]["living"].update({"sirens": ["Siren 1"]}), "a Zigbee siren"),
    (lambda r: r["zones"]["living"].update({"sirens": [{"entity": "light.x_alarm"}]}), "a Zigbee siren"),
    (lambda r: r["zones"]["living"].update({"sirens": [{"entity": "switch.x"}]}), "_alarm"),
    (lambda r: r["zones"]["living"].update({"sirens": {"living": "switch.x_alarm"}}), "sirens: a list"),
    (lambda r: r["zones"]["living"].update({"sirens": ["media_player.living"]}), "one place, one role"),
    (lambda r: r["zones"]["bedroom"].update({"sirens": [{"entity": "switch.siren_1_alarm"}]}), "already in"),
    (lambda r: r["zones"].update({"Garage": {}}), "lowercase"),
    (lambda r: r["zones"]["kitchen"].update({"area": "living"}), "area living in more than one zone"),
    (lambda r: r.update({"zones": {}}), "zones: expected a mapping"),
    (lambda r: r.update({"cameras": {}}), "vigie.yaml: unknown key"),
    (lambda r: r.update({"contacts": {}}), "vigie.yaml: unknown key"),
    (lambda r: r.update({"night_speaker": "bedroom"}), "vigie.yaml: unknown key"),
    # one way to read a number: whole numbers, no booleans, bounds declared with each key
    (lambda r: r["entry"].update({"warning_before": 30}), "entry.warning_before: replaced by entry.warnings"),
    (lambda r: r["entry"].update({"warnings": [{"before": 30}]}), r"entry.warnings\[0\].message"),
    (lambda r: r["entry"].update({"warnings": [{"before": 0, "message": "x"}]}), r"entry.warnings\[0\].before"),
    (lambda r: r["entry"].update({"warnings": [{"before": 30, "message": "a"}, {"before": 30, "message": "b"}]}),
     "same `before`"),
    (lambda r: r["entry"].update({"warnings": {"before": 30}}), "entry.warnings: a list"),
    (lambda r: r.update({"triggered": {"siren_refresh": 0}}), "triggered.siren_refresh: must be >= 1"),
    (lambda r: r.update({"tts": {"entity": "tts.test", "timeout": float("inf")}}), "tts.timeout: expected a number"),
    (lambda r: r["zones"]["living"]["speakers"][0].update({"volume": 60}), r"speakers\[0\]\.volume: must be between 0 and 1"),
    (lambda r: r.update({"arming": ["person.a"]}), "arming: expected a mapping"),
    (lambda r: r["zones"].update({"garage": "x"}), "zones.garage: expected a mapping"),
    (lambda r: r.update({"entry": {}}), "entry.zone: missing"),
])
def test_config_errors(mutate, match):
    raw = copy.deepcopy(RAW)
    mutate(raw)
    with pytest.raises(E.ConfigError, match=match):
        E.parse_config(raw)


def test_config_no_other_contacts():
    raw = copy.deepcopy(RAW)
    del raw["zones"]["kitchen"]["contacts"]
    assert E.parse_config(raw).other_contacts == {}


# ----------------------------------------------------------------------- arming / bypass

def test_arm_without_bypass_is_silent(eng):
    assert arm(eng) == []


def test_arm_with_bypassed_sensor_alerts(eng):
    out = arm(eng, bypassed=[WINDOW])
    assert kinds(out) == ["Notify"]
    assert "Kitchen window" in out[0].message
    assert eng.bypassed == [WINDOW]


def test_rearm_after_pending_does_not_realert(eng):
    arm(eng, bypassed=[WINDOW])
    pending(eng, [MAIN])
    out = eng.alarm_changed(E.PENDING, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY,
                                                      "bypassed_sensors": [WINDOW]})
    assert not any(isinstance(c, E.Notify) for c in out)


# ----------------------------------------------------------------------- entry countdown

def test_main_door_away_courtesy(eng):
    arm(eng)
    out = pending(eng, [MAIN], delay=120)
    assert isinstance(out[0], E.Notify) and "Front door" in out[0].message
    assert out[1] == E.Say("living", eng.cfg.message("welcome"))
    assert out[2] == E.Chime("living")
    assert out[3] == E.StartTimer(E.T_WARNING_PREFIX + "1", 60)  # the default warnings: 60 s, then 30 s before the end
    assert out[4] == E.StartTimer(E.T_WARNING_PREFIX + "2", 90)


def test_default_warnings_say_the_languages_texts(eng):
    arm(eng)
    pending(eng, [MAIN])
    assert eng.timer_fired(E.T_WARNING_PREFIX + "1") == [E.Say("living", "One minute left before the siren."), E.Chime("living")]
    assert eng.timer_fired(E.T_WARNING_PREFIX + "2") == [E.Say("living", "Thirty seconds left before the siren."), E.Chime("living")]
    assert eng.cfg.message("entry_warning_1") == "One minute left before the siren."  # the Tests tab's key
    assert "last60" not in eng.cfg.messages
    # a countdown shorter than a warning's `before`: that warning isn't scheduled
    out = pending(eng, [MAIN], delay=45)
    assert [c.name for c in out if isinstance(c, E.StartTimer)] == [E.T_WARNING_PREFIX + "2"]


def test_warnings_from_the_list():
    raw = copy.deepcopy(RAW)
    raw["entry"]["warnings"] = [{"before": 20, "message": "Last call."}, {"before": 90, "message": "Ninety."},
                                {"before": 45, "message": "Forty-five."}]
    e = E.Engine(E.parse_config(raw))
    assert [w.before for w in e.cfg.entry.warnings] == [90, 45, 20]  # latest first
    arm(e)
    timers = [c for c in pending(e, [MAIN], delay=120) if isinstance(c, E.StartTimer)]
    assert [(c.name, c.seconds) for c in timers] == [(E.T_WARNING_PREFIX + "1", 30), (E.T_WARNING_PREFIX + "2", 75), (E.T_WARNING_PREFIX + "3", 100)]
    assert e.timer_fired(E.T_WARNING_PREFIX + "3")[0] == E.Say("living", "Last call.")
    raw["entry"]["warnings"] = []
    e = E.Engine(E.parse_config(raw))
    arm(e)
    assert not any(isinstance(c, E.StartTimer) for c in pending(e, [MAIN], delay=120))


def test_warnings_after_disarm_are_silent(eng):
    arm(eng)
    pending(eng, [MAIN])
    eng.alarm_changed(E.PENDING, E.DISARMED, {})
    assert eng.timer_fired(E.T_WARNING_PREFIX + "2") == [] and eng.timer_fired(E.T_WARNING_PREFIX + "1") == []


def test_window_away_triggers_immediately(eng):
    arm(eng)
    out = eng.contact_changed(WINDOW, "off", "on")
    assert eng.state == E.TRIGGERED
    change = next(c for c in out if isinstance(c, E.AlarmChanged))
    assert (change.old, change.new) == (E.ARMED_AWAY, E.TRIGGERED) and "Kitchen window" in change.reason


def test_window_during_the_away_countdown_triggers(eng):
    arm(eng)
    eng.contact_changed(MAIN, "off", "on")
    assert eng.state == E.PENDING
    eng.contact_changed(WINDOW, "off", "on")
    assert eng.state == E.TRIGGERED


def test_presence_pending_away_welcome_too(eng):
    """Someone seen inside with no door open (lost door packet, unmonitored way in): same welcome."""
    arm(eng)
    out = pending(eng, [PRESENCE])
    assert kinds(out) == ["Notify", "Say", "Chime", "StartTimer", "StartTimer"]
    assert out[1] == E.Say("living", eng.cfg.message("welcome"))


def test_vacation_behaves_like_away(eng):
    arm(eng, E.ARMED_VACATION)
    eng.contact_changed(WINDOW, "off", "on")
    assert eng.state == E.TRIGGERED


def test_night_window_countdown_bedroom_message(eng):
    arm(eng, E.ARMED_NIGHT)
    out = pending(eng, [WINDOW], mode=E.ARMED_NIGHT)
    assert out[1:] == [E.Say("bedroom", "Kitchen window open, night alarm.")]


def test_night_main_door_no_courtesy_no_chime(eng):
    arm(eng, E.ARMED_NIGHT)
    out = pending(eng, [MAIN], mode=E.ARMED_NIGHT)
    assert kinds(out) == ["Notify", "Say"] and out[1].speaker == "bedroom"


def test_short_delay_no_warning_timer(eng):
    arm(eng)
    out = pending(eng, [MAIN], delay=20)
    assert not any(isinstance(c, E.StartTimer) for c in out)


# ----------------------------------------------------------------------- disarm / trigger

def test_disarm_after_pending_away(eng):
    arm(eng)
    pending(eng, [MAIN])
    out = eng.alarm_changed(E.PENDING, E.DISARMED, {})
    assert out[0] == E.SirensOff()
    assert E.CancelTimer(E.T_WARNING_PREFIX + "2") in out
    assert out[-2] == E.Say("living", "Alarm off.")
    assert out[-1].data["tag"] == E.COUNTDOWN_TAG and "disarmed" in out[-1].message


def test_plain_disarm_only_stops(eng):
    arm(eng)
    out = eng.alarm_changed(E.ARMED_AWAY, E.DISARMED, {})
    assert kinds(out) == ["SirensOff"] + ["CancelTimer"] * 11  # 2: the sirens' lost timers


def test_disarm_night_no_message(eng):
    arm(eng, E.ARMED_NIGHT)
    pending(eng, [MAIN], mode=E.ARMED_NIGHT)
    out = eng.alarm_changed(E.PENDING, E.DISARMED, {})
    assert not any(isinstance(c, E.Say) for c in out)


def test_triggered_cancels_timers(eng):
    arm(eng)
    pending(eng, [MAIN])
    out = eng.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})
    assert E.CancelTimer(E.T_WARNING_PREFIX + "2") in out
    assert eng.timer_fired(E.T_WARNING_PREFIX + "2") == []


# ----------------------------------------------------------------------- bypassed contacts

def test_bypassed_window_closed_then_opened_away_is_a_plain_window(eng):
    """Closed, a bypassed contact is watched again: opened again, it is any window."""
    arm(eng, bypassed=[WINDOW])
    eng.contact_changed(WINDOW, "on", "off")
    assert eng.bypassed == []
    eng.contact_changed(WINDOW, "off", "on")
    assert eng.state == E.TRIGGERED


def test_non_bypassed_contact_starts_the_entry_countdown(eng):
    arm(eng)
    eng.contact_changed(MAIN, "off", "on")
    assert eng.state == E.PENDING and eng.open_sensors == {MAIN: "on"}


def test_contact_ignored_when_disarmed(eng):
    assert eng.contact_changed(MAIN, "off", "on") == []


def test_unavailable_transitions_ignored(eng):
    arm(eng, bypassed=[WINDOW])
    assert eng.contact_changed(WINDOW, "unavailable", "on") == []


# ----------------------------------------------------------------------- mute

def test_split_muted():
    cmds = [E.Say("living", "a"), E.Chime("living"),
            E.Say("bedroom", "b"), E.TriggerAlarm("x")]
    cmds.append(E.SirensOn(E.FULL_AWAY))
    run, muted = E.split_muted(cmds, sounds_on=False)
    assert muted == [E.SirensOn(E.FULL_AWAY)]  # only the sirens: every message plays
    assert run == cmds[:-1]
    run, muted = E.split_muted(cmds, sounds_on=True)
    assert muted == [] and run == cmds


# ======================================================================= the alarm going off

RAW2 = copy.deepcopy(RAW)
RAW2["zones"]["living"]["camera"] = {"image": "camera.living_direct", "capture": False}
RAW2["zones"]["living"]["sirens"].append("media_player.living_cam")
RAW2["zones"]["bedroom"].update({"night": "off", "camera": {"image": "camera.bedroom_direct", "capture": False}})
RAW2["zones"]["bedroom"]["sirens"].append("media_player.bedroom_cam")
RAW2["zones"]["garden"] = {"night": "check", "camera": {"image": "camera.garden_direct", "capture": False}}
RAW2.update(yaml.safe_load("""
blinds: cover.blinds_all
gemini:
  api_key: KEY
  strong: [gemini-4-carbon, gemini-4-hydrogen]
"""))


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clk():
    return Clock()


@pytest.fixture
def eng2(clk):
    return E.Engine(E.parse_config(RAW2), clock=clk)


def trigger(eng, mode=E.ARMED_AWAY):
    arm(eng, mode)
    pending(eng, [MAIN], mode=mode)
    return eng.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": mode})


def test_siren_checks_only_for_kinds_in_use():
    """A house without HA sirens or speaker sirens isn't held to their lengths."""
    raw = copy.deepcopy(RAW2)
    for z in raw["zones"].values():
        z["sirens"] = [s for s in z.get("sirens", []) if not s.startswith("media_player.")]
    raw["sounds"] = {"alarm": {"siren": {"duration": 200}, "speaker": {"length": 100}}}
    E.parse_config(raw)  # no error: neither kind is in use


def test_alarm_config_defaults():
    cfg = E.parse_config(RAW2)
    assert cfg.sounds.alarm.zigbee == {"melody": 11, "volume": "high", "duration": 300} and cfg.sounds.alarm.siren == {}
    assert cfg.triggered.sustain == 300 and cfg.triggered.strong_sustain == 600 and cfg.triggered.check_backoff == (10, 15, 30, 60, 90, 120)
    assert cfg.triggered.siren_refresh == 240 and cfg.night.sirens_for == 180
    assert cfg.cameras["bedroom"].night == "off" and cfg.cameras["garden"].night == "check"
    assert cfg.cameras["living"].night == "full" and cfg.capture.rooms == ()


@pytest.mark.parametrize("patch,match", [
    ({"zones": {"x": {"camera": {"image": "light.x"}}}}, "not a camera"),
    ({"zones": {"x": {"camera": {"image": "camera.x", "speaker": "media_player.x"}}}}, "zones.x.camera: unknown key"),  # a siren now
    ({"zones": {"x": {"camera": {"image": "camera.x", "night": "off"}}}}, "zones.x.camera: unknown key"),  # the zone's
    ({"zones": {"x": {"camera": "camera.x"}}}, "zones.x.camera: expected a mapping"),
    ({"zones": {"x": {"speakers": [{"entity": "switch.x"}]}}}, "not a media_player"),
    ({"sounds": {"alarm": {"zigbee": {"duration": 1800}}}}, "zigbee.duration"),
    ({"sounds": {"alarm": {"zigbee": {"volume": "loud"}}}}, "sounds.alarm.zigbee.volume"),
    ({"sounds": {"alarm": {"siren": {"duration": 200}}},
      "zones": {**RAW2["zones"], "living": {**RAW2["zones"]["living"],
                                           "sirens": [*RAW2["zones"]["living"]["sirens"], "siren.x"]}}},
     "shorter than sounds.alarm.siren.duration"),
    ({"triggered": {"siren": {"volume": "high"}}}, "triggered: unknown key"),
    ({"triggered": {"siren_refresh": 400}}, "siren_refresh"),
    ({"sounds": {"alarm": {"speaker": {"length": 200}}}}, "speaker.length must be > triggered.siren_refresh"),
    ({"sounds": {"alarm": {"speaker": {"loud": "alarm.wav"}}}}, "speaker.loud: a URL"),
    ({"sounds": {"alarm": {"speaker": {"volume": 1}}}}, "sounds.alarm.speaker: unknown key"),
    ({"triggered": {"camera_sound": {"length": 300}}}, "triggered: unknown key"),
    ({"triggered": {"camera_siren_duration": 300}}, "triggered: unknown key"),
    ({"gemini": {"api_key": "K", "strong": []}}, "gemini.strong"),
    ({"gemini": {"api_key": "K", "models": ["m"]}}, "gemini: unknown key"),
    ({"gemini": None, "openai": {"strong": []}}, "openai.strong"),
    ({"gemini": None, "openai": {"strong": ["m"], "model": "m"}}, "openai: unknown key"),
    ({"gemini": None, "openai": {"strong": ["m"], "url": "localhost:11434"}}, "openai.url"),
    ({"gemini": None, "openai": {"strong": "m", "fast": [1]}}, "openai.fast: a list"),
    ({"gemini": {"api_key": "K", "strong": ["m"]}, "openai": {"strong": ["m"]}}, "not both"),
    ({"drive": {"credentials": "/x.json"}}, "drive"),
    ({"night": {"siren": "living"}}, "night: unknown key"),
    ({"zones": {"x": {"night": "never"}}}, "night: one of full, check, off"),
    ({"zones": {"x": {"bedroom": True}}}, "zones.x: unknown key"),
    ({"triggered": {"check_backoff": [10, 5000]}}, r"triggered\.check_backoff\[1\]: must be between 5 and 600"),
    ({"triggered": {"check_backoff": [30, 10]}}, "check_backoff: never shorter"),
    ({"triggered": {"check_backoff": []}}, "check_backoff: a list of seconds"),
    ({"triggered": {"check_every": 30}}, "triggered: unknown key"),
    ({"triggered": {"message_every": -5}}, "triggered.message_every"),
    ({"sounds": {"alarm": {"zigbee": {"duration": 120}}}, "triggered": {"siren_refresh": 60}, "night": {"zone": "bedroom", "sirens_for": 180}},
     "night.sirens_for"),
    ({"blinds": "switch.blinds"}, "not a cover"),
    ({"messages": {"intrusoin": "x"}}, "unknown key"),
    ({"messages": {"intrusion": "Intrus dans {room}"}}, "messages.intrusion: bad placeholder"),
    ({"messages": {"night_door": "{label ouverte"}}, "messages.night_door"),
])
def test_alarm_config_errors(patch, match):
    raw = copy.deepcopy(RAW2)
    raw.update(patch)
    with pytest.raises(E.ConfigError, match=match):
        E.parse_config(raw)


def test_trigger_away_starts_everything(eng2):
    out = trigger(eng2)
    assert E.SirensOn(E.FULL_AWAY) in out
    assert E.CloseBlinds() in out
    says = [c for c in out if isinstance(c, E.Say)]
    assert {c.speaker for c in says} == {"living", "bedroom"}
    check = [c for c in out if isinstance(c, E.CheckCameras)][0]
    assert check.rooms == ("living", "bedroom", "garden") and check.incident.startswith("incident_")
    assert E.StartTimer(E.T_TICK, 30) in out and E.StartTimer(E.T_MESSAGE, 45) in out
    assert E.AllLightsOff() in out  # no light to work by


def test_sirens_are_muted_but_blinds_and_messages_are_not(eng2):
    run, muted = E.split_muted(trigger(eng2), sounds_on=False)
    assert E.SirensOn(E.FULL_AWAY) in muted and E.CloseBlinds() in run
    assert not any(isinstance(c, E.Say) for c in muted) and any(isinstance(c, E.Say) for c in run)


def test_message_repeats(eng2):
    trigger(eng2)
    out = eng2.timer_fired(E.T_MESSAGE)
    assert kinds(out) == ["Say", "Say", "StartTimer"]


def tick(eng, clk, seconds):
    clk.t += seconds
    return eng.timer_fired(E.T_TICK)


def test_sirens_stop_after_5_min_without_sign(eng2, clk):
    trigger(eng2)
    for _ in range(9):  # 270 s
        assert E.SirensOff() not in tick(eng2, clk, 30)
    out = tick(eng2, clk, 30)  # 300 s
    assert out[0] == E.SirensOff() and kinds(out)[1] == "Notify"
    assert not any(isinstance(c, E.CheckCameras) for c in out)  # the checks have their own timer
    assert any(isinstance(c, E.CheckCameras) for c in eng2.timer_fired(E.T_CHECK))  # and continue
    assert E.SirensOff() not in tick(eng2, clk, 30)  # only once


def check_round(eng, clk, seconds):
    """The check timer fires `seconds` later -> (round started?, the next delay)."""
    clk.t += seconds
    out = eng.timer_fired(E.T_CHECK)
    nxt = [c.seconds for c in out if isinstance(c, E.StartTimer) and c.name == E.T_CHECK]
    return any(isinstance(c, E.CheckCameras) for c in out), nxt[0] if nxt else None


def test_check_rounds_back_off_after_the_last_person(eng2, clk):
    out = trigger(eng2)
    check = next(c for c in out if isinstance(c, E.CheckCameras))
    assert check.next_in == 10 and E.StartTimer(E.T_CHECK, 10) in out and E.StartTimer(E.T_TICK, 30) in out
    delays = []
    d = 10
    for _ in range(8):
        started, d = check_round(eng2, clk, d)
        assert started
        delays.append(d)
    assert delays == [15, 30, 60, 90, 120, 120, 120, 120]


def test_person_seen_brings_the_next_round_to_10_s(eng2, clk):
    trigger(eng2)
    for d in (10, 15, 30):  # the next round is now 60 s away
        check_round(eng2, clk, d)
    clk.t += 5
    out = eng2.human_seen(["living"], "x")
    assert E.StartTimer(E.T_CHECK, 10) in out
    assert check_round(eng2, clk, 10) == (True, 15)  # then 15, 30… again


def test_person_seen_keeps_a_sooner_round(eng2, clk):
    trigger(eng2)
    check_round(eng2, clk, 10)  # next in 15 s
    clk.t += 8  # 7 s left: sooner than 10 s, left as is
    assert not any(c == E.StartTimer(E.T_CHECK, 10) for c in eng2.human_seen(["living"], "x"))
    assert check_round(eng2, clk, 7) == (True, 10)  # and the backoff starts again from it


def test_trusted_detection_resets_the_backoff(eng2, clk):
    trigger(eng2)
    for d in (10, 15, 30, 60):  # next in 90 s
        check_round(eng2, clk, d)
    out = eng2.person_result("living", "trusted", None, 1)
    assert E.StartTimer(E.T_CHECK, 10) in out


def test_no_backoff_reset_outside_an_alarm(eng2, clk):
    arm(eng2)
    assert eng2.human_seen(["living"], "x") == []
    assert eng2._person_seen() == []


def test_human_seen_sustains(eng2, clk):
    trigger(eng2)
    clk.t += 200
    out = eng2.human_seen(["living"], "une personne")
    assert kinds(out) == ["Notify"]  # sirens still on: no re-send
    for _ in range(8):  # 200 + 240 = 440 s after the trigger, 240 s after the sign
        assert E.SirensOff() not in tick(eng2, clk, 30)
    assert tick(eng2, clk, 60)[0] == E.SirensOff()


def test_human_seen_restarts_sirens(eng2, clk):
    trigger(eng2)
    clk.t += 300
    eng2.timer_fired(E.T_TICK)  # sirens off
    assert not eng2.sirens_on
    out = eng2.human_seen(["garden"])
    assert E.SirensOn(E.FULL_AWAY) in out and eng2.sirens_on


def test_human_notification_each_round_per_room_with_its_picture(eng2, clk):
    trigger(eng2)
    out = eng2.human_seen(["living"], "living : un homme", image="/media/cameras/x/living.jpg")
    assert kinds(out) == ["Notify"] and out[0].title.endswith("living")
    assert out[0].data["image"] == "/media/cameras/x/living.jpg" and out[0].message == "living : un homme"
    clk.t += 10
    assert eng2.human_seen(["living"]) == []  # same round
    out2 = eng2.human_seen(["bedroom"])  # another room: its own notification
    assert kinds(out2) == ["Notify"] and out2[0].title.endswith("bedroom")
    clk.t += 20  # 30 s: the next round
    out3 = eng2.human_seen(["living"])
    assert kinds(out3) == ["Notify"]
    assert len({out[0].data["tag"], out2[0].data["tag"], out3[0].data["tag"]}) == 3  # they pile up on the phone


def test_human_notification_same_without_summaries(clk):
    raw = copy.deepcopy(RAW2)
    raw["summary"] = {"every": 0}
    eng = E.Engine(E.parse_config(raw), clock=clk)
    trigger(eng)
    assert kinds(eng.human_seen(["living"])) == ["Notify"]
    clk.t += 30
    assert kinds(eng.human_seen(["living"])) == ["Notify"]


def test_human_notification_rounds_restart_with_a_new_incident(eng2, clk):
    trigger(eng2)
    assert kinds(eng2.human_seen(["living"])) == ["Notify"]
    eng2.alarm_changed(E.TRIGGERED, E.DISARMED, {})
    assert eng2.human_notified == {}


def test_contact_opening_is_a_sign(eng2, clk):
    trigger(eng2)
    clk.t += 290
    eng2.contact_changed(WINDOW, "off", "on")
    clk.t += 30
    assert E.SirensOff() not in eng2.timer_fired(E.T_TICK)


def test_strong_sign_keeps_10_min(eng2, clk):
    trigger(eng2)
    eng2.sign("living camera unreachable", strong=True)
    clk.t += 590
    assert E.SirensOff() not in eng2.timer_fired(E.T_TICK)
    clk.t += 20
    assert eng2.timer_fired(E.T_TICK)[0] == E.SirensOff()


def test_sirens_refreshed_before_device_stops(eng2, clk):
    trigger(eng2)
    eng2.human_seen(["living"])
    out = []
    for _ in range(8):
        out += tick(eng2, clk, 30)
    assert out.count(E.SirensOn(E.FULL_AWAY)) == 1  # once at 240 s


def test_disarm_ends_incident(eng2, clk):
    trigger(eng2)
    out = eng2.alarm_changed(E.TRIGGERED, E.DISARMED, {})
    assert out[0] == E.SirensOff()
    assert E.CancelTimer(E.T_TICK) in out and E.CancelTimer(E.T_MESSAGE) in out
    assert out[-2] == E.Say("living", "Alarm off.")
    assert eng2.timer_fired(E.T_TICK) == [] and eng2.human_seen(["living"]) == []


def test_trigger_time_over_back_to_armed(eng2):
    trigger(eng2)
    out = eng2.alarm_changed(E.TRIGGERED, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    assert E.SirensOff() in out and E.CancelTimer(E.T_TICK) in out
    assert eng2.incident is None


def test_retrigger_starts_new_incident(eng2, clk):
    trigger(eng2)
    eng2.alarm_changed(E.TRIGGERED, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    clk.t += 5
    out = eng2.alarm_changed(E.ARMED_AWAY, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})
    assert E.SirensOn(E.FULL_AWAY) in out


def test_night_trigger(eng2, clk):
    out = trigger(eng2, E.ARMED_NIGHT)
    assert E.SirensOn(E.FULL_NIGHT) in out
    says = [c for c in out if isinstance(c, E.Say)]
    assert says == [E.Say("bedroom", "Intrusion: alarm triggered.")]
    check = [c for c in out if isinstance(c, E.CheckCameras)][0]
    assert "bedroom" not in check.rooms
    assert E.StartTimer(E.T_NIGHT_STOP, 180) in out
    assert not any(isinstance(c, E.StartTimer) and c.name == E.T_MESSAGE for c in out)
    assert E.AllLightsOff() not in out  # someone is home: lights untouched


def test_night_no_sustain_fixed_stop(eng2, clk):
    trigger(eng2, E.ARMED_NIGHT)
    out = eng2.human_seen(["living"])
    assert kinds(out) == ["Notify"]  # notification only, no sirens restarted at night
    clk.t += 180
    assert eng2.timer_fired(E.T_NIGHT_STOP) == [E.SirensOff()]
    clk.t += 30
    assert E.SirensOff() not in eng2.timer_fired(E.T_TICK)  # ticks: checks only


def test_no_cameras_no_checks(eng):
    out = trigger(eng)
    assert not any(isinstance(c, E.CheckCameras) for c in out)
    assert E.SirensOn(E.FULL_AWAY) in out


# ======================================================================= garden

RAW3 = copy.deepcopy(RAW2)
RAW3["zones"]["living"]["camera"]["ping"] = "binary_sensor.ping_living"
RAW3["zones"]["garden"]["camera"]["ping"] = "binary_sensor.ping_garden"
RAW3.update(yaml.safe_load("""
garden:
  zone: garden
  trigger: binary_sensor.presence_garden
  light: light.garden_floodlight_timed
tamper:
  internet_ping: binary_sensor.ping_internet
lights:
  exclude: ["*_floodlight_timed", light.christmas_tree]
  ignore_automations: [automation.holiday_lights]
"""))


@pytest.fixture
def eng3(clk):
    return E.Engine(E.parse_config(RAW3), clock=clk)


def test_garden_tamper_config():
    cfg = E.parse_config(RAW3)
    assert cfg.garden.trigger == "binary_sensor.presence_garden"
    assert cfg.garden.siren_short is None and cfg.garden.siren_long == 120
    assert cfg.cameras["living"].ping == "binary_sensor.ping_living"
    assert E.light_watched(cfg, "light.lampes_living")
    assert not E.light_watched(cfg, "light.garden_floodlight_timed")
    assert not E.light_watched(cfg, "light.christmas_tree")
    assert not E.light_watched(cfg, "switch.x")


@pytest.mark.parametrize("patch,match", [
    ({"garden": {"zone": "garage"}}, "garden.zone"),
    ({"garden": {"camera": "garden"}}, "garden: unknown key"),
    ({"garden": {"speaker": {"entity": "media_player.x"}}}, "garden: unknown key"),
    ({"garden": {"room": "garden"}}, "garden: unknown key"),
    ({"garden": {"zone": "garden", "level2_after": 300, "alarm_after": 120}}, "level2_after"),
])
def test_garden_tamper_config_errors(patch, match):
    raw = copy.deepcopy(RAW3)
    raw.update(patch)
    with pytest.raises(E.ConfigError, match=match):
        E.parse_config(raw)


def test_garden_ignored_when_disarmed(eng3):
    assert eng3.garden_human() == []


def test_garden_first_sight(eng3):
    arm(eng3)
    out = eng3.garden_human()
    assert kinds(out) == ["RecordEvent", "Notify", "LightOn", "StartTimer"]  # no speaker, no spots, no siren in RAW3
    assert out[0].event == {"kind": "garden", "milestone": "started", "level": 1, "room": "garden"}  # its zone
    assert E.StartTimer(E.T_GARDEN, 30) in out


RAWG = copy.deepcopy(RAW3)
RAWG["garden"].update({"warning_volume": 0.9, "spots": "light.spots", "siren_short": 10})
RAWG["zones"]["garden"]["sirens"] = ["media_player.garden_hp"]


@pytest.fixture
def engG(clk):
    return E.Engine(E.parse_config(RAWG), clock=clk)


def test_garden_first_sight_warns_and_lights_the_living(engG):
    arm(engG)
    out = engG.garden_human()
    assert E.LightOn("light.garden_floodlight_timed") in out and E.LightOn("light.spots") in out
    assert E.Say(E.GARDEN_SPEAKER, "Warning, the alarm is on.") in out and E.StartTimer(E.T_GARDEN_WARN, 15) in out
    assert E.GardenSiren(10) in out and not any(isinstance(c, E.CloseBlinds) for c in out)
    assert [s.entity for s in engG.cfg.speakers_of(E.GARDEN_SPEAKER)] == ["media_player.garden_hp"]
    assert engG.cfg.speakers_of(E.GARDEN_SPEAKER)[0].volume == 0.9
    assert E.GARDEN_SPEAKER not in engG.cfg.speakers  # never gets the intrusion messages


def test_garden_spots_only_when_away(engG):
    arm(engG, E.ARMED_NIGHT)
    assert E.LightOn("light.spots") not in engG.garden_human()


def test_garden_warning_repeats_until_nobody_for_2_min(engG, clk):
    arm(engG)
    engG.garden_human()
    clk.t += 15
    assert kinds(engG.timer_fired(E.T_GARDEN_WARN)) == ["Say", "StartTimer"]
    clk.t += 120  # nobody seen since the first sight
    assert engG.timer_fired(E.T_GARDEN_WARN) == []
    out = engG.garden_result(False)
    assert E.CancelTimer(E.T_GARDEN_WARN) in out and E.LightOff("light.spots", tamper=False) in out
    assert engG.garden_first is None


def test_garden_spots_stay_on_at_disarm(engG):
    arm(engG)
    engG.garden_human()
    out = engG.alarm_changed(E.ARMED_AWAY, E.DISARMED, {})
    assert E.CancelTimer(E.T_GARDEN_WARN) in out and not any(isinstance(c, E.LightOff) for c in out)


def test_garden_siren_is_muted(engG):
    arm(engG)
    run, muted = E.split_muted(engG.garden_human(), sounds_on=False)
    assert muted == [E.GardenSiren(10)] and E.LightOn("light.garden_floodlight_timed") in run
    assert any(isinstance(c, E.Say) for c in run)  # spoken messages are never muted


def garden_tick(eng, clk, seen, seconds=30):
    clk.t += seconds
    out = eng.timer_fired(E.T_GARDEN)
    return out + eng.garden_result(seen)


def test_garden_escalation_to_alarm(eng3, clk):
    arm(eng3)
    eng3.garden_human()
    out = []
    for _ in range(3):  # 90 s
        out += garden_tick(eng3, clk, True)
    assert E.GardenSiren(120) not in out
    out = garden_tick(eng3, clk, True)  # 120 s
    assert E.GardenSiren(120) in out
    assert not any(isinstance(c, E.Say) for c in out)  # away: no bedroom message
    out = []
    for _ in range(3):  # 210 s
        out += garden_tick(eng3, clk, True)
    assert not any(isinstance(c, E.TriggerAlarm) for c in out)
    out = garden_tick(eng3, clk, True)  # 240 s
    trig = [c for c in out if isinstance(c, E.TriggerAlarm)]
    assert len(trig) == 1 and "garden" in trig[0].reason


def test_garden_night_bedroom_message_at_2_min(eng3, clk):
    arm(eng3, E.ARMED_NIGHT)
    eng3.garden_human()
    out = []
    for _ in range(4):
        out += garden_tick(eng3, clk, True)
    says = [c for c in out if isinstance(c, E.Say)]
    assert says == [E.Say("bedroom", "Someone has been in the garden for two minutes.")]


def test_garden_watch_ends_after_2_min_without_anyone(eng3, clk):
    arm(eng3)
    eng3.garden_human()
    for _ in range(3):
        assert not any(isinstance(c, E.Notify) for c in garden_tick(eng3, clk, False))
    out = garden_tick(eng3, clk, False)  # 120 s without anyone
    assert kinds(out)[-1] == "Notify" and E.CancelTimer(E.T_GARDEN) in out
    assert eng3.garden_first is None
    # a new sighting starts from scratch
    assert E.StartTimer(E.T_GARDEN, 30) in eng3.garden_human()


def test_garden_gap_does_not_reset_escalation(eng3, clk):
    arm(eng3)
    eng3.garden_human()
    garden_tick(eng3, clk, False, 60)
    out = garden_tick(eng3, clk, True, 60)  # seen again at 120 s
    assert E.GardenSiren(120) in out


def test_garden_milestones(eng3, clk):
    arm(eng3)
    eng3.garden_human()
    clk.t += 120
    out = eng3.garden_human()
    assert E.RecordEvent({"kind": "garden", "milestone": "level2", "level": 2}) in out
    clk.t += 130
    out = eng3.garden_result(False)
    assert E.RecordEvent({"kind": "garden", "milestone": "ended", "level": 0}) in out
    eng3.garden_human()
    out = eng3.alarm_changed(E.ARMED_AWAY, E.DISARMED, {})  # a disarm closes the span itself: no milestone
    assert not any(isinstance(c, E.RecordEvent) for c in out)


def test_garden_watch_stops_on_disarm(eng3, clk):
    arm(eng3)
    eng3.garden_human()
    out = eng3.alarm_changed(E.ARMED_AWAY, E.DISARMED, {})
    assert E.CancelTimer(E.T_GARDEN) in out
    clk.t += 30
    assert eng3.timer_fired(E.T_GARDEN) == []


def test_garden_handed_over_at_backend_countdown(eng3):
    arm(eng3)
    eng3.garden_human()
    assert eng3.level() == 2
    out = pending(eng3, [MAIN])
    assert E.CancelTimer(E.T_GARDEN) in out and E.CancelTimer(E.T_GARDEN_WARN) in out
    assert eng3.garden_first is None and eng3.level() == 1
    assert not any(isinstance(c, E.LightOff) for c in out)  # spots left on: someone is coming in


def test_garden_handed_over_when_triggered(eng3):
    arm(eng3)
    eng3.garden_human()
    out = eng3.alarm_changed(E.ARMED_AWAY, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})  # no countdown (garden at 4 min)
    assert E.CancelTimer(E.T_GARDEN) in out and eng3.garden_first is None


# ======================================================================= tampering and lights

def test_camera_down_at_arming_alerts(eng3):
    eng3.camera_ping("living", False)
    out = arm(eng3)
    assert kinds(out) == ["RecordEvent", "Notify"] and "living" in out[1].message
    assert out[0].event["event"] == "cameras_unreachable_at_arming" and "living" in out[0].event["msg"]
    assert eng3.monitored == {"garden"}


def test_camera_lost_while_armed_notifies(eng3, clk):
    arm(eng3)
    out = eng3.camera_ping("living", False)
    assert out == [E.StartTimer(E.LOST_PREFIX + "living", 60)]
    clk.t += 60
    out = eng3.timer_fired(E.LOST_PREFIX + "living")
    assert kinds(out) == ["RecordEvent", "Notify"]  # armed, not triggered: alert only, never an alarm
    assert out[0].event == {"kind": "tamper", "event": "camera_lost", "room": "living", "alarm": E.ARMED_AWAY}
    assert not any(isinstance(c, E.TriggerAlarm) for c in out)


def test_camera_blip_is_ignored(eng3, clk):
    arm(eng3)
    eng3.camera_ping("living", False)
    out = eng3.camera_ping("living", True)
    assert out == [E.CancelTimer(E.LOST_PREFIX + "living")]
    clk.t += 60
    assert eng3.timer_fired(E.LOST_PREFIX + "living") == []


def test_camera_back_after_lost(eng3, clk):
    arm(eng3)
    eng3.camera_ping("living", False)
    clk.t += 60
    eng3.timer_fired(E.LOST_PREFIX + "living")
    out = eng3.camera_ping("living", True)
    assert kinds(out) == ["CancelTimer", "RecordEvent", "Notify"] and out[1].event["event"] == "camera_back"


def test_unmonitored_camera_loss_ignored(eng3):
    eng3.camera_ping("living", False)
    arm(eng3)
    eng3.camera_ping("living", True)  # comes back: now monitored
    assert "living" in eng3.monitored
    eng3.camera_ping("garden", False)
    assert eng3.monitored == {"living", "garden"}


def test_camera_lost_while_triggered_is_strong_sign(eng3, clk):
    trigger(eng3)
    clk.t += 299
    eng3.timer_fired(E.T_TICK)
    eng3.camera_ping("living", False)
    clk.t += 60
    eng3.timer_fired(E.LOST_PREFIX + "living")  # strong sign at 359 s
    clk.t += 541  # 900 s: 9 min after the sign
    assert E.SirensOff() not in eng3.timer_fired(E.T_TICK)
    clk.t += 60
    assert eng3.timer_fired(E.T_TICK)[0] == E.SirensOff()


def test_camera_loss_ignored_when_disarmed(eng3):
    assert eng3.camera_ping("living", False) == []


def test_siren_down_at_arming_alerts(eng3):
    eng3.siren_link("bedroom", False)
    out = arm(eng3)
    assert kinds(out) == ["RecordEvent", "Notify"] and "bedroom" in out[1].message
    assert out[0].event["event"] == "sirens_unreachable_at_arming" and out[0].event["sirens"] == ["bedroom"]
    assert out[0].event["rooms"] == ["bedroom"]  # their zones
    assert eng3.sirens_monitored == {"living"}


def test_siren_lost_while_armed_notifies(eng3, clk):
    arm(eng3)
    assert eng3.siren_link("living", False) == [E.StartTimer(E.SIREN_LOST_PREFIX + "living", 60)]
    clk.t += 60
    out = eng3.timer_fired(E.SIREN_LOST_PREFIX + "living")
    assert kinds(out) == ["RecordEvent", "Notify"] and "living" in out[1].title
    assert out[0].event == {"kind": "tamper", "event": "siren_lost", "siren": "living", "room": "living",  # its zone
                            "alarm": E.ARMED_AWAY}
    assert eng3.sirens_lost == {"living"} and eng3.snapshot()["sirens_lost"] == ["living"]
    back = eng3.siren_link("living", True)
    assert kinds(back) == ["CancelTimer", "RecordEvent", "Notify"] and eng3.sirens_lost == set()


def test_siren_blip_is_ignored(eng3, clk):
    arm(eng3)
    eng3.siren_link("living", False)
    assert eng3.siren_link("living", True) == [E.CancelTimer(E.SIREN_LOST_PREFIX + "living")]
    clk.t += 60
    assert eng3.timer_fired(E.SIREN_LOST_PREFIX + "living") == []


def test_siren_lost_while_triggered_is_strong_sign(eng3, clk):
    trigger(eng3)
    eng3.siren_link("bedroom", False)
    clk.t += 60
    eng3.timer_fired(E.SIREN_LOST_PREFIX + "bedroom")
    assert eng3.strong_until > clk.t


def test_siren_loss_ignored_when_disarmed_and_cleared_at_disarm(eng3, clk):
    assert eng3.siren_link("living", False) == []
    eng3.siren_link("living", True)
    arm(eng3)
    eng3.siren_link("living", False)
    clk.t += 60
    eng3.timer_fired(E.SIREN_LOST_PREFIX + "living")
    out = eng3.alarm_changed(E.ARMED_AWAY, E.DISARMED, {})
    assert E.CancelTimer(E.SIREN_LOST_PREFIX + "living") in out
    assert eng3.sirens_lost == set() and eng3.sirens_monitored == set()


def test_siren_monitored_again_on_resume(eng3):
    eng3.siren_link("bedroom", False)
    eng3.resume(E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})  # silently: the alert was given at the real arming
    assert eng3.sirens_monitored == {"living"}


def test_internet_lost_while_triggered(eng3, clk):
    trigger(eng3)
    assert eng3.internet(False) == [E.StartTimer(E.T_INTERNET, 60)]
    clk.t += 60
    out = eng3.timer_fired(E.T_INTERNET)
    assert kinds(out)[:2] == ["RecordEvent", "Notify"] and eng3.strong_until > clk.t
    assert out[0].event == {"kind": "tamper", "event": "internet_lost", "alarm": E.TRIGGERED}
    back = eng3.internet(True)
    assert back == [E.CancelTimer(E.T_INTERNET),
                    E.RecordEvent({"kind": "tamper", "event": "internet_back", "alarm": E.TRIGGERED})]
    assert back[1].event["event"] == "internet_back"  # RecordEvent compares equal whatever its event
    assert kinds(eng3.internet(False) + eng3.internet(True)) == ["StartTimer", "CancelTimer"]  # not reported: no journal


def test_internet_blip_ignored(eng3, clk):
    trigger(eng3)
    eng3.internet(False)
    assert eng3.internet(True) == [E.CancelTimer(E.T_INTERNET)]
    clk.t += 60
    assert eng3.timer_fired(E.T_INTERNET) == []


def test_internet_loss_armed_never_triggers(eng3, clk):
    arm(eng3)
    eng3.internet(False)
    clk.t += 60
    out = eng3.timer_fired(E.T_INTERNET)
    assert not any(isinstance(c, (E.TriggerAlarm, E.SirensOn)) for c in out)


def test_light_on_during_alarm(eng3, clk):
    trigger(eng3)
    out = eng3.light_switched_on("light.lampes_living")
    assert out[0] == E.LightOff("light.lampes_living")
    assert {c.speaker for c in out if isinstance(c, E.Say)} == {"living", "bedroom"}
    clk.t += 10
    out = eng3.light_switched_on("light.lampe_dome_bedroom")
    assert out == [E.LightOff("light.lampe_dome_bedroom")]  # message throttled


def test_light_on_ignored_cases(eng3):
    assert eng3.light_switched_on("light.lampes_living") == []  # not triggered
    trigger(eng3)
    assert eng3.light_switched_on("light.garden_floodlight_timed") == []
    assert eng3.light_switched_on("light.lampes_living", "automation.holiday_lights") == []


def test_light_on_at_night_ignored(eng3):
    trigger(eng3, E.ARMED_NIGHT)
    assert eng3.light_switched_on("light.lampes_living") == []


def test_light_on_restarts_sirens(eng3, clk):
    trigger(eng3)
    clk.t += 300
    eng3.timer_fired(E.T_TICK)
    out = eng3.light_switched_on("light.lampes_living")
    assert E.SirensOn(E.FULL_AWAY) in out


# ======================================================================= countdown notification

def test_countdown_notification_away(eng):
    arm(eng)
    n = pending(eng, [MAIN], delay=120)[0]
    assert n.title == "🚨 Alarm – countdown"
    assert n.message == "Front door open. Siren in 120 s unless disarmed."
    assert [a["action"] for a in n.data["actions"]] == [E.ACTION_DISARM]
    assert n.data["tag"] == E.COUNTDOWN_TAG and n.data["timeout"] == 120


def test_countdown_notification_night_has_leave_button(eng):
    arm(eng, E.ARMED_NIGHT)
    n = pending(eng, [MAIN], mode=E.ARMED_NIGHT)[0]
    assert [a["action"] for a in n.data["actions"]] == [E.ACTION_DISARM, E.ACTION_ARM_AWAY]


def test_countdown_notification_uses_friendly_names(eng):
    arm(eng)
    out = eng.alarm_changed(E.ARMED_AWAY, E.PENDING, {
        "arm_mode": E.ARMED_AWAY, "delay": 120, "open_sensors": {PRESENCE: "on"},
        "open_labels": {PRESENCE: "Living – Presence Living"}})
    assert out[0].message.startswith("Living – Presence Living open")


def test_no_countdown_notification_when_immediate(eng):
    arm(eng)
    out = eng.contact_changed(WINDOW, "off", "on")
    assert not any(isinstance(c, E.Notify) and c.data.get("tag") == E.COUNTDOWN_TAG for c in out)


def test_countdown_cleared_when_triggered(eng):
    arm(eng)
    pending(eng, [MAIN])
    out = eng.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})
    assert out[0] == E.ClearNotification(E.COUNTDOWN_TAG)


def test_plain_disarm_sends_no_notification(eng):
    arm(eng)
    out = eng.alarm_changed(E.ARMED_AWAY, E.DISARMED, {})
    assert not any(isinstance(c, E.Notify) for c in out)


def test_button_disarm(eng):
    arm(eng)
    pending(eng, [MAIN])
    assert eng.notification_action(E.ACTION_DISARM) == [E.Disarm()]


def test_button_disarm_when_already_disarmed(eng):
    eng.alarm_changed(None, E.DISARMED, {})
    assert eng.notification_action(E.ACTION_DISARM) == []


def test_button_leave(eng):
    arm(eng, E.ARMED_NIGHT)
    pending(eng, [MAIN], mode=E.ARMED_NIGHT)
    assert eng.notification_action(E.ACTION_ARM_AWAY) == [E.ArmAway()]


def test_unknown_button(eng):
    assert eng.notification_action("SOMETHING_ELSE") == []


# ======================================================================= person check

RAWA = copy.deepcopy(RAW3)
for room in ("living", "bedroom", "garden"):
    RAWA["zones"][room]["sensors"] = [{"entity": f"binary_sensor.{room}_person", "kind": "person", "check": True}]
    RAWA["zones"][room]["camera"]["hd"] = f"camera.{room}_hd"
RAWA["gemini"]["fast"] = ["lite", "flash"]


@pytest.fixture
def engA(clk):
    return E.Engine(E.parse_config(RAWA), clock=clk)


V_HUMAN = E.Verdict(True, 0.9, False, "un homme en noir", "lite")
V_NOBODY = E.Verdict(False, 0.0, True, "un chat", "lite")


def test_pc_config():
    cfg = E.parse_config(RAWA)
    assert cfg.checked("living") and cfg.check_sensors()["binary_sensor.living_person"].kind == "person"
    assert cfg.cameras["living"].hd == "camera.living_hd"
    assert cfg.vision.fast == ("lite", "flash") and cfg.person_check.frames == 4 and cfg.person_check.lock == 45
    assert "{frames}" in cfg.prompts.person


@pytest.mark.parametrize("sensor,match", [
    ({"entity": "light.x"}, "not a binary_sensor"),
    ({"entity": "binary_sensor.x", "kind": "radar"}, "kind: one of person, motion"),
    ({"entity": "binary_sensor.x", "trigger": True}, "sensors\\[0\\]: unknown key"),
])
def test_sensor_config_errors(sensor, match):
    raw = copy.deepcopy(RAWA)
    raw["zones"]["living"]["sensors"] = [sensor]
    with pytest.raises(E.ConfigError, match=match):
        E.parse_config(raw)


def test_sensor_check_needs_a_camera_and_camera_person_is_gone():
    raw = copy.deepcopy(RAWA)
    raw["zones"]["kitchen"]["sensors"] = [{"entity": "binary_sensor.kitchen_pir", "check": True}]
    with pytest.raises(E.ConfigError, match="check needs the zone's camera"):
        E.parse_config(raw)
    raw["zones"]["kitchen"]["sensors"] = [{"entity": "binary_sensor.kitchen_pir"}]  # a trace: fine
    assert not E.parse_config(raw).checked("kitchen")
    raw["zones"]["living"]["camera"]["person"] = "binary_sensor.x"
    with pytest.raises(E.ConfigError, match="camera: unknown key"):
        E.parse_config(raw)


def test_person_check_carries_its_sensor(clk):  # the history entry names the sensor that started it
    raw = copy.deepcopy(RAWA)
    raw["zones"]["living"]["sensors"] = [{"entity": "binary_sensor.living_pir", "check": True}]
    e = E.Engine(E.parse_config(raw), clock=clk)
    e.alarm_changed(None, E.DISARMED, {})
    arm(e)
    assert e.person_detected("living", "motion", "llm", "binary_sensor.living_pir") == [
        E.PersonCheck("living", "llm", "binary_sensor.living_pir")]


def test_motion_sensor_with_check(clk):
    raw = copy.deepcopy(RAWA)
    raw["zones"]["living"]["sensors"] = [{"entity": "binary_sensor.living_pir", "check": True}]  # kind: motion
    e = E.Engine(E.parse_config(raw), clock=clk)
    e.alarm_changed(None, E.DISARMED, {})
    assert e.person_detected("living", "motion") == []  # disarmed: nothing
    arm(e)
    assert e.person_detected("living", "motion") == [E.PersonCheck("living", "llm")]  # away: checked, like a person
    pending(e, [MAIN])
    clk.t += 60
    assert e.person_detected("living", "motion") == [E.PersonCheck("living", "llm")]  # countdown: checked, not trusted
    assert e.person_detected("living", "motion") == [E.PersonCheck("living", "evidence")]  # one per lock
    assert e.person_detected("living", "person") == [E.PersonCheck("living", "trusted")]


def test_pc_config_requires_models():
    raw = copy.deepcopy(RAWA)
    del raw["gemini"]["fast"]
    with pytest.raises(E.ConfigError, match="gemini.fast"):
        E.parse_config(raw)


def test_openai_compatible_vision_model():
    raw = copy.deepcopy(RAWA)
    g = raw.pop("gemini")
    raw["openai"] = {"url": "http://localhost:11434/v1/", "fast": g["fast"], "strong": "qwen3-vl"}
    cfg = E.parse_config(raw)
    assert cfg.llm and cfg.vision == E.Vision(provider="openai", api_key="", url="http://localhost:11434/v1",
                                              fast=tuple(g["fast"]), strong=("qwen3-vl",))
    raw["openai"] = {"api_key": "sk", "fast": ["a"], "strong": ["b"]}
    assert E.parse_config(raw).vision.url == "https://api.openai.com/v1"
    del raw["openai"]["fast"]
    with pytest.raises(E.ConfigError, match="openai.fast"):
        E.parse_config(raw)


def test_gemini_without_a_key_is_no_vision_model():
    raw = copy.deepcopy(RAWA)
    raw["gemini"]["api_key"] = ""
    with pytest.raises(E.ConfigError, match="needs a vision model"):
        E.parse_config(raw)


def test_frames_phrase():
    assert E.frames_phrase(4, True).startswith("4 low-resolution frame(s)")
    assert "high-resolution" in E.frames_phrase(4, True)
    assert "high-resolution" not in E.frames_phrase(4, False)
    assert E.frames_phrase(0, True) == "one high-resolution frame from the camera"


def test_verdict_from_dict():
    v = E.Verdict.from_dict({"human_detected": True, "human_confidence": 0.8, "pet_detected": False,
                             "description": "x"}, "m")
    assert v == E.Verdict(True, 0.8, False, "x", "m")
    assert E.Verdict.from_dict({"human_detected": False, "human_confidence": "?"}, "m").confidence == 0.0
    assert E.Verdict.from_dict({}, "m") is None
    assert E.Verdict.from_dict(None, "m") is None


def test_night_countdown_has_leave_button(eng3, clk):
    arm(eng3, E.ARMED_NIGHT)
    out = pending(eng3, [MAIN], E.ARMED_NIGHT)
    n = next(c for c in out if isinstance(c, E.Notify))
    assert n.data["tag"] == E.COUNTDOWN_TAG
    assert [a["action"] for a in n.data["actions"]] == [E.ACTION_DISARM, E.ACTION_ARM_AWAY]


def test_pc_ignored_when_disarmed(engA):
    assert engA.person_detected("living") == []


def test_pc_away_runs_llm_then_locks(engA, clk):
    arm(engA)
    assert engA.person_detected("living") == [E.PersonCheck("living", "llm")]
    clk.t += 10
    assert engA.person_detected("living") == [E.PersonCheck("living", "evidence")]
    assert engA.person_detected("bedroom") == [E.PersonCheck("bedroom", "llm")]  # per room
    clk.t += 40
    assert engA.person_detected("living") == [E.PersonCheck("living", "llm")]


def test_pc_night_only_garden(engA):
    arm(engA, E.ARMED_NIGHT)
    assert engA.person_detected("living") == []
    assert engA.person_detected("garden") == [E.LightOn("light.garden_floodlight_timed"), E.PersonCheck("garden", "llm")]


def test_pc_garden_floodlight_at_any_detection_while_armed(engA):
    assert engA.person_detected("garden") == []  # disarmed: nothing
    arm(engA)
    pending(engA, [MAIN])
    assert engA.person_detected("garden")[0] == E.LightOn("light.garden_floodlight_timed")


def test_pc_trusted_when_pending_or_triggered(engA):
    arm(engA)
    pending(engA, [MAIN])
    assert engA.person_detected("living") == [E.PersonCheck("living", "trusted")]


def test_pc_garden_watch_makes_garden_evidence_only(engA):
    arm(engA)
    engA.garden_human()
    assert engA.person_detected("garden") == [E.LightOn("light.garden_floodlight_timed"),
                                              E.PersonCheck("garden", "evidence")]


def test_pc_unknown_room(engA):
    arm(engA)
    assert engA.person_detected("garage") == []


def test_pc_confirmed_away(engA):
    arm(engA)
    out = engA.person_result("living", "llm", V_HUMAN, 5, "/media/x.jpg", first=V_HUMAN)
    assert out[0] == E.Presence("living") and out[0].reason.startswith("LLM check (lite → lite, ")
    note = next(c for c in out if isinstance(c, E.Notify) and c.data.get("image"))
    assert note.data["image"] == "/media/x.jpg" and "lite → lite" in note.message
    assert engA.state == E.PENDING  # the presence is an alarm sensor when away


def test_pc_low_confidence_not_confirmed(engA):
    arm(engA)
    assert engA.person_result("living", "llm", E.Verdict(True, 0.4, model="m"), 5) == []


def test_pc_negative(engA):
    arm(engA)
    assert engA.person_result("living", "llm", V_NOBODY, 5) == []


def test_pc_llm_failed_notifies_without_a_backend(engA):
    arm(engA)
    out = engA.person_result("living", "llm", None, 4, "/media/x.jpg")
    assert kinds(out) == ["Notify"] and "LLM unavailable" in out[0].title


def test_pc_no_images(engA):
    arm(engA)
    out = engA.person_result("living", "llm", None, 0)
    assert kinds(out) == ["Notify"] and "no image" in out[0].title


def test_pc_confirmed_after_countdown_started_no_duplicate(engA):
    arm(engA)
    pending(engA, [MAIN])
    out = engA.person_result("living", "llm", V_HUMAN, 5)
    assert not any(isinstance(c, (E.Presence, E.Notify)) for c in out)


def test_pc_confirmed_while_triggered_is_sign(engA, clk):
    trigger(engA)
    clk.t += 300
    engA.timer_fired(E.T_TICK)  # sirens stopped
    out = engA.person_result("living", "llm", V_HUMAN, 5)
    assert E.SirensOn(E.FULL_AWAY) in out


def test_pc_garden_confirmed_starts_watch(engA):
    arm(engA, E.ARMED_NIGHT)
    out = engA.person_result("garden", "llm", V_HUMAN, 5)
    assert engA.garden_first is not None and not any(isinstance(c, E.Presence) for c in out)


def test_pc_trusted_presence_and_throttled_notify(engA, clk):
    arm(engA)
    pending(engA, [MAIN])
    out = engA.person_result("living", "trusted", None, 1, "/media/y.jpg")
    assert kinds(out) == ["Presence", "Notify"]
    assert "own person detection" in out[0].reason and "pending" in out[0].reason
    clk.t += 300
    assert kinds(engA.person_result("living", "trusted", None, 1)) == ["Presence"]  # once per room and incident
    assert kinds(engA.person_result("bedroom", "trusted", None, 1)) == ["Presence", "Notify"]
    engA.alarm_changed(E.PENDING, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    pending(engA, [MAIN])  # a new incident: notified again
    assert kinds(engA.person_result("living", "trusted", None, 1)) == ["Presence", "Notify"]


def test_pc_trusted_throttle_without_summaries_restarts_each_incident(clk):
    raw = copy.deepcopy(RAWA)
    raw["summary"] = {"every": 0}
    eng = E.Engine(E.parse_config(raw), clock=clk)
    arm(eng)
    pending(eng, [MAIN])
    assert kinds(eng.person_result("living", "trusted", None, 1)) == ["Presence", "Notify"]
    clk.t += 30
    assert kinds(eng.person_result("living", "trusted", None, 1)) == ["Presence"]  # throttled
    eng.alarm_changed(E.PENDING, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    clk.t += 30
    pending(eng, [MAIN])  # a new incident within trusted_notify_every: notified again
    assert kinds(eng.person_result("living", "trusted", None, 1)) == ["Presence", "Notify"]


def test_pc_trusted_garden_counts_like_the_house(engA, clk):
    # The garden is closed: once the countdown or the alarm runs, a person there is notified like
    # a room (once per incident), without a presence pulse (no presence sensor).
    arm(engA)
    pending(engA, [MAIN])
    out = engA.person_result("garden", "trusted", None, 1, "/media/g.jpg")
    assert kinds(out) == ["Notify"] and "garden" in out[0].title and out[0].data["image"] == "/media/g.jpg"
    assert engA.person_result("garden", "trusted", None, 1) == []  # once per incident
    engA.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})
    clk.t += 300
    engA.timer_fired(E.T_TICK)  # sirens off
    out = engA.person_result("garden", "trusted", None, 1)
    assert E.SirensOn(E.FULL_AWAY) in out and not any(isinstance(c, E.Presence) for c in out)


def test_pc_evidence_result_nothing(engA):
    arm(engA)
    assert engA.person_result("living", "evidence", None, 4) == []


def test_pc_escalation_rule(engA):
    assert engA.should_escalate(V_HUMAN)
    assert engA.should_escalate(E.Verdict(False, 0.3))
    assert not engA.should_escalate(E.Verdict(False, 0.2))


# ======================================================================= capture, arming and privacy

RAWE = copy.deepcopy(RAWA)
RAWE.update(yaml.safe_load("""
arming:
  residents: [person.me]
  leave_after: 60
night:
  zone: bedroom
  at: "22:00"
  wake_at: "7:00"
"""))
RAWE["zones"]["living"]["camera"]["capture"] = True
RAWE["zones"]["living"]["camera"]["privacy"] = {"switch": "switch.living_privacy", "preset_select": "select.living_preset",
                                       "private_preset": "Private"}
RAWE["zones"]["bedroom"]["camera"]["privacy"] = {"switch": "switch.bedroom_privacy", "preset_select": "select.bedroom_preset",
                                         "normal_when": "away"}


@pytest.fixture
def engE(clk):
    e = E.Engine(E.parse_config(RAWE), clock=clk)
    e.alarm_changed(None, E.DISARMED, {})
    e.person_changed("home")
    return e


def test_be_config():
    cfg = E.parse_config(RAWE)
    assert cfg.capture.rooms == ("living",) and cfg.capture.every == 10 and cfg.capture.hd_every == 20  # the defaults
    assert cfg.night.at == "22:00" and cfg.night.wake_at == "07:00" and cfg.arming.residents == ("person.me",)
    priv = {p.key: p for p in cfg.privacy}
    assert priv["bedroom"] == E.PrivacyCam("bedroom", "switch.bedroom_privacy", "select.bedroom_preset",
                                           None, "Normal", "away")
    assert priv["living"].private_preset == "Private" and priv["living"].normal_when == "armed"


def test_panel_timeline_hours():
    assert E.parse_config(RAWE).panel.timeline_hours == 3  # default
    raw = copy.deepcopy(RAWE)
    raw["panel"] = {"timeline_hours": 1.5}
    assert E.parse_config(raw).panel.timeline_hours == 1.5


def test_panel_on_save_and_google_are_optional():
    cfg = E.parse_config(RAWE)
    assert cfg.panel.on_save == "" and cfg.google_pin_secret == ""  # neither unless configured
    raw = copy.deepcopy(RAWE)
    raw["panel"] = {"on_save": "script.example_on_save"}
    raw["google_assistant"] = None  # the section alone: the default secret
    cfg = E.parse_config(raw)
    assert cfg.panel.on_save == "script.example_on_save" and cfg.google_pin_secret == "google_alarm_pin"
    raw["google_assistant"] = {"pin_secret": "my_pin"}
    assert E.parse_config(raw).google_pin_secret == "my_pin"
    for bad, match in (({"pin_secret": "a b"}, "pin_secret"), ({"pin": "x"}, "unknown key"), ("yes", "google_assistant")):
        raw["google_assistant"] = bad
        with pytest.raises(E.ConfigError, match=match):
            E.parse_config(raw)


@pytest.mark.parametrize("panel,match", [
    ({"on_save": "git snapshot"}, "panel.on_save"),
    ({"timeline_hours": 0}, "panel.timeline_hours: must be > 0 and <= 48"),
    ({"timeline_hours": 100}, "panel.timeline_hours: must be > 0 and <= 48"),
    ({"timeline_hours": "lots"}, "panel.timeline_hours: expected a number"),
    ({"hours": 3}, "panel: unknown key"),
])
def test_panel_config_errors(panel, match):
    raw = copy.deepcopy(RAWE)
    raw["panel"] = panel
    with pytest.raises(E.ConfigError, match=match):
        E.parse_config(raw)


@pytest.mark.parametrize("patch,match", [
    ({"night": {"zone": "bedroom", "at": "25:00"}}, "HH:MM"),
    ({"arming": {"residents": ["person.a", "light.x"]}}, "not a person"),
    ({"arming": {"residents": ["person.a"], "person": "person.a"}}, "unknown"),
    ({"arming": {"residents": "person.a"}}, "list"),
    ({"visitors": {"devices": {"light.x": "X"}}}, "not a person"),
    ({"visitors": {"devices": {}, "grace": 5}}, "unknown key"),
    ({"arming": {"night_at": "22:00"}}, "arming: unknown key"),
    ({"privacy": {"cameras": {}}}, "vigie.yaml: unknown key"),
    ({"zones": {"x": {"camera": {"image": "camera.x", "privacy": {"switch": "light.x"}}}}}, "not a switch"),
    ({"zones": {"x": {"camera": {"image": "camera.x", "privacy": {"switch": "switch.x", "normal_when": "never"}}}}}, "normal_when"),
    ({"zones": {"x": {"camera": {"image": "camera.x", "privacy": {"switch": "switch.x", "preset": "P"}}}}}, "privacy: unknown key"),
])
def test_be_config_errors(patch, match):
    raw = copy.deepcopy(RAWE)
    raw.update(patch)
    with pytest.raises(E.ConfigError, match=match):
        E.parse_config(raw)


def test_capture_starts_at_the_countdown_and_becomes_the_incident(engE, clk):
    arm(engE, E.ARMED_AWAY)
    out = pending(engE, [MAIN])
    assert isinstance(out[0], E.StartCapture)  # the cameras first
    folder = out[0].folder
    assert engE.capture == folder and folder.startswith("incident_")
    clk.t += 30
    out = engE.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})
    assert engE.incident == folder  # one folder for the countdown and the alarm
    assert not any(isinstance(c, E.StartCapture) for c in out)  # already running
    assert engE.snapshot()["capture"] == folder
    out = engE.alarm_changed(E.TRIGGERED, E.DISARMED, {"arm_mode": E.ARMED_AWAY})
    assert E.StopCapture() in out and engE.capture is None


def test_capture_starts_with_an_immediate_alarm(engE):
    arm(engE, E.ARMED_AWAY)
    out = engE.contact_changed(WINDOW, "off", "on")
    capture = next(c for c in out if isinstance(c, E.StartCapture))
    assert engE.state == E.TRIGGERED and engE.incident == capture.folder == engE.capture


def test_capture_starts_with_a_trigger_without_countdown(engE):
    arm(engE, E.ARMED_AWAY)
    out = engE.alarm_changed(E.ARMED_AWAY, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})
    starts = [c for c in out if isinstance(c, E.StartCapture)]
    assert len(starts) == 1 and starts[0].folder == engE.incident
    assert out.index(starts[0]) < out.index(E.SirensOn(E.FULL_AWAY))  # cameras before sirens


def test_capture_stops_when_the_countdown_is_disarmed_or_over(engE):
    arm(engE, E.ARMED_AWAY)
    pending(engE, [MAIN])
    assert E.StopCapture() in engE.alarm_changed(E.PENDING, E.DISARMED, {"arm_mode": E.ARMED_AWAY})
    arm(engE, E.ARMED_AWAY)
    pending(engE, [MAIN])
    engE.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})
    out = engE.alarm_changed(E.TRIGGERED, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    assert out.count(E.StopCapture()) == 1 and engE.capture is None


def test_countdown_captures_into_the_incident(engE):
    arm(engE, E.ARMED_AWAY)
    out = engE.contact_changed(MAIN, "off", "on")
    folder = next(c for c in out if isinstance(c, E.StartCapture)).folder
    engE.timer_fired(E.T_ENTRY)
    assert engE.state == E.TRIGGERED and engE.incident == folder == engE.capture


def test_no_capture_without_captured_cameras(eng2):
    out = trigger(eng2)
    assert not any(isinstance(c, (E.StartCapture, E.StopCapture)) for c in out) and eng2.capture is None


def test_resume_during_countdown_starts_a_capture(clk):
    new = E.Engine(E.parse_config(RAWE), clock=clk)
    out = new.resume(E.PENDING, {"arm_mode": E.ARMED_AWAY})
    assert [type(c) for c in out] == [E.StartCapture] and new.snapshot()["countdown"] == "entry"  # no summaries before the trigger


def test_leaving_arms_away_after_delay(engE, clk):
    assert engE.person_changed("not_home") == [E.StartTimer(E.T_LEAVE, 60)]
    assert engE.timer_fired(E.T_LEAVE) == [E.ArmAway(notify=False)]


def test_leaving_to_a_zone_also_arms(engE):
    engE.person_changed("Work")
    assert engE.timer_fired(E.T_LEAVE) == [E.ArmAway(notify=False)]


def test_quick_return_cancels_leave(engE):
    engE.person_changed("not_home")
    out = engE.person_changed("home")
    assert E.CancelTimer(E.T_LEAVE) in out
    assert engE.timer_fired(E.T_LEAVE) == []


def test_tracker_glitch_ignored(engE):
    assert engE.person_changed("unavailable") == []
    assert engE.person_changed("home") == []  # was home, still home


def test_leaving_from_night_mode_switches_to_away(engE):
    arm(engE, E.ARMED_NIGHT)
    engE.person_changed("not_home")
    assert engE.timer_fired(E.T_LEAVE) == [E.ArmAway(notify=False)]


def test_leaving_during_night_countdown(engE):
    arm(engE, E.ARMED_NIGHT)
    pending(engE, [MAIN], mode=E.ARMED_NIGHT)
    engE.person_changed("not_home")
    assert engE.timer_fired(E.T_LEAVE) == [E.ArmAway(notify=False)]


def test_leaving_when_already_away_does_nothing(engE):
    arm(engE, E.ARMED_AWAY)
    engE.person_changed("not_home")
    assert engE.timer_fired(E.T_LEAVE) == []


def test_arrival_disarms_any_armed_state(engE):
    arm(engE, E.ARMED_AWAY)
    engE.person_changed("not_home")
    pending(engE, [MAIN])
    out = engE.person_changed("home")
    assert E.Disarm() in out


def test_arrival_when_disarmed(engE):
    engE.person_changed("not_home")
    assert E.Disarm() not in engE.person_changed("home")


def test_night_time_arms_home_only_if_home_and_disarmed(engE):
    assert engE.night_time() == [E.ArmNight()]
    engE.person_changed("not_home")
    assert engE.night_time() == []


def test_wake_time_disarms_night_mode_only(engE):
    assert engE.wake_time() == []
    arm(engE, E.ARMED_NIGHT)
    assert engE.wake_time() == [E.Disarm()]
    arm(engE, E.ARMED_AWAY)
    assert engE.wake_time() == []


def test_privacy_off_when_arming_away(engE):
    engE.alarm_changed(E.DISARMED, E.ARMING, {"arm_mode": E.ARMED_AWAY})
    out = engE.alarm_changed(E.ARMING, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    assert E.Privacy(on=False, away=True) in out


def test_privacy_off_when_arming_night(engE):
    out = engE.alarm_changed(E.DISARMED, E.ARMED_NIGHT, {"arm_mode": E.ARMED_NIGHT})
    assert E.Privacy(on=False, away=False) in out


def test_privacy_on_when_disarmed(engE):
    arm(engE)
    out = engE.alarm_changed(E.ARMED_AWAY, E.DISARMED, {})
    assert out[-1] == E.Privacy(on=True)


def test_no_privacy_change_back_from_pending(engE):
    arm(engE)
    pending(engE, [PRESENCE])
    out = engE.alarm_changed(E.PENDING, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    assert not any(isinstance(c, E.Privacy) for c in out)


# ======================================================================= introspection

def test_levels(engE, clk):
    assert engE.level() == 0
    arm(engE)
    assert engE.level() == 0
    pending(engE, [MAIN])
    assert engE.level() == 1  # countdown
    engE.garden_human()  # ignored while pending
    engE.alarm_changed(E.PENDING, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    engE.garden_human()
    assert engE.level() == 2  # garden watch
    pending(engE, [MAIN])
    assert engE.level() == 1  # the entry countdown ends the garden watch (its timers only run while armed)
    engE.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})
    assert engE.level() == 3


def test_snapshot(engE, clk):
    import json
    trigger(engE)
    snap = engE.snapshot()
    json.dumps(snap)  # JSON-friendly
    assert snap["level"] == 3 and snap["sirens_on"] and snap["incident"].startswith("incident_")
    assert snap["sustain_until"] == clk.t + 300
    engE.sign("x", strong=True)
    assert engE.snapshot()["sustain_until"] == clk.t + 600


# ======================================================================= sirens, validation, restarts

def test_sirens_for_groups():
    cfg = E.parse_config(RAW2)
    assert cfg.sirens_for(E.FULL_AWAY) == (["living", "bedroom"], ["media_player.living_cam", "media_player.bedroom_cam"])
    sirens_a, cams = cfg.sirens_for(E.FULL_NIGHT)
    assert sirens_a == ["living"] and cams == ["media_player.living_cam"]  # the zones with night: full: no bedroom, no outdoor
    assert cfg.sirens["bedroom"].zone == "bedroom" and cfg.entry_sirens() == ["living"]


def test_zone_sirens_and_speakers_are_lists():
    raw = copy.deepcopy(RAW2)
    raw["zones"]["living"]["sirens"].append({"entity": "switch.siren_3_alarm"})
    raw["zones"]["living"]["speakers"].append({"entity": "media_player.living_2", "volume": 0.3})
    cfg = E.parse_config(raw)
    assert list(cfg.sirens) == ["living", "living_2", "bedroom"] and cfg.sirens["living_2"].zone == "living"
    assert cfg.entry_sirens() == ["living", "living_2"]
    assert [s.entity for s in cfg.speakers_of("living")] == ["media_player.living", "media_player.living_2"]
    assert cfg.sirens_for(E.FULL_NIGHT)[0] == ["living", "living_2"]
    assert E.siren_rooms(cfg, E.FULL_NIGHT) == ["living"] and E.siren_rooms(cfg, E.FULL_AWAY) == ["living", "bedroom"]
    e = E.Engine(cfg)
    arm(e)
    out = pending(e, [MAIN])
    assert E.Say("living", cfg.message("welcome")) in out and E.Chime("living") in out and E.Chime("living_2") in out


def test_zone_without_camera():
    cfg = E.parse_config(RAW2)
    assert "kitchen" in cfg.zones and "kitchen" not in cfg.cameras
    assert cfg.contact_rooms[WINDOW] == "kitchen" and cfg.zones["kitchen"].camera is None
    assert cfg.zone_of_area("kitchen") == "kitchen" and cfg.zone_of_area("garage") is None


def test_camera_sound():
    cs = E.parse_config(RAW2).sounds.alarm.speaker
    assert cs == {"loud": "/vigie_static/sounds/alarm_loud.wav", "quiet": "/vigie_static/sounds/alarm_quiet.wav", "length": 300}
    raw = copy.deepcopy(RAW2)
    raw["sounds"] = {"alarm": {"speaker": {"quiet": "/local/x.wav", "length": 600}}}
    cs = E.parse_config(raw).sounds.alarm.speaker
    assert cs["quiet"] == "/local/x.wav" and cs["loud"] == "/vigie_static/sounds/alarm_loud.wav" and cs["length"] == 600
    raw["night"] = {**(raw.get("night") or {}), "sirens_for": 400}  # no refresh at night: the file must last
    raw["sounds"] = {"alarm": {"zigbee": {"duration": 600}, "speaker": {"length": 300}}}
    with pytest.raises(E.ConfigError, match="speaker.length"):
        E.parse_config(raw)


def test_ha_siren_domain_and_chime_by_kind():
    raw = copy.deepcopy(RAW2)
    raw["zones"]["living"]["sirens"].append("siren.living_extra")
    raw["sounds"] = {"alarm": {"siren": {"tone": "fire", "volume_level": 0.8, "duration": 300}},
                     "chime": {"siren": {"tone": "doorbell", "duration": 1}}}
    cfg = E.parse_config(raw)
    assert cfg.sirens["living_2"].kind == "siren" and cfg.sirens["living"].kind == "zigbee"
    assert cfg.sounds.alarm.siren == {"tone": "fire", "volume_level": 0.8, "duration": 300}
    assert cfg.entry_sirens() == ["living", "living_2"]  # both kinds chime
    raw["sounds"]["chime"] = {"zigbee": None}  # nothing chimes
    assert E.parse_config(raw).entry_sirens() == []
    raw["sounds"] = {}  # the defaults: a siren.* turned on plainly, no chime from it
    cfg = E.parse_config(raw)
    assert cfg.sounds.alarm.siren == {} and cfg.entry_sirens() == ["living"]
    assert cfg.sirens_for(E.FULL_AWAY)[0] == ["living", "living_2", "bedroom"]


def test_messages_override_ok():
    raw = copy.deepcopy(RAW2)
    raw["messages"] = {"night_door": "Heads up: {label}."}
    assert E.parse_config(raw).message("night_door", label="Window") == "Heads up: Window."


def test_human_seen_ignores_other_incident(eng2, clk):
    trigger(eng2)
    assert eng2.human_seen(["living"], "x", incident="test_20261124_220000") == []
    assert eng2.human_seen(["living"], "x", incident="incident_old") == []
    assert kinds(eng2.human_seen(["living"], "x", incident=eng2.incident)) == ["Notify"]


def test_room_check_prompt():
    two = E.room_check_prompt("living", 31.4, before_alarm=True)
    assert '"living"' in two and "about 31 seconds earlier, before the alarm went off" in two
    assert "blinds or shutters closing" in two and "garden" not in two
    assert "180 seconds" not in E.room_check_prompt("living", 180) and "3 minutes" in E.room_check_prompt("living", 180)
    one = E.room_check_prompt("garden", None, garden=True, situation=E.GARDEN_WATCH)
    assert "one image, the latest" in one and "behind a tree" in one and "someone was just seen" in one
    assert set(E.ROOM_CHECK_SCHEMA["required"]) == {"human_detected", "human_confidence", "pet_detected",
                                                     "burglary_signs", "changes", "description"}


def test_unchecked_camera_not_in_checks(clk):
    raw = copy.deepcopy(RAW2)
    raw["zones"]["garden"]["check"] = False
    eng = E.Engine(E.parse_config(raw), clock=clk)
    check = [c for c in trigger(eng) if isinstance(c, E.CheckCameras)][0]
    assert "garden" not in check.rooms and "living" in check.rooms


def test_room_check_note():
    p = E.room_check_prompt("doorbell", 30, note="Sees the street.")
    assert 'camera "doorbell" of a house whose alarm is going off. About this camera: Sees the street. You are given' in p
    assert "About this camera" not in E.room_check_prompt("living", 30)


def test_room_check_parse():
    r = E.RoomCheck.from_dict({"human_detected": True, "human_confidence": "0.9", "pet_detected": True,
                               "burglary_signs": True, "changes": "tiroir ouvert", "description": "un homme"}, "m")
    assert r == E.RoomCheck(True, 0.9, True, "tiroir ouvert", "un homme", "m", True)
    assert E.RoomCheck.from_dict({"human_detected": False, "human_confidence": None}, "m") == E.RoomCheck(model="m")
    assert E.RoomCheck.from_dict({"description": "no verdict"}, "m") is None
    assert E.RoomCheck.from_dict("garbage", "m") is None


def test_changes_seen_notifies_but_never_sustains(eng2, clk):
    assert eng2.changes_seen({"living": "x"}) == []  # no incident
    trigger(eng2)
    clk.t += 300
    eng2.timer_fired(E.T_TICK)  # sirens off
    out = eng2.changes_seen({"living": "drawer open"}, eng2.incident)
    assert kinds(out) == ["Notify"] and "living: drawer open" in out[0].message and not eng2.sirens_on
    assert eng2.changes_seen({"living": "x"}, eng2.incident) == []  # throttled
    clk.t += 120
    assert eng2.changes_seen({"living": "x"}, "test_20261125_100000") == []  # another check's result
    assert kinds(eng2.changes_seen({"living": "x"}, eng2.incident)) == ["Notify"]


def test_resume_away_turns_lights_off(eng2, clk):
    eng2.saved_incident = None
    assert E.AllLightsOff() in eng2.resume(E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})


def test_restart_while_armed_monitors_cameras(eng3, clk):
    eng3.cam_up["living"] = True
    eng3.resume(E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})  # what Vigie.start() does
    assert "living" in eng3.monitored and eng3.state == E.ARMED_AWAY
    assert eng3.camera_ping("living", False) == [E.StartTimer(E.LOST_PREFIX + "living", 60)]
    clk.t += 60
    assert kinds(eng3.timer_fired(E.LOST_PREFIX + "living")) == ["RecordEvent", "Notify"]


def test_backend_unavailable_roundtrip_is_silent(eng3):
    arm(eng3, bypassed=[WINDOW])
    assert eng3.alarm_changed(E.ARMED_AWAY, "unavailable", {}) == []
    assert eng3.state == E.ARMED_AWAY  # last real state kept
    out = eng3.alarm_changed("unavailable", E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY, "bypassed_sensors": [WINDOW]})
    assert out == []  # no second bypass notification, no camera alert
    assert eng3.monitored


def test_backend_appearing_after_vigie_is_silent(eng3):
    out = eng3.alarm_changed(None, E.ARMED_NIGHT, {"arm_mode": E.ARMED_NIGHT, "bypassed_sensors": [WINDOW]})
    assert out == [] and eng3.state == E.ARMED_NIGHT and eng3.bypassed == [WINDOW]


@pytest.mark.parametrize("patch,match", [
    ({"garden": {"zone": "garden", "siren_short": [5]}}, "garden.siren_short"),
    ({"garden": {"zone": "garden", "siren_long": [11, 30]}}, "garden.siren_long"),
    ({"person_check": {"confirm_threshold": 0.2, "escalate_threshold": 0.3}}, "escalate_threshold"),
    ({"capture": {"clip": 30}}, "capture: unknown key"),
    ({"triggered": {"check_backoff": ["often"]}}, r"check_backoff\[0\]: expected a number"),
])
def test_more_config_errors(patch, match):
    raw = copy.deepcopy(RAW3)
    for k, v in patch.items():
        raw[k] = {**(raw.get(k) or {}), **v}
    with pytest.raises(E.ConfigError, match=match):
        E.parse_config(raw)


# ---- resuming an incident after a restart

def _restarted(clk, raw=None):
    return E.Engine(E.parse_config(raw or RAW2), clock=clk)


def test_resume_saved_incident_keeps_id_and_sirens(eng2, clk):
    trigger(eng2)
    saved = eng2.incident_state()
    clk.t += 60
    new = _restarted(clk)
    out = new.resume(E.TRIGGERED, {"arm_mode": E.ARMED_AWAY}, saved)
    assert new.incident == saved["id"]
    assert kinds(out)[0] == "Notify" and E.SirensOn(E.FULL_AWAY) in out
    assert any(isinstance(c, E.CheckCameras) and c.incident == saved["id"] for c in out)
    assert (E.StartCapture(saved["id"]) in out) == bool(new.cfg.capture.rooms)
    assert E.StartTimer(E.T_TICK, 30) in out


def test_resume_without_saved_incident_starts_one(clk):
    new = _restarted(clk)
    out = new.resume(E.TRIGGERED, {"arm_mode": E.ARMED_AWAY}, None)
    assert new.incident and new.incident.startswith("incident_")
    assert E.SirensOn(E.FULL_AWAY) in out  # last sign = now


def test_resume_not_sustained_keeps_watching_without_sirens(eng2, clk):
    trigger(eng2)
    saved = eng2.incident_state()
    clk.t += 400  # > sustain (300) since the last sign
    new = _restarted(clk)
    out = new.resume(E.TRIGGERED, {"arm_mode": E.ARMED_AWAY}, saved)
    assert not any(isinstance(c, E.SirensOn) for c in out) and not new.sirens_on
    assert any(isinstance(c, E.CheckCameras) for c in out) and E.CloseBlinds() in out


def test_resume_night_only_for_the_time_left(eng2, clk):
    trigger(eng2, E.ARMED_NIGHT)
    saved = eng2.incident_state()
    assert saved["night"]
    clk.t += 100  # night_sirens_for = 180
    new = _restarted(clk)
    out = new.resume(E.TRIGGERED, {"arm_mode": E.ARMED_NIGHT}, saved)
    assert E.SirensOn(E.FULL_NIGHT) in out and E.StartTimer(E.T_NIGHT_STOP, 80) in out
    clk.t += 200
    new = _restarted(clk)
    out = new.resume(E.TRIGGERED, {"arm_mode": E.ARMED_NIGHT}, saved)
    assert not any(isinstance(c, (E.SirensOn, E.Say)) for c in out)


def test_resume_stale_saved_incident_is_not_reused(eng2, clk):
    trigger(eng2)
    saved = eng2.incident_state()
    clk.t += 7200
    new = _restarted(clk)
    new.resume(E.TRIGGERED, {"arm_mode": E.ARMED_AWAY}, saved)
    assert new.incident != saved["id"]


def test_resume_pending_only_knows_the_countdown(clk):
    new = _restarted(clk)
    assert new.resume(E.PENDING, {"arm_mode": E.ARMED_AWAY}) == []
    assert new.snapshot()["countdown"] == "entry"


def test_incident_state_cleared_at_disarm(eng2, clk):
    trigger(eng2)
    assert eng2.incident_state() is not None
    eng2.alarm_changed(E.TRIGGERED, E.DISARMED, {})
    assert eng2.incident_state() is None


def test_resume_uses_saved_incident(eng2, clk):
    trigger(eng2, E.ARMED_NIGHT)
    saved = eng2.incident_state()
    clk.t += 100
    new = _restarted(clk)
    new.saved_incident = saved  # loaded from the Store
    out = new.resume(E.TRIGGERED, {"arm_mode": E.ARMED_NIGHT})
    assert new.incident == saved["id"] and E.StartTimer(E.T_NIGHT_STOP, 80) in out
    assert new.saved_incident is None


def test_camera_night_accepts_yaml_false():
    raw = copy.deepcopy(RAW2)
    raw["zones"]["bedroom"]["night"] = False  # what YAML makes of a bare off
    assert E.parse_config(raw).cameras["bedroom"].night == "off"


# ======================================================================= summary, backfill, silent alarm, glow

RAWS = copy.deepcopy(RAWE)
RAWS["drive"] = {"credentials": "/config/creds.json", "folder": "FOLDER"}


@pytest.fixture
def engS(clk):
    e = E.Engine(E.parse_config(RAWS), clock=clk)
    e.alarm_changed(None, E.DISARMED, {})
    return e


def test_summary_first_after_config():
    raw = copy.deepcopy(RAW2)
    raw["summary"] = {"every": 120, "first_after": 45}
    assert E.parse_config(raw).summary.first_after == 45
    raw["summary"]["first_after"] = 0
    with pytest.raises(E.ConfigError, match="first_after"):
        E.parse_config(raw)


def test_countdown_starts_backfill_and_summaries_once(engS, clk):
    arm(engS)
    out = pending(engS, [MAIN])
    folder = engS.capture
    assert E.UploadRecent(folder, engS.cfg.drive.backfill) in out
    assert not any(isinstance(c, E.StartTimer) and c.name == E.T_SUMMARY for c in out)  # the countdown: no summaries
    clk.t += 120
    assert engS.timer_fired(E.T_SUMMARY) == []
    out = engS.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})
    assert not any(isinstance(c, (E.UploadRecent, E.StartCapture)) for c in out)  # same incident
    assert E.StartTimer(E.T_SUMMARY, 30) in out  # the first one soon: the first checks have answered
    clk.t += 30
    assert engS.timer_fired(E.T_SUMMARY) == [E.Summarize(folder), E.StartTimer(E.T_SUMMARY, 120)]  # then every 2 min
    out = engS.alarm_changed(E.TRIGGERED, E.DISARMED, {})
    assert E.CancelTimer(E.T_SUMMARY) in out and engS.timer_fired(E.T_SUMMARY) == []


def test_no_backfill_without_drive_nor_summary_when_off(clk):
    raw = copy.deepcopy(RAWE)
    raw["summary"] = {"every": 0}
    eng = E.Engine(E.parse_config(raw), clock=clk)
    eng.alarm_changed(None, E.DISARMED, {})
    arm(eng)
    out = pending(eng, [MAIN])
    assert not any(isinstance(c, E.UploadRecent) for c in out)
    assert not any(isinstance(c, E.StartTimer) and c.name == E.T_SUMMARY for c in out)


@pytest.mark.parametrize("patch,match", [
    ({"summary": {"every": -1}}, "summary"),
    ({"summary": {"max_images": 40}}, "summary"),
    ({"summary": {"each": 5}}, "summary: unknown key"),
    ({"drive": {"credentials": "/c", "folder": "F", "backfill": -5}}, "drive.backfill"),
    ({"garden": {"zone": "garden", "warning_volume": "loud"}}, "garden.warning_volume: expected a number"),
    ({"garden": {"zone": "garden", "spots": "switch.x"}}, "garden.spots"),
])
def test_batch_config_errors(patch, match):
    raw = copy.deepcopy(RAWS)
    raw.update(patch)
    with pytest.raises(E.ConfigError, match=match):
        E.parse_config(raw)


def test_privacy_when_disarmed_is_gone():
    raw = copy.deepcopy(RAWE)
    raw["zones"]["garden"]["camera"]["privacy"] = {"switch": "switch.garden_privacy"}
    cfg = E.parse_config(raw)
    assert cfg.cameras["garden"].privacy_switch == "switch.garden_privacy"
    raw["zones"]["garden"]["camera"]["privacy"]["when_disarmed"] = False
    with pytest.raises(E.ConfigError):
        E.parse_config(raw)


def test_silent_alarm_skips_what_can_be_seen_or_heard():
    cmds = [E.Say("living", "x"), E.Chime("living"), E.SirensOn(E.FULL_AWAY), E.GardenSiren(120),
            E.AllLightsOff(), E.LightOff("light.a"), E.LightOff("light.spots", tamper=False),
            E.CloseBlinds(), E.LightOn("light.garden"), E.CameraLeds(True), E.CameraLeds(False),
            E.StartCapture("f"), E.Notify("t", "m"), E.CheckCameras(("living",), "f"), E.Summarize("f"),
            E.UploadRecent("f", 3600), E.SirensOff(), E.TriggerAlarm("x"), E.WelcomeLight("light.living")]
    run, skipped = E.split_silent(cmds, silent=True)
    assert [type(c).__name__ for c in skipped] == ["Say", "Chime", "SirensOn", "GardenSiren",
                                                   "AllLightsOff", "LightOff", "CloseBlinds", "LightOn", "CameraLeds"]
    assert E.LightOff("light.spots", tamper=False) in run and E.CameraLeds(False) in run
    assert E.split_silent(cmds, silent=False) == (cmds, [])


def P(path, t, room, hd=False, human=False):
    return E.Picture(path, t, room, hd, human)


def test_pick_pictures_humans_first_then_spread_per_camera():
    pics = [P(f"s{i}.jpg", 100 + i * 5, "living") for i in range(24)]
    pics += [P(f"s{i}_hd.jpg", 101 + i * 30, "living", hd=True) for i in range(4)]
    pics += [P(f"c{i}.jpg", 100 + i * 5, "kitchen") for i in range(24)]
    pics += [P("h1.jpg", 150, "kitchen", human=True), P("h2.jpg", 160, "kitchen", human=True)]
    got = E.pick_pictures(pics, 6, rooms=["living", "kitchen"])
    assert len(got) == 6 and [p.t for p in got] == sorted(p.t for p in got)
    assert {"h1.jpg", "h2.jpg"} <= {p.path for p in got}
    living = [p for p in got if p.room == "living"]
    assert len(living) == 2 and all(p.hd for p in living)  # its share, HD preferred
    assert len({p.path for p in got}) == 6


def test_pick_pictures_edge_cases():
    assert E.pick_pictures([], 5) == []
    one = [P("a.jpg", 1, "living"), P("a.jpg", 1, "living")]
    assert [p.path for p in E.pick_pictures(one, 5)] == ["a.jpg"]  # never twice
    many = [P(f"{i}.jpg", i, "living", human=True) for i in range(20)]
    got = E.pick_pictures(many, 4)
    assert len(got) == 4 and got[-1].path == "19.jpg"  # the newest always


def test_pick_pictures_merges_an_event_with_its_capture_image():
    # Every human event reuses a capture image; the bare capture copy must not win the
    # de-duplication, so no picture was marked human and the summary got none of them.
    pics = [P(f"cap_living_{i}.jpg", 100 + i * 5, "living") for i in range(40)]
    pics += [P(f"cap_living_{i}_hd.jpg", 101 + i * 30, "living", hd=True) for i in range(7)]
    pics += [P(f"cap_bedroom_{i}_hd.jpg", 102 + i * 30, "bedroom", hd=True) for i in range(7)]
    pics += [E.Picture("cap_living_12.jpg", 163, "living", False, True, "camera's person detection"),
             E.Picture("cap_living_20.jpg", 201, "living", False, True, "camera check (analysis: a man walks)"),
             E.Picture("cap_bedroom_5_hd.jpg", 260, "bedroom", False, True, "camera check (analysis: lying on the bed)")]
    got = {p.path: p for p in E.pick_pictures(pics, 10, rooms=["living", "bedroom"])}
    assert {"cap_living_12.jpg", "cap_living_20.jpg", "cap_bedroom_5_hd.jpg"} <= set(got)
    p = got["cap_bedroom_5_hd.jpg"]
    assert p.human and p.hd and p.t == 102 + 5 * 30 and p.note == "camera check (analysis: lying on the bed)"
    assert len(got) == 10


def test_pick_pictures_humans_up_to_seven_of_ten():
    # the other pictures of that camera are HD (preferred): the rest goes to them, not to more humans
    pics = [P(f"h{i}.jpg", 100 + i, "living", human=True) for i in range(20)]
    pics += [P(f"s{i}_hd.jpg", 100.5 + i, "living", hd=True) for i in range(20)]
    got = E.pick_pictures(pics, 10, rooms=["living"])
    assert sum(p.human for p in got) == 7 and len(got) == 10


def test_summary_prompt_and_parse():
    pics = [P("a.jpg", 1_800_000_000, "living", hd=True, human=True)]
    txt = E.summary_prompt(pics, "the alarm is going off", ["Front door opened"], previous="Rien.")
    assert 'Image 1: camera "living"' in txt and "a person was detected" in txt and "Rien." in txt
    s = E.Summary.from_dict({"summary": "Un homme fouille.", "burglary_likelihood": 1.4, "humans_seen": True,
                             "key_image": 0}, "m")
    assert s == E.Summary("Un homme fouille.", 1.0, True, 1, "m")
    assert E.Summary.from_dict({"summary": " "}, "m") is None
    assert E.likelihood_label(0.8) == "cambriolage probable" and E.likelihood_label(0.1) == "cambriolage peu probable"


def test_recent_incidents_for_the_glow():
    now = 10_000.0
    sess = {"events": [
        {"kind": "contact", "entity": MAIN, "alarm": E.ARMING, "t": now - 60},  # leaving: not an incident
        {"kind": "contact", "entity": WINDOW, "alarm": E.ARMED_AWAY, "t": now - 30},
        {"kind": "contact", "entity": GLASS, "alarm": E.ARMED_AWAY, "t": now - 400},  # too old
        {"kind": "camera", "room": "living", "status": "likely_human", "t": now - 10},
        {"kind": "camera", "room": "kitchen", "status": "false_positive", "t": now - 10},
        {"kind": "tamper", "event": "camera_lost", "room": "office", "t": now - 100},
        {"kind": "tamper", "event": "siren_lost", "siren": "living", "t": now - 50},
        {"kind": "tamper", "event": "siren_back", "siren": "living", "t": now - 20},  # its own glow ends with lost's
    ]}
    got = E.recent_incidents(sess, now)
    assert set(got["contacts"]) == {WINDOW}
    assert got["cameras"] == {"living": [{"what": "person", "t": now - 10}], "office": [{"what": "lost", "t": now - 100}]}
    assert got["sirens"] == {"living": [{"what": "lost", "t": now - 50}]}  # on the siren's icon, not the camera
    assert E.recent_incidents(None, now) == {"cameras": {}, "contacts": {}, "sirens": {}}


def test_garden_visitor_who_leaves_gets_no_siren(eng3, clk):
    arm(eng3)
    eng3.garden_human()
    out = garden_tick(eng3, clk, True)  # 30 s: still there
    for _ in range(3):  # 60-120 s: gone
        out += garden_tick(eng3, clk, False)
    assert not any(isinstance(c, E.GardenSiren) for c in out) and eng3.garden_first is not None
    out = garden_tick(eng3, clk, False)  # 150 s: nobody for 2 min
    assert eng3.garden_first is None and not any(isinstance(c, E.GardenSiren) for c in out)


def test_garden_no_alarm_without_a_recent_sighting(eng3, clk):
    arm(eng3)
    eng3.garden_human()
    out = []
    for i in range(8):  # 30..240 s: seen only at 120 s
        out += garden_tick(eng3, clk, i == 3)
    assert E.GardenSiren(120) in out and not any(isinstance(c, E.TriggerAlarm) for c in out)
    assert eng3.garden_first is None  # nobody for 2 min at 240 s: the watch ended instead


def test_garden_alarm_when_still_there_at_4_min(eng3, clk):
    arm(eng3)
    eng3.garden_human()
    out = []
    for i in range(8):  # seen at 120 and 210 s
        out += garden_tick(eng3, clk, i in (3, 6))
    assert any(isinstance(c, E.TriggerAlarm) for c in out)  # 240 s, last seen 30 s before


def test_person_confirmed_then_countdown_notified_once(engA):
    arm(engA)
    out = engA.person_result("living", "llm", V_HUMAN, 5)
    assert any(isinstance(c, E.Notify) for c in out)
    pending(engA, [PRESENCE])
    assert kinds(engA.person_result("living", "trusted", None, 1)) == ["Presence"]


def test_summaries_stop_when_back_to_armed(engS, clk):
    arm(engS)
    pending(engS, [MAIN])
    engS.alarm_changed(E.PENDING, E.TRIGGERED, {"arm_mode": E.ARMED_AWAY})
    out = engS.alarm_changed(E.TRIGGERED, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    assert E.CancelTimer(E.T_SUMMARY) in out
    clk.t += 120
    assert engS.timer_fired(E.T_SUMMARY) == []


def test_pending_then_back_to_armed_never_summarises(engS, clk):
    arm(engS)
    pending(engS, [MAIN])
    engS.alarm_changed(E.PENDING, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    clk.t += 120
    assert engS.timer_fired(E.T_SUMMARY) == []


# ======================================================================= reload mid-alert

def test_reload_ending_in_disarmed_stops_everything(engE, clk):
    trigger(engE)
    assert engE.sirens_on and engE.capture
    assert engE.alarm_changed(E.TRIGGERED, "unavailable", {}) == []
    out = engE.alarm_changed("unavailable", E.DISARMED, {})
    assert E.SirensOff() in out and E.StopCapture() in out and E.CancelTimer(E.T_TICK) in out
    assert engE.incident is None and not engE.sirens_on and engE.capture is None
    assert engE.state == E.DISARMED


# ======================================================================= visitor mode


def test_visit_started_mid_alarm_ends_it_and_keeps_its_capture(engS, clk):
    trigger(engS)
    folder = engS.capture
    out = engS.set_visitor(True)  # the visitor set it off, then typed their code
    assert engS.state == E.ARMED_AWAY and engS.incident is None and not engS.sirens_on
    assert E.SirensOff() in out and not any(isinstance(c, E.StopCapture) for c in out)
    assert engS.capture == engS.visit_record == folder  # one record, from the countdown on
    assert engS.deadline is None
    clk.t += 30
    assert engS.timer_fired(E.T_TICK) == [] and engS.timer_fired(E.T_CHECK) == []
    out = engS.set_visitor(False)
    assert E.StopCapture() in out and engS.capture is None and engS.state == E.ARMED_AWAY


def test_visitor_on_during_countdown_clears_its_notification(engS):
    arm(engS)
    pending(engS, [MAIN])
    assert E.ClearNotification(E.COUNTDOWN_TAG) in engS.set_visitor(True)


def test_visitor_person_notified_once_per_room_per_minute(engA, clk):
    engA.set_visitor(True)
    arm(engA)
    pending(engA, [MAIN])
    assert engA.person_detected("living") == [E.PersonCheck("living", "trusted")]
    out = engA.person_result("living", "trusted", None, 1, "/media/y.jpg")
    assert kinds(out) == ["Presence", "Notify"]
    assert out[1].title.startswith("👋") and out[1].data["image"] == "/media/y.jpg"
    assert out[1].data["tag"] == "vigie_visit_living"
    clk.t += 30
    assert kinds(engA.person_result("living", "trusted", None, 1)) == ["Presence"]
    assert kinds(engA.person_result("bedroom", "trusted", None, 1)) == ["Presence", "Notify"]
    clk.t += 31
    assert kinds(engA.person_result("living", "trusted", None, 1)) == ["Presence", "Notify"]
    assert kinds(engA.person_result("garden", "trusted", None, 1)) == ["Notify"]  # the garden: no presence


def test_visitor_armed_detection_is_trusted_never_llm(engA, clk):
    arm(engA)
    engA.set_visitor(True)
    assert engA.person_detected("living") == [E.PersonCheck("living", "visit")]
    garden = engA.person_detected("garden")
    assert E.PersonCheck("garden", "visit") in garden
    clk.t += 60
    assert kinds(engA.person_result("garden", "visit", None, 4)) == ["Notify"]  # the garden: no alarm sensor
    assert engA.visit_last == clk.t - 60  # nor activity (passers-by, cats)
    out = engA.person_result("living", "visit", None, 4, "/media/z.jpg")
    assert kinds(out) == ["Presence", "Notify"]  # recorded (the presence's history), never a countdown
    assert engA.state == E.ARMED_AWAY and engA.visit_last == clk.t
    assert "visit" in out[0].reason


def test_visitor_no_garden_watch(engA, clk):
    arm(engA)
    engA.garden_human()
    assert engA.garden_first is not None
    out = engA.set_visitor(True)  # the watch ends
    assert E.CancelTimer(E.T_GARDEN) in out and engA.garden_first is None
    assert engA.garden_human() == []
    clk.t += 600
    assert not any(isinstance(c, E.TriggerAlarm) for c in engA.timer_fired(E.T_GARDEN))


def test_visitor_at_night_only_the_garden_is_recorded(engA):
    engA.set_visitor(True)
    arm(engA, E.ARMED_NIGHT)
    assert engA.person_detected("bedroom") == []  # someone is home: no image indoors, as without visitor mode
    assert E.PersonCheck("garden", "visit") in engA.person_detected("garden")
    assert kinds(engA.person_result("garden", "visit", None, 4)) == ["Notify"]


# ======================================================================= camera detections are human signs

def test_camera_detection_during_alarm_is_a_human_sign(engA, clk):
    trigger(engA)
    clk.t += 300
    assert engA.timer_fired(E.T_TICK)[0] == E.SirensOff()
    out = engA.person_result("living", "trusted", None, 1)  # the camera's own detection, no Gemini
    assert E.SirensOn(E.FULL_AWAY) in out and engA.sirens_on
    assert engA.last_sign == clk.t
    clk.t += 10
    engA.person_result("garden", "trusted", None, 1)
    assert engA.last_sign == clk.t  # the garden too


def test_camera_detection_at_night_is_no_sign(engA, clk):
    trigger(engA, E.ARMED_NIGHT)
    before = engA.last_sign
    clk.t += 60
    assert not any(isinstance(c, E.SirensOn) for c in engA.person_result("garden", "trusted", None, 1))
    assert engA.last_sign == before


def test_trusted_result_arriving_after_a_visit_started_is_no_alarm(engA, clk):
    """A person check spawned during the countdown answers after the visit started: a visit
    notification, never the alarm's “person” one."""
    arm(engA)
    pending(engA, [MAIN])
    assert engA.person_detected("living") == [E.PersonCheck("living", "trusted")]
    engA.set_visitor(True)  # the countdown ends, the visit starts
    out = engA.person_result("living", "trusted", None, 1, "/media/y.jpg")
    assert not any(isinstance(c, E.Notify) and c.data.get("level") == "alarm" for c in out)
    assert not any(isinstance(c, (E.SirensOn, E.TriggerAlarm)) for c in out) and engA.state == E.ARMED_AWAY


def test_visit_started_during_the_countdown_cancels_it(engA, clk):
    arm(engA)
    pending(engA, [MAIN])
    out = engA.set_visitor(True)
    assert E.ClearNotification(E.COUNTDOWN_TAG) in out and E.CancelTimer(E.T_ENTRY) in out
    assert engA.state == E.ARMED_AWAY and engA.deadline is None and engA.open_sensors == {}
    assert not any(isinstance(c, E.TriggerAlarm) for c in engA.timer_fired(E.T_ENTRY))


def test_visit_doors_and_people_never_set_it_off(engA, clk):
    arm(engA)
    engA.set_visitor(True)
    clk.t += 100
    assert engA.contact_changed(WINDOW, "off", "on") == []  # away, a window: the alarm at once, but a visit
    assert engA.state == E.ARMED_AWAY and engA.visit_last == clk.t
    clk.t += 100
    engA.contact_changed(WINDOW, "on", "off")  # closing is activity too
    assert engA.visit_last == clk.t
    assert engA.contact_changed(MAIN, "off", "on") == [] and engA.state == E.ARMED_AWAY


def test_visit_end_with_exit_delay_rearms_and_bypasses_what_is_open(engA, clk):
    arm(engA)
    engA.set_visitor(True)
    engA.contact_changed(WINDOW, "off", "on")
    out = engA.set_visitor(False, exit_delay=True)  # the visitor leaving: their code, Google, “end”
    assert engA.state == E.ARMING and E.StartTimer(E.T_EXIT, 90) in out
    out = engA.timer_fired(E.T_EXIT)
    assert engA.state == E.ARMED_AWAY and engA.bypassed == [WINDOW]
    assert engA.contact_changed(MAIN, "off", "on") and engA.state == E.PENDING  # a normal alarm again


def test_visit_end_without_delay_stays_armed_and_bypasses_what_is_open(engA, clk):
    arm(engA)
    engA.set_visitor(True)
    engA.contact_changed(WINDOW, "off", "on")
    out = engA.set_visitor(False)  # nobody seen for a while, the Wi-Fi, a resident
    assert engA.state == E.ARMED_AWAY and engA.bypassed == [WINDOW]
    assert kinds(out) == ["Notify"] and "Kitchen window" in out[0].message


def test_visit_records_from_armed_without_leds_and_resumes_after_restart(engS, clk):
    arm(engS)
    out = engS.set_visitor(True)
    folder = engS.visit_record
    assert folder.startswith("visit_") and engS.capture == folder
    assert E.StartCapture(folder) in out and any(isinstance(c, E.UploadRecent) for c in out)
    assert not any(isinstance(c, E.CameraLeds) for c in out)  # nothing seen in the house
    clk.t += 50
    engS.contact_changed(MAIN, "off", "on")
    saved = engS.visit_state()
    assert saved == {"record": folder, "started": clk.t - 50, "last": clk.t}
    new = E.Engine(engS.cfg, clock=clk)
    new.alarm_changed(None, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    new.visitor = True  # from the Store, before the alarm's state
    out = new.resume_visit(saved)
    assert out == [E.StartCapture(folder)]  # the same Drive folder, no second backfill
    assert new.visit_started == clk.t - 50 and new.visit_last == clk.t


def test_disarm_stops_the_visit_record_at_once(engS):
    arm(engS)
    engS.set_visitor(True)
    out = engS.alarm_changed(E.ARMED_AWAY, E.DISARMED, {})
    assert E.StopCapture() in out and engS.capture is None and engS.visit_record is None
    assert engS.set_visitor(False) == []  # the HA layer ends the mode after: nothing left to do
