"""Visits: when they end (core/visit.py), visitor codes, visit sessions and how long their pictures are kept."""

import copy

import pytest

import vigie_core as E
from test_engine import RAW

MIN = 60
IDLE, MAX = 20 * MIN, 4 * 3600
T0 = 1_800_000_000.0


# ---- when a visit ends
def test_activity_based_visit_ends_idle_after_the_last_activity():
    asked, ceiling, end = E.visit_start_times(T0, T0, None, IDLE, MAX)
    assert (asked, ceiling, end) == (T0, T0 + MAX, T0 + IDLE)
    assert E.visit_end(asked, T0 + 30 * MIN, IDLE, ceiling) == T0 + 50 * MIN  # someone moved at +30 min
    assert E.visit_end(asked, T0 + 5 * 3600, IDLE, ceiling) == T0 + MAX  # a pet can't keep it going: the ceiling


def test_a_duration_asked_for_is_guaranteed_then_extended_by_activity():
    asked, ceiling, end = E.visit_start_times(T0, T0 + 6 * 3600, None, IDLE, MAX)
    assert end == asked == T0 + 6 * 3600 and ceiling == asked  # longer than max: the ceiling is the time asked
    assert E.visit_end(asked, T0, IDLE, ceiling) == asked
    asked, ceiling, _ = E.visit_start_times(T0, T0 + 3600, None, IDLE, MAX)
    assert E.visit_end(asked, T0 + 3590, IDLE, ceiling) == T0 + 3590 + IDLE  # moving near the end: +idle


def test_a_visit_asked_again_takes_the_new_end_its_ceiling_from_its_start():
    started = T0
    # a card tapped an hour into a 3 h visit (its asked end: now): ends idle after the last activity
    a2, c2, end = E.visit_start_times(T0 + 3600, T0 + 3600, started, IDLE, MAX)
    assert a2 == T0 + 3600 and c2 == T0 + MAX and end == T0 + 3600 + IDLE
    # “visit 6h” asked three hours in: past the start's ceiling, the time asked is the ceiling
    a3, c3, end = E.visit_start_times(T0 + 3 * 3600, T0 + 9 * 3600, started, IDLE, MAX)
    assert a3 == c3 == end == T0 + 9 * 3600


def test_a_visit_without_an_end_has_no_times():
    assert E.visit_start_times(T0, None, None, IDLE, MAX) == (None, None, None)


# ---- config
def test_visit_config_defaults_and_errors():
    cfg = E.parse_config(RAW)
    assert (cfg.visitors.idle, cfg.visitors.max) == (IDLE, MAX)
    assert cfg.retention.visit == 15 * 86400
    raw = copy.deepcopy(RAW)
    raw["visitors"] = {"idle": 600, "max": 300}
    with pytest.raises(E.ConfigError, match="max"):
        E.parse_config(raw)
    raw = copy.deepcopy(RAW)
    raw["retention"] = {"visit": 100 * 86400}
    with pytest.raises(E.ConfigError, match="retention.visit"):
        E.parse_config(raw)


def _codes(*extra):
    raw = copy.deepcopy(RAW)
    raw["alarm"] = {"codes": [{"name": "Alice", "code": "1234"}, *extra]}
    return raw


def test_visitor_codes():
    cfg = E.parse_config(_codes({"name": "Guest", "code": "5678", "visitor": 10800},
                                {"name": "Sitter", "code": "2468", "visitor": True}))
    codes = E.CodeCheck(cfg.alarm.codes)
    assert codes.check("1234").visitor is None  # a resident's
    assert codes.check("5678").visitor == 10800 and codes.check("5678").name == "Guest"
    assert codes.check("2468").visitor == 0  # while there is activity


@pytest.mark.parametrize("extra,match", [
    ({"name": "G", "google": True, "visitor": True}, "google"),
    ({"name": "M", "code": "5678", "visitor": 5}, "visitor"),
])
def test_bad_visitor_codes(extra, match):
    raw = _codes(extra)
    if extra.get("google"):
        raw["google_assistant"] = {}
    with pytest.raises(E.ConfigError, match=match):
        E.parse_config(raw)


def test_a_resident_code_is_needed():
    raw = copy.deepcopy(RAW)
    raw["alarm"] = {"codes": [{"name": "Guest", "code": "5678", "visitor": True}]}
    with pytest.raises(E.ConfigError, match="resident"):
        E.parse_config(raw)


# ---- sessions
class Clock:
    t = T0

    def __call__(self):
        return self.t


def test_a_visit_is_a_session_of_its_own():
    clk = Clock()
    m = E.SessionManager(clock=clk)
    m.on_alarm_state(E.DISARMED, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    arm_session = m.active
    clk.t += 600
    assert m.set_visit(True, source="NFC card", state=E.ARMED_AWAY, arm_mode=E.ARMED_AWAY)
    assert arm_session["ended"] == clk.t and arm_session["end_reason"] == "visit"
    visit = m.active
    assert visit["kind"] == "visit" and visit["visitor"] and visit["by"] == "NFC card"
    m.record_event({"kind": "contact", "label": "Front door"})
    assert visit["events"][-1]["kind"] == "contact"  # the visit's doors go to its session
    clk.t += 3600
    assert m.set_visit(False, source="plus personne depuis 20 min", state=E.ARMED_AWAY, arm_mode=E.ARMED_AWAY)
    assert visit["end_reason"] == "visit_over" and visit["ended"] == clk.t
    after = m.active
    assert after is not visit and after.get("kind") is None and after["mode"] == E.ARMED_AWAY
    kinds = [s["kind"] for s in m.summaries()]
    assert kinds == ["arm", "visit", "arm"]


def test_a_disarm_during_a_visit_closes_its_session():
    clk = Clock()
    m = E.SessionManager(clock=clk)
    m.on_alarm_state(E.DISARMED, E.ARMED_AWAY, {"arm_mode": E.ARMED_AWAY})
    m.set_visit(True, state=E.ARMED_AWAY, arm_mode=E.ARMED_AWAY)
    visit = m.active
    m.on_alarm_state(E.ARMED_AWAY, E.DISARMED, {"changed_by": "Alice"})
    assert visit["end_reason"] == "disarmed"
    m.set_visit(False, state=E.DISARMED)  # the HA layer ends the mode after
    assert m.active is None and len(m.sessions) == 2


# ---- retention
def test_visit_spans_are_kept_retention_visit_only():
    r = E.Retention()
    now = T0
    span_recent = (now - 10 * 86400, now - 10 * 86400 + 3600, r.visit)
    span_old = (now - 20 * 86400, now - 20 * 86400 + 3600, r.visit)
    t_recent, t_old = span_recent[0] + 60, span_old[0] + 60
    assert E.in_spans(t_recent, [span_recent], now)
    assert not E.in_spans(t_old, [span_old], now)  # older than retention.visit: thinned like the rest
    assert E.in_spans(t_old, [(span_old[0], span_old[1])], now)  # an incident's: retention.keep
    imgs = [(int(t_recent * 1000), True), (int(t_old * 1000), True)]
    gone = E.capture_deletions(imgs, now, r, set(), [span_recent, span_old])
    assert gone == [int(t_old * 1000)]


def test_visit_drive_folders_follow_retention_visit():
    from datetime import timezone
    r = E.Retention()
    day = 86400
    assert E.drive_folder_expired("visit_20270101_100000", 1798848000 + 16 * day, r, timezone.utc)
    assert not E.drive_folder_expired("visit_20270101_100000", 1798848000 + 10 * day, r, timezone.utc)
    assert not E.drive_folder_expired("incident_20270101_100000", 1798848000 + 16 * day, r, timezone.utc)


def test_a_visit_starts_while_the_alarm_is_on_including_the_countdown_and_the_alarm():
    for state in (E.ARMING, E.ARMED_AWAY, E.ARMED_NIGHT, E.ARMED_VACATION, E.PENDING, E.TRIGGERED):
        assert E.visit_can_start(state), state  # the visitor set it off, then typed their code
    for state in (E.DISARMED, None, "unknown", "unavailable"):
        assert not E.visit_can_start(state), state


def test_groups_told_of_an_alarm_hear_it_ended_even_once_a_visit_silences_the_house():
    gate = E.GroupGate()
    start = E.GroupPost("🚨", kind="start", incident="incident_x")
    run, held = gate.split([start], None)
    assert run == [start]
    over = E.GroupPost("✅", kind="disarmed", incident="incident_x")
    run, held = gate.split([over], "silent alarm")  # a visit stopped it: the silent alarm is on now
    assert run == [over] and held == []
    muted = E.GroupPost("🚨", kind="start", incident="incident_y")
    gate.split([muted], "sounds off")  # never told: its “disarmed” stays held
    run, held = gate.split([E.GroupPost("✅", kind="disarmed", incident="incident_y")], None)
    assert run == [] and len(held) == 1


# ---- Quiet: off, the silent alarm or a visit, as kept in the Store

def test_quiet_modes_and_their_meaning():
    from vigie_core.visit import QUIET_OFF, QUIET_SILENT, QUIET_VISIT, Quiet
    assert not Quiet().silent and not Quiet().visit and Quiet().mode == QUIET_OFF
    assert Quiet(mode=QUIET_SILENT).silent and not Quiet(mode=QUIET_SILENT).visit
    assert Quiet(mode=QUIET_VISIT).silent and Quiet(mode=QUIET_VISIT).visit  # a visit is silent too


def test_quiet_store_round_trip_and_bad_data():
    from vigie_core.visit import QUIET_SILENT, QUIET_VISIT, Quiet
    v = Quiet(mode=QUIET_VISIT, until=100.0, chat="c@g.us", asked=90.0, ceiling=200.0)
    assert Quiet.load(v.dump()) == v
    s = Quiet(mode=QUIET_SILENT, until=50.0)
    assert Quiet.load(s.dump()) == s
    assert Quiet().dump() is None and Quiet.load(None) == Quiet()
    assert Quiet.load({"mode": "bogus", "until": 5}) == Quiet()
    # a silent alarm never carries a visit's times; unreadable numbers are dropped
    assert Quiet.load({"mode": "silent", "until": "x", "asked": 1, "ceiling": 2}) == Quiet(mode=QUIET_SILENT)
