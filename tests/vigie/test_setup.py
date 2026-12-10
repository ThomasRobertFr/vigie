"""The Setup view of the tools panel (core/setup.py): what each part of vigie.yaml does per mode, and the
problems it can see before anything happens."""

import yaml

import vigie_core as E  # noqa: E402 - loaded by conftest.py

RAW = yaml.safe_load("""
alarm: {codes: [{name: Alex, code: "1234"}, {name: Sitter, code: "5678", visitor: 7200}]}
notify: {targets: [notify.mobile_app_phone]}
tts: {entity: tts.test}
entry: {zone: living}
night: {zone: bedroom}
garden: {zone: garden, light: light.floodlight}
arming: {residents: [person.alex]}
zones:
  living:
    camera: {image: camera.living, ping: binary_sensor.ping_living, privacy: {switch: switch.living_privacy}}
    sensors:
      - {entity: binary_sensor.living_person, kind: person, check: true}
      - {entity: binary_sensor.living_motion}
    contacts:
      - {entity: binary_sensor.front_door, name: Front door, main: true}
      - {entity: binary_sensor.living_window, name: Living window}
    sirens: [switch.siren_1_alarm, media_player.living_cam]
    speakers: [{entity: media_player.living, volume: 0.6}]
  bedroom:
    night: "off"
    camera: {image: camera.bedroom}
    sensors: [{entity: binary_sensor.bedroom_motion, kind: motion, check: true}]
    sirens: [media_player.bedroom_cam]
    speakers: [media_player.bedroom]
  garden:
    night: check
    camera: {image: camera.garden}
    sensors: [{entity: binary_sensor.garden_person, kind: person, check: trust}]
  cellar:
    contacts: [{entity: binary_sensor.cellar_door, name: Cellar door}]
gemini: {api_key: x, fast: [m1], strong: [m2]}
""")


def _all_ok(cfg, **over):
    states = {e: {"state": "off", "name": e} for e in E.entities(cfg)}
    states.update({"person.alex": {"state": "home"}, "tts.test": {"state": "unknown"}})  # a TTS entity is "unknown"
    states.update(over)
    return states


def view(**over):
    cfg = E.parse_config(RAW)
    return E.setup_view(cfg, _all_ok(cfg, **over), {"sounds_on": True, "quiet": "off"})


def zone(v, key):
    return next(z for z in v["zones"] if z["key"] == key)


def test_contacts_main_door_counts_down_and_a_window_alarms_at_once():
    living = zone(view(), "living")
    door, window = living["contacts"]
    assert door["main"] and door["effects"] == {"away": "countdown", "countdown": "none", "night": "countdown"}
    assert window["effects"] == {"away": "alarm", "countdown": "alarm", "night": "countdown"}
    assert living["roles"] == ["entry"]


def test_sensors_as_the_engine_answers():
    v = view()
    person, motion = zone(v, "living")["sensors"]
    assert person["effects"] == {"away": "check", "countdown": "believed", "night": "trace"}
    assert set(motion["effects"].values()) == {"trace"}  # no `check`: a mark only
    assert zone(v, "bedroom")["sensors"][0]["effects"]["countdown"] == "check"  # motion: the model looks again
    garden = zone(v, "garden")["sensors"][0]["effects"]  # check: trust, watched at night too
    assert garden == {"away": "believed", "countdown": "believed", "night": "believed"}


def test_sirens_per_mode():
    v = view()
    living = zone(v, "living")
    assert [s["effects"]["night"] for s in living["sirens"]] == ["rings", "rings"]
    assert [s["effects"]["countdown"] for s in living["sirens"]] == ["chime", "none"]  # the zigbee one chimes
    assert zone(v, "bedroom")["sirens"][0]["effects"]["night"] == "silent"
    assert v["house"]["night"]["ringing"] == ["living"]
    assert v["house"]["delays"]["warnings"] == [60, 30]


def test_the_page_has_words_for_every_code():
    """setup.js's EFFECT and ISSUE tables cover every code core/setup.py can send (the page shows a raw code
    otherwise)."""
    import re
    from pathlib import Path
    js = (Path(__file__).resolve().parents[2] / "custom_components/vigie/www/js/setup.js").read_text()

    def keys(table):
        body = re.search(rf"const {table} = {{(.*?)\n}};", js, re.S).group(1)
        return set(re.findall(r"^\s*(\w+):", body, re.M))

    assert set(E.EFFECTS) <= keys("EFFECT")
    assert set(E.ISSUES) <= keys("ISSUE")
    codes = {i["code"] for i in view(**{"binary_sensor.front_door": {"state": "on"}})["issues"]}
    assert codes <= set(E.ISSUES)
    effects = {c for z in view()["zones"] for x in [*z["contacts"], *z["sensors"], *z["sirens"]]
               for c in x["effects"].values()}
    assert effects <= set(E.EFFECTS)


def test_house_keeps_no_secret():
    v = view()
    assert v["house"]["codes"] == [{"name": "Alex", "google": False, "visitor": False},
                                   {"name": "Sitter", "google": False, "visitor": True}]
    assert "1234" not in str(v) and "'x'" not in str(v)
    assert v["house"]["residents"][0]["home"]
    assert v["house"]["vision"] == {"provider": "gemini", "fast": ["m1"], "strong": ["m2"]}


def test_issues():
    codes = {(i["code"], i.get("entity") or i.get("zone")) for i in view()["issues"]}
    assert ("unavailable", "tts.test") not in codes  # "unknown" is a TTS entity's normal state
    assert ("no_ping", "bedroom") in codes and ("no_ping", "living") not in codes
    assert ("zone_silent", "cellar") in codes
    assert not any(i["level"] == "error" for i in view()["issues"])

    v = view(**{"binary_sensor.front_door": {"state": "on"}, "camera.garden": {"state": "unavailable"}})
    codes = {(i["code"], i.get("entity")) for i in v["issues"]}
    assert ("open", "binary_sensor.front_door") in codes and ("unavailable", "camera.garden") in codes

    v = view(**{"switch.living_privacy": {"state": "on"}, "binary_sensor.living_person": {"state": "unavailable"}})
    assert ("info", "unavailable_private") in {(i["level"], i["code"]) for i in v["issues"]}

    cfg = E.parse_config(RAW)
    states = _all_ok(cfg)
    del states["switch.siren_1_alarm"]
    v = E.setup_view(cfg, states, {"sounds_on": False, "quiet": "silent"})
    assert [i["code"] for i in v["issues"][:1]] == ["missing"]  # errors first
    assert {"sounds_off", "quiet_silent"} <= {i["code"] for i in v["issues"]}


# ---- drift guards: what the view says, the engine does
def _engine():
    return E.Engine(E.parse_config(RAW))


def _arm(eng, mode):
    eng.alarm_changed(E.DISARMED, E.ARMING, {"arm_mode": mode})
    eng.alarm_changed(E.ARMING, mode, {"arm_mode": mode})


def test_engine_agrees_night_window_counts_down():
    eng = _engine()
    _arm(eng, E.ARMED_NIGHT)
    eng.contact_changed("binary_sensor.living_window", "off", "on")
    assert eng.state == E.PENDING
    assert zone(view(), "living")["contacts"][1]["effects"]["night"] == "countdown"


def test_engine_agrees_away_countdown_window_alarms():
    eng = _engine()
    _arm(eng, E.ARMED_AWAY)
    eng.contact_changed("binary_sensor.front_door", "off", "on")
    assert eng.state == E.PENDING
    eng.contact_changed("binary_sensor.front_door", "on", "off")
    eng.contact_changed("binary_sensor.front_door", "off", "on")
    assert eng.state == E.PENDING  # the door again: nothing new ("none")
    eng.contact_changed("binary_sensor.living_window", "off", "on")
    assert eng.state == E.TRIGGERED  # a window during the countdown: at once ("alarm")
    door, window = zone(view(), "living")["contacts"]
    assert door["effects"]["countdown"] == "none" and window["effects"]["countdown"] == "alarm"


def test_engine_agrees_away_window_alarms_at_once():
    eng = _engine()
    _arm(eng, E.ARMED_AWAY)
    eng.contact_changed("binary_sensor.cellar_door", "off", "on")
    assert eng.state == E.TRIGGERED
    assert zone(view(), "cellar")["contacts"][0]["effects"]["away"] == "alarm"


def test_a_sensor_unavailable_since_the_start_warns_with_a_hint():
    cfg = E.parse_config(RAW)
    states = _all_ok(cfg)
    states["binary_sensor.living_person"] = {"state": "unavailable", "since": 1000.0}  # event sensor, no event yet
    states["camera.bedroom"] = {"state": "unavailable", "since": 1000.0}  # not a presence sensor: still a warning
    issues = {(i["code"], i["entity"]): i["level"] for i in
              E.setup_view(cfg, states, {"loaded_at": 990.0})["issues"] if "entity" in i}
    assert issues[("unavailable_since_start", "binary_sensor.living_person")] == "warn"  # a dead one looks the same
    assert issues[("unavailable", "camera.bedroom")] == "warn"
    late = E.setup_view(cfg, {**states, "binary_sensor.living_person": {"state": "unavailable", "since": 5000.0}},
                        {"loaded_at": 990.0})["issues"]
    assert any(i["code"] == "unavailable" and i.get("entity") == "binary_sensor.living_person" for i in late)
    assert E.setup_view(cfg, states)["house"]["delays"]["warnings"] == [60, 30]
