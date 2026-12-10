"""Alarm rehearsal (drill): the engine fed disarmed → arming → armed away → triggered, and the allow-list."""

import vigie_core as E  # noqa: E402 - loaded by conftest.py

from test_engine import Clock, RAW2
from test_whatsapp import WA, cfg_with


def drill(eng):
    eng.id_prefix = "drill_"
    cmds = []
    for old, new in ((E.DISARMED, E.ARMING), (E.ARMING, E.ARMED_AWAY), (E.ARMED_AWAY, E.TRIGGERED)):
        cmds += eng.alarm_changed(old, new, {"arm_mode": E.ARMED_AWAY})
    return cmds


def test_split_drill_is_an_allow_list():
    cmds = [E.SirensOn(E.FULL_AWAY), E.Say("living", "x"), E.CloseBlinds(), E.AllLightsOff(), E.TriggerAlarm("x"),
            E.Disarm(), E.ArmAway(), E.ArmNight(), E.Presence("living"), E.CameraLeds(True), E.LightOn("light.x"),
            E.Chime("living"), E.GardenSiren(120), E.ClearNotification("t"),
            E.StartCapture("drill_x"), E.CheckCameras(("living",), "drill_x"), E.Summarize("drill_x"),
            E.StartTimer("t", 1), E.CancelTimer("t"), E.Notify("a", "b"), E.Privacy(on=False),
            E.GroupPost("start", kind="start")]
    run, posts, held = E.split_drill(cmds)
    assert [type(c).__name__ for c in run] == ["StartCapture", "CheckCameras", "Summarize", "StartTimer",
                                              "CancelTimer", "Notify", "Privacy"]
    assert posts == [E.GroupPost("start", kind="start")]
    assert {type(c).__name__ for c in held} == {"SirensOn", "Say", "CloseBlinds", "AllLightsOff", "TriggerAlarm",
                                                "Disarm", "ArmAway", "ArmNight", "Presence", "CameraLeds", "LightOn",
                                                "Chime", "GardenSiren", "ClearNotification"}


def test_drill_runs_a_real_away_incident_with_its_own_id():
    clk = Clock()
    eng = E.Engine(cfg_with(WA, RAW2), clock=clk)
    cmds = drill(eng)
    assert eng.state == E.TRIGGERED and eng.incident.startswith("drill_") and not eng.incident_night
    run, posts, held = E.split_drill(cmds)
    kinds = {type(c).__name__ for c in run}
    assert "CheckCameras" in kinds  # the camera checks run (this config has no capture or privacy camera)
    assert any(isinstance(c, E.SirensOn) for c in held)  # never heard
    assert E.StartTimer(E.T_GROUP_START, 30) in run  # the alert groups' start message, 30 s in
    clk.t += 30
    run, posts, _ = E.split_drill(eng.timer_fired(E.T_GROUP_START))
    assert posts and posts[0].kind == "start" and posts[0].incident.startswith("drill_")
    # the end: disarmed as after a real alarm, the shutters close again
    run, posts, held = E.split_drill(eng.alarm_changed(E.TRIGGERED, E.DISARMED, {}))
    assert eng.state == E.DISARMED and eng.incident is None
    assert posts[0].kind == "disarmed" and not any(isinstance(c, E.Say) for c in run)
    eng.id_prefix = "incident_"
    assert eng._new_id(clk.t).startswith("incident_")


def test_drill_notifications_are_marked_when_filtered():
    real = E.Notify("Alarm", "Alarm disarmed.", {"tag": E.COUNTDOWN_TAG, "actions": [{"action": E.ACTION_DISARM}]})
    run, _, _ = E.split_drill([real])
    n = run[0]
    assert n.title == "🧪 Alarm" and n.data["tag"] == f"vigie_drill_{E.COUNTDOWN_TAG}" and "actions" not in n.data
    assert E.drill_notify(n) == n  # once
    assert real.data["tag"] == E.COUNTDOWN_TAG  # the command itself is untouched
