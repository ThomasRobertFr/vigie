"""Vigie as the alarm panel: arming, delays, sensors, trigger time, restore, codes.

Run from the repo root:
    uv run --no-project --with pytest --with pyyaml pytest -p no:cacheprovider tests/vigie -q
"""

import copy

import pytest

import vigie_core as E  # noqa: E402 - loaded by conftest.py

from test_drill import drill
from vigie_core.google_mirror import check_pin

from test_engine import MAIN, RAW, GLASS, WINDOW, Clock

PRESENCE_SALON = E.PRESENCE_PREFIX + "living"
REQUESTS = (E.TriggerAlarm, E.Disarm, E.ArmAway, E.ArmNight)


def raw_vigie(**alarm):
    raw = copy.deepcopy(RAW)
    raw.pop("alarm")
    raw["alarm"] = {"codes": [{"name": "Alice", "code": "1234"},
                                              {"name": "Guest", "code": "5678"},
                                              {"name": "Google", "google": True}], **alarm}
    raw["google_assistant"] = {}  # the google code's PIN (google_assistant.pin_secret)
    return raw


def test_a_google_code_needs_the_google_assistant_section():
    raw = raw_vigie()
    raw.pop("google_assistant")
    with pytest.raises(E.ConfigError, match="google_assistant"):
        E.parse_config(raw)


@pytest.fixture
def clk():
    return Clock()


@pytest.fixture
def eng(clk):
    e = E.Engine(E.parse_config(raw_vigie()), clock=clk)
    e.restore_alarm(None)
    return e


def run(eng, cmds):
    """The HA layer's part: the engine's own alarm requests go back to it (the alarm panel's own state machine)."""
    out = []
    for c in cmds:
        out.append(c)
        if isinstance(c, REQUESTS):
            out += run(eng, eng.request(c, by="Vigie"))
    return out


def timers(cmds):
    return {c.name: c.seconds for c in cmds if isinstance(c, E.StartTimer)}


def fire(eng, name):
    return run(eng, eng.timer_fired(name))


def armed_away(eng, clk):
    eng.arm(E.ARMED_AWAY, by="Alice")
    clk.t += 90
    return fire(eng, E.T_EXIT)


# ---- config

def test_alarm_section_is_required():
    raw = copy.deepcopy(RAW)
    del raw["alarm"]
    with pytest.raises(E.ConfigError, match="missing 'alarm'"):
        E.parse_config(raw)
    raw["alarm"] = "alarm_control_panel.alarm"  # a bare entity id is not accepted
    with pytest.raises(E.ConfigError, match="a mapping"):
        E.parse_config(raw)


def test_mapping_form():
    cfg = E.parse_config(raw_vigie(exit={"away": 60}, entry=90, trigger_time=600))
    core = cfg.alarm
    assert core.exit == {E.ARMED_AWAY: 60, E.ARMED_NIGHT: 0, E.ARMED_VACATION: 90}
    assert (core.entry, core.trigger_time) == (90, 600)
    assert [c.name for c in core.keypad_codes()] == ["Alice", "Guest"]
    assert core.google_code().name == "Google"


@pytest.mark.parametrize("change, match", [
    ({"codes": [{"name": "G", "google": True, "code": "1111"}, {"name": "T", "code": "1234"}]}, "google"),
    ({"codes": [{"name": "G", "google": True}, {"name": "H", "google": True}, {"name": "T", "code": "1234"}]},
     "at most one"),
    ({"codes": [{"name": "T", "code": "12"}]}, "4 to 8 digits"),
    ({"codes": [{"name": "T", "code": 1234}, {"name": "T", "code": "5678"}]}, "a name"),
    ({"codes": [{"name": "T", "code": "1234"}, {"name": "U", "code": "1234"}]}, "same code"),
    ({"codes": [{"name": "G", "google": True}]}, "at least one resident's keypad code"),
    ({"codes": [{"name": "T", "code": "1234", "pin": 1}]}, "unknown key"),
    ({"exit": {"home": 0}}, "unknown key"),  # not a key of the exit section
    ({"exit": {"away": 900}}, "between 0 and 600"),
    ({"trigger_time": 0}, "between 60 and 3600"),
    ({"mode": "vigie"}, "unknown key"),
    ({"bogus": 1}, "unknown key"),
])
def test_bad_alarm_mappings(change, match):
    with pytest.raises(E.ConfigError, match=match):
        E.parse_config(raw_vigie(**change))


# ---- arming

def test_arm_away_runs_the_exit_delay(eng, clk):
    out = eng.arm(E.ARMED_AWAY, by="Alice")
    assert eng.state == E.ARMING and eng.arm_mode == E.ARMED_AWAY
    assert timers(out) == {E.T_EXIT: 90}
    attrs = eng.alarm_attributes()
    assert attrs["arm_mode"] == E.ARMED_AWAY and attrs["delay"] == 90 and attrs["changed_by"] == "Alice"
    assert attrs["expires_at"] == clk.t + 90
    clk.t += 90
    fire(eng, E.T_EXIT)
    assert eng.state == E.ARMED_AWAY and eng.deadline is None


def test_arm_night_has_no_exit_delay(eng):
    out = eng.arm(E.ARMED_NIGHT, by="Alice")
    assert eng.state == E.ARMED_NIGHT and E.T_EXIT not in timers(out)


def test_same_mode_again_does_nothing(eng):
    eng.arm(E.ARMED_NIGHT)
    assert eng.arm(E.ARMED_NIGHT) == []


def test_same_mode_during_the_exit_delay_skips_it(eng, clk):
    eng.contact_changed(WINDOW, "off", "on")  # still open: bypassed as at the end of the delay
    eng.arm(E.ARMED_AWAY, by="Alice")
    clk.t += 10
    out = eng.arm(E.ARMED_AWAY, by="Hall")
    assert eng.state == E.ARMED_AWAY and eng.deadline is None and eng.changed_by == "Hall"
    assert E.CancelTimer(E.T_EXIT) in out and eng.bypassed == [WINDOW]
    assert fire(eng, E.T_EXIT) == []  # a late timer changes nothing


def test_another_mode_during_the_exit_delay_restarts_it(eng):
    eng.arm(E.ARMED_AWAY)
    out = eng.arm(E.ARMED_VACATION)
    assert eng.state == E.ARMING and eng.arm_mode == E.ARMED_VACATION and E.T_EXIT in timers(out)


def test_contacts_open_at_the_end_of_the_exit_delay_are_bypassed(eng, clk):
    eng.contact_changed(WINDOW, "off", "on")  # open before arming
    eng.arm(E.ARMED_AWAY)
    assert eng.contact_changed(MAIN, "off", "on") == []  # during the exit delay: ignored (leaving)
    clk.t += 90
    out = fire(eng, E.T_EXIT)
    assert eng.state == E.ARMED_AWAY
    assert eng.bypassed == sorted([MAIN, WINDOW])
    assert any(isinstance(c, E.Notify) and c.data.get("tag") == "vigie_bypass" for c in out)


def test_a_bypassed_contact_closed_is_watched_again(eng, clk):
    eng.contact_changed(WINDOW, "off", "on")
    eng.contact_changed(MAIN, "off", "on")
    eng.arm(E.ARMED_AWAY)
    clk.t += 90
    fire(eng, E.T_EXIT)
    assert eng.bypassed == sorted([MAIN, WINDOW])
    eng.contact_changed(MAIN, "on", "off")
    assert eng.bypassed == [WINDOW] and eng.alarm_attributes()["bypassed_sensors"] == [WINDOW]
    out = eng.contact_changed(MAIN, "off", "on")  # closed, then opened: an opening like any other
    assert eng.state == E.PENDING and timers(out)[E.T_ENTRY] == eng.cfg.alarm.entry
    eng.disarm()
    eng.contact_changed(MAIN, "on", "off")
    eng.arm(E.ARMED_AWAY)
    clk.t += 90
    fire(eng, E.T_EXIT)
    assert eng.bypassed == [WINDOW]
    eng.contact_changed(WINDOW, "on", "off")
    assert eng.bypassed == []
    eng.contact_changed(WINDOW, "off", "on")  # a window away: the alarm at once, as any other
    assert eng.state == E.TRIGGERED


def test_a_contact_closed_before_the_end_is_not_bypassed(eng, clk):
    eng.arm(E.ARMED_AWAY)
    eng.contact_changed(MAIN, "off", "on")
    eng.contact_changed(MAIN, "on", "off")
    clk.t += 90
    fire(eng, E.T_EXIT)
    assert eng.bypassed == []


def test_leaving_from_night_disarms_then_arms_away(eng):
    eng.arm(E.ARMED_NIGHT)
    out = run(eng, eng.arm(E.ARMED_AWAY, by="Alice"))
    assert eng.state == E.ARMING and eng.arm_mode == E.ARMED_AWAY
    assert any(isinstance(c, E.SirensOff) for c in out)  # the disarm's reactions


# ---- countdown and alarm

def test_main_door_away_countdown_then_alarm_then_back_to_armed(eng, clk):
    armed_away(eng, clk)
    out = run(eng, eng.contact_changed(MAIN, "off", "on"))
    assert eng.state == E.PENDING and timers(out)[E.T_ENTRY] == 120
    assert any(isinstance(c, E.Say) for c in out)  # the welcome message
    assert eng.alarm_attributes()["open_sensors"] == {MAIN: "on"}
    clk.t += 120
    out = fire(eng, E.T_ENTRY)
    assert eng.state == E.TRIGGERED and eng.incident is not None
    assert timers(out)[E.T_TRIGGER_END] == 1800
    note = [c for c in out if isinstance(c, E.Notify) and c.data.get("tag") == "vigie_triggered"]
    assert note and "Front door" in note[0].message
    clk.t += 1800
    out = fire(eng, E.T_TRIGGER_END)
    assert eng.state == E.ARMED_AWAY and eng.incident is None
    assert any(isinstance(c, E.SirensOff) for c in out)


def test_window_away_goes_off_at_once(eng, clk):
    armed_away(eng, clk)
    out = run(eng, eng.contact_changed(WINDOW, "off", "on"))
    assert eng.state == E.TRIGGERED
    assert E.CancelTimer(E.T_ENTRY) in out


def test_window_at_night_counts_down(eng):
    eng.arm(E.ARMED_NIGHT)
    run(eng, eng.contact_changed(WINDOW, "off", "on"))
    assert eng.state == E.PENDING


def test_presence_counts_away_only(eng, clk):
    eng.arm(E.ARMED_NIGHT)
    assert run(eng, eng._presence("living", "test"))[1:] == []
    assert eng.state == E.ARMED_NIGHT
    eng.disarm()
    armed_away(eng, clk)
    out = run(eng, eng._presence("living", "test"))
    assert isinstance(out[0], E.Presence) and eng.state == E.PENDING
    assert eng.open_sensors == {PRESENCE_SALON: "on"}


def test_nothing_new_during_countdown_or_alarm(eng, clk):
    armed_away(eng, clk)
    run(eng, eng.contact_changed(MAIN, "off", "on"))
    deadline = eng.deadline
    run(eng, eng.contact_changed(GLASS, "off", "on"))
    assert eng.state == E.PENDING and eng.deadline == deadline


def test_disarm_during_countdown(eng, clk):
    armed_away(eng, clk)
    run(eng, eng.contact_changed(MAIN, "off", "on"))
    out = eng.disarm(by="Guest")
    assert eng.state == E.DISARMED and eng.deadline is None
    assert E.CancelTimer(E.T_ENTRY) in out
    assert eng.alarm_attributes() == {"arm_mode": None, "delay": None, "expires_at": None, "open_sensors": None,
                                      "bypassed_sensors": None, "changed_by": "Guest"}
    assert fire(eng, E.T_ENTRY) == []  # a late timer does nothing


def test_trigger_during_a_visit_is_refused(eng, clk):
    """Nothing sets the alarm off during a visit; whoever asks for it ends the visit first (HA layer)."""
    armed_away(eng, clk)
    eng.set_visitor(True)
    assert eng.trigger("test") == [] and eng.state == E.ARMED_AWAY
    eng.set_visitor(False)
    out = eng.trigger("test")
    assert eng.state == E.TRIGGERED
    assert any(isinstance(c, E.Notify) and c.data.get("tag") == "vigie_triggered" for c in out)


def test_trigger_while_disarmed_does_nothing(eng):
    assert eng.trigger("test") == [] and eng.state == E.DISARMED


def test_departure_and_return_arm_and_disarm(eng, clk):
    eng.person_changed("home")
    eng.person_changed("not_home")
    run(eng, eng.timer_fired(E.T_LEAVE))
    assert eng.state == E.ARMING
    run(eng, eng.person_changed("home"))
    assert eng.state == E.DISARMED


def test_rehearsal_transitions_start_no_alarm_delay(eng):
    out = drill(eng)
    assert eng.state == E.TRIGGERED
    assert not {E.T_EXIT, E.T_ENTRY, E.T_TRIGGER_END} & set(timers(out))


# ---- restore

def saved_state(eng, clk, after):
    s = eng.alarm_state()
    e2 = E.Engine(eng.cfg, clock=clk)
    clk.t += after
    return e2, s


def test_restore_nothing_is_disarmed(clk):
    e = E.Engine(E.parse_config(raw_vigie()), clock=clk)
    e.restore_alarm({"state": "armed_custom_bypass", "arm_mode": "x"})
    assert e.state == E.DISARMED


def test_restore_armed_home_state_becomes_night(clk):
    e = E.Engine(E.parse_config(raw_vigie()), clock=clk)
    e.restore_alarm({"state": "armed_home", "arm_mode": "armed_home"})  # a state saved by an older version
    assert e.state == E.ARMED_NIGHT and e.arm_mode == E.ARMED_NIGHT


def test_restore_arming_keeps_what_is_left(eng, clk):
    eng.arm(E.ARMED_AWAY)
    e2, s = saved_state(eng, clk, 30)
    out = e2.restore_alarm(s)
    assert e2.state == E.ARMING and timers(out) == {E.T_EXIT: 60}


def test_restore_arming_over_is_armed_with_bypass(eng, clk):
    eng.arm(E.ARMED_AWAY)
    e2, s = saved_state(eng, clk, 300)
    e2.contact_changed(WINDOW, None, "on")  # the HA layer gives the contacts' states first
    e2.restore_alarm(s)
    assert e2.state == E.ARMED_AWAY and e2.bypassed == [WINDOW]


def test_restore_armed_keeps_bypass(eng, clk):
    eng.contact_changed(WINDOW, "off", "on")
    armed_away(eng, clk)
    e2, s = saved_state(eng, clk, 3600)
    e2.contact_changed(WINDOW, None, "on")  # still open
    e2.restore_alarm(s)
    assert e2.state == E.ARMED_AWAY and e2.bypassed == [WINDOW] and e2.changed_by == "Alice"


def test_restore_drops_a_bypass_closed_during_the_stop(eng, clk):
    eng.contact_changed(MAIN, "off", "on")
    armed_away(eng, clk)
    assert eng.bypassed == [MAIN]
    e2, s = saved_state(eng, clk, 3600)
    e2.contact_changed(MAIN, None, "off")  # closed while Vigie was stopped
    e2.restore_alarm(s)
    assert e2.state == E.ARMED_AWAY and e2.bypassed == []
    out = run(e2, e2.contact_changed(MAIN, "off", "on"))  # watched again: the plain entry countdown
    assert e2.state == E.PENDING and timers(out)[E.T_ENTRY] == e2.cfg.alarm.entry


def test_restore_countdown_gets_at_least_30_s(eng, clk):
    armed_away(eng, clk)
    run(eng, eng.contact_changed(MAIN, "off", "on"))
    e2, s = saved_state(eng, clk, 600)
    out = e2.restore_alarm(s)
    assert e2.state == E.PENDING and timers(out) == {E.T_ENTRY: 30.0}


def test_restore_alarm_going_off(eng, clk):
    armed_away(eng, clk)
    run(eng, eng.contact_changed(WINDOW, "off", "on"))
    e2, s = saved_state(eng, clk, 100)
    e2.saved_incident = eng.incident_state()
    out = e2.restore_alarm(s)
    assert e2.state == E.TRIGGERED and e2.incident == eng.incident
    assert timers(out)[E.T_TRIGGER_END] == 1700


def test_restore_alarm_over_is_back_to_armed(eng, clk):
    armed_away(eng, clk)
    run(eng, eng.contact_changed(WINDOW, "off", "on"))
    e2, s = saved_state(eng, clk, 2000)
    e2.saved_incident = eng.incident_state()
    e2.restore_alarm(s)
    assert e2.state == E.ARMED_AWAY and e2.incident is None


# ---- codes

@pytest.fixture
def codes(clk):
    return E.CodeCheck(E.parse_config(raw_vigie()).alarm.codes, clock=clk)


def test_codes_give_their_name(codes):
    assert codes.check("1234").name == "Alice"
    assert codes.check("5678").name == "Guest"
    assert codes.check(None).reason == "missing"


def test_google_code_only_through_google(codes):
    assert not codes.check("4321", google_pin="4321").ok  # at the keypad: refused
    assert codes.check("4321", google_pin="4321", via_google=True).name == "Google"
    assert not codes.check("1234", google_pin="4321", via_google=True).ok  # a keypad code via Google: refused
    assert not codes.check("4321", google_pin="", via_google=True).ok  # no PIN set: nothing matches


def test_lockout_after_5_wrong_codes(codes, clk):
    for _ in range(4):
        assert codes.check("0000").reason == "wrong"
    r = codes.check("0000")
    assert r.reason == "wrong" and r.locked_until == clk.t + E.LOCKOUT
    assert codes.check("1234").reason == "locked"  # even the right one
    clk.t += E.LOCKOUT
    assert codes.check("1234").name == "Alice"


def test_a_right_code_resets_the_count(codes):
    for _ in range(4):
        codes.check("0000")
    codes.check("1234")
    for _ in range(4):
        assert codes.check("0000").locked_until is None


def test_google_pin_is_never_a_keypad_code():
    with pytest.raises(ValueError):
        check_pin("5678", ["1234", "5678"])
    assert check_pin("4321", ["1234", "5678"]) == "4321"


# ---- what the HA layer is told

def changes(cmds):
    return [(c.old, c.new) for c in cmds if isinstance(c, E.AlarmChanged)]


def test_own_changes_are_announced_first(eng, clk):
    out = eng.arm(E.ARMED_AWAY, by="Alice")
    assert changes(out) == [(E.DISARMED, E.ARMING)]
    first = next(c for c in out if isinstance(c, E.AlarmChanged))
    assert first.attrs["arm_mode"] == E.ARMED_AWAY and first.attrs["changed_by"] == "Alice"
    clk.t += 90
    assert changes(fire(eng, E.T_EXIT)) == [(E.ARMING, E.ARMED_AWAY)]
    out = run(eng, eng.contact_changed(WINDOW, "off", "on"))
    assert changes(out) == [(E.ARMED_AWAY, E.TRIGGERED)]  # a window away: no countdown
    trig = [c for c in out if isinstance(c, E.AlarmChanged) and c.new == E.TRIGGERED][0]
    assert "Kitchen window" in trig.reason


def test_night_to_away_announces_both_steps(eng):
    eng.arm(E.ARMED_NIGHT)
    assert changes(eng.arm(E.ARMED_AWAY)) == [(E.ARMED_NIGHT, E.DISARMED), (E.DISARMED, E.ARMING)]


def test_rehearsal_changes_are_not_announced(eng):
    assert changes(drill(eng)) == []
