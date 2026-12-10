"""Residents (the household's state) and the visitors' devices (visitor mode from the Wi-Fi)."""

import yaml

import vigie_core as E

RAW = yaml.safe_load("""
alarm: {codes: [{name: Alice, code: "1234"}]}
language: en
notify:
  targets: [notify.mobile_app_phone]
tts: {entity: tts.test}
entry: {zone: living}
zones:
  living: {contacts: [{entity: binary_sensor.door, name: Door, main: true}], sirens: [switch.siren_1_alarm],
          speakers: [{entity: media_player.living}]}
  bedroom: {sirens: [switch.siren_2_alarm], speakers: [{entity: media_player.bedroom}]}
arming: {residents: [person.a, device_tracker.b], leave_after: 60}
visitors: {devices: {device_tracker.phone: Guest, binary_sensor.ping_x: X}, off_after: 600}
night: {zone: bedroom}
""")


def test_config():
    cfg = E.parse_config(RAW)
    assert cfg.arming.residents == ("person.a", "device_tracker.b") and cfg.arming.leave_after == 60
    assert cfg.visitors.devices == {"device_tracker.phone": "Guest", "binary_sensor.ping_x": "X"}
    assert cfg.visitors.off_after == 600
    old = dict(RAW)
    old.pop("visitors")
    assert E.parse_config(old).visitors.devices == {}


def test_household():
    assert E.household({}) is None
    assert E.household({"person.a": "unavailable"}) is None
    assert E.household({"person.a": "home", "person.b": "not_home"}) == "home"
    assert E.household({"person.a": "Work", "person.b": "not_home"}) == "not_home"  # a zone is away
    assert E.household({"person.a": "not_home", "binary_sensor.ping": "on"}) == "home"


def test_engine_arms_when_the_last_one_leaves():
    e = E.Engine(E.parse_config(RAW))
    e.state = E.DISARMED
    states = {"person.a": "home", "device_tracker.b": "home"}
    e.person_changed(E.household(states))
    states["person.a"] = "not_home"
    assert e.person_changed(E.household(states)) == []  # b still home: nothing
    states["device_tracker.b"] = "not_home"
    cmds = e.person_changed(E.household(states))
    assert any(isinstance(c, E.StartTimer) and c.seconds == 60 for c in cmds)
    states["person.a"] = "home"
    cmds = e.person_changed(E.household(states))
    assert any(isinstance(c, E.CancelTimer) for c in cmds)


def _w(**kw):
    return E.VisitorWatch(off_after=600, **kw)


def test_visitor_on_while_away_only():
    w = _w()
    w.update("device_tracker.phone", "home", 0)
    assert w.decide(away=False, silent=False, visitor=False, until=None, now=0) is None
    assert w.decide(away=True, silent=False, visitor=False, until=None, now=1) == E.ON
    w.mode_changed(by_wifi=True, visitor=True, until=None)
    assert w.owned
    assert w.decide(away=True, silent=True, visitor=True, until=None, now=2) is None  # already on
    # the disarm (someone who lives here is back) ends it
    assert w.decide(away=False, silent=True, visitor=True, until=None, now=3) == E.OFF
    w.mode_changed(by_wifi=True, visitor=False, until=None)
    assert not w.owned


def test_visitor_off_after_the_last_device_left():
    w = _w()
    w.update("device_tracker.phone", "home", 0)
    w.update("binary_sensor.ping_x", "on", 0)
    w.mode_changed(by_wifi=True, visitor=True, until=None)
    w.update("device_tracker.phone", "not_home", 100)
    assert w.due_in(100) is None  # X still here
    w.update("binary_sensor.ping_x", "unavailable", 200)  # a glitch counts as gone
    assert w.due_in(200) == 600
    assert w.decide(away=True, silent=True, visitor=True, until=None, now=500) is None
    w.update("binary_sensor.ping_x", "on", 550)  # back before the end: nothing changes
    assert w.due_in(560) is None
    w.update("binary_sensor.ping_x", "off", 600)
    assert w.decide(away=True, silent=True, visitor=True, until=None, now=1200) == E.OFF


def test_visitor_never_ends_a_visit_it_did_not_start():
    w = _w()
    w.mode_changed(by_wifi=False, visitor=True, until=None)  # the panel's, with no end
    w.update("device_tracker.phone", "home", 0)
    assert w.decide(away=True, silent=True, visitor=True, until=None, now=0) is None
    w.update("device_tracker.phone", "not_home", 10)
    assert w.decide(away=True, silent=True, visitor=True, until=None, now=1000) is None
    assert w.decide(away=False, silent=True, visitor=True, until=None, now=1001) is None


def test_visitor_takes_over_a_timed_visit_and_leaves_a_plain_silent_alarm_alone():
    w = _w()
    w.update("device_tracker.phone", "home", 0)
    assert w.decide(away=True, silent=True, visitor=True, until=3600, now=0) == E.ON  # the NFC card's hour
    assert w.decide(away=True, silent=True, visitor=False, until=None, now=0) is None


def test_wifi_visit_has_a_ceiling_and_isnt_restarted_while_they_stay():
    w = _w()
    w.update("device_tracker.phone", "home", 0)
    assert w.decide(away=True, silent=False, visitor=False, until=None, now=0) == E.ON
    w.mode_changed(by_wifi=True, visitor=True, until=14400)  # asked until start + visitors.max
    assert w.owned
    assert w.decide(away=True, silent=True, visitor=True, until=14400, now=60) is None  # its own: not again
    w.mode_changed(by_wifi=False, visitor=False, until=None)  # the ceiling ended it, the phone still here
    assert w.blocked
    assert w.decide(away=True, silent=False, visitor=False, until=None, now=14500) is None
    w.update("device_tracker.phone", "not_home", 15000)
    assert w.decide(away=True, silent=False, visitor=False, until=None, now=15600) is None  # gone off_after: unblocked
    w.update("device_tracker.phone", "home", 16000)
    assert w.decide(away=True, silent=False, visitor=False, until=None, now=16000) == E.ON  # back later: a new visit


def test_visitor_turned_off_by_hand_stays_off_until_they_leave():
    w = _w()
    w.update("device_tracker.phone", "home", 0)
    w.mode_changed(by_wifi=True, visitor=True, until=None)
    w.mode_changed(by_wifi=False, visitor=False, until=None)  # the panel, or Google “arm”
    assert w.blocked and not w.owned
    assert w.decide(away=True, silent=False, visitor=False, until=None, now=10) is None
    w.update("device_tracker.phone", "not_home", 20)
    w.update("device_tracker.phone", "home", 100)  # a sleeping phone: not gone long enough
    assert w.decide(away=True, silent=False, visitor=False, until=None, now=100) is None
    w.update("device_tracker.phone", "not_home", 200)
    assert w.due_in(200) == 600
    assert w.decide(away=True, silent=False, visitor=False, until=None, now=800) is None
    assert not w.blocked
    w.update("device_tracker.phone", "home", 900)
    assert w.decide(away=True, silent=False, visitor=False, until=None, now=900) == E.ON


def test_visitor_block_ends_at_the_disarm():
    w = _w(blocked=True)
    w.update("device_tracker.phone", "home", 0)
    assert w.decide(away=False, silent=False, visitor=False, until=None, now=0) is None
    assert w.decide(away=True, silent=False, visitor=False, until=None, now=1) == E.ON


def test_visitor_night_mode_is_not_away():
    """A guest staying the night: night mode never turns it on, and ends the one the Wi-Fi turned on."""
    w = _w()
    w.update("device_tracker.phone", "home", 0)
    w.mode_changed(by_wifi=True, visitor=True, until=None)  # on while away
    assert w.decide(away=False, silent=True, visitor=True, until=None, now=10) == E.OFF  # 22:00, night mode
    w.mode_changed(by_wifi=True, visitor=False, until=None)
    assert w.decide(away=False, silent=False, visitor=False, until=None, now=20) is None
