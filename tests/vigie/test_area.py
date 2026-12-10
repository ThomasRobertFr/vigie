"""Area timelines: the journal's events that happened somewhere go on that camera's timeline."""

from types import SimpleNamespace

import vigie_core as E

CAMS = ("living", "kitchen", "garden", "hall")


def rooms(ev):
    return E.area_rooms(ev, CAMS)


def test_tamper_events_go_on_their_camera():
    assert rooms({"kind": "tamper", "event": "camera_lost", "room": "living"}) == ["living"]
    assert rooms({"kind": "tamper", "event": "camera_back", "room": "living"}) == ["living"]
    assert rooms({"kind": "tamper", "event": "cameras_unreachable_at_arming", "rooms": ["hall", "living", "living"]}) == ["hall", "living"]
    assert rooms({"kind": "tamper", "event": "camera_lost", "room": "attic"}) == []  # not a camera
    assert rooms({"kind": "tamper", "event": "siren_lost", "siren": "living_2", "room": "living"}) == ["living"]
    assert rooms({"kind": "tamper", "event": "sirens_unreachable_at_arming", "sirens": ["bedroom", "living"],
                  "rooms": ["bedroom", "living"]}) == ["living"]  # bedroom: not a zone here


def test_lights_garden_and_actions():
    assert rooms({"kind": "tamper", "event": "light_on", "entity": "light.kitchen", "room": "kitchen"}) == ["kitchen"]
    assert rooms({"kind": "tamper", "event": "light_on", "entity": "light.x", "room": None}) == []  # no zone
    assert rooms({"kind": "garden", "milestone": "started", "level": 1, "room": "garden"}) == ["garden"]
    assert rooms({"kind": "action", "msg": "🔔 chime", "rooms": ["living", None, "kitchen"]}) == ["living", "kitchen"]
    assert rooms({"kind": "action", "msg": "💡 turning on light.x", "rooms": ["hall"]}) == ["hall"]
    # the cameras' privacy moves: in the journal only (tagged, or older ones by their message)
    assert rooms({"kind": "action", "msg": "🙈 cameras private", "action": "privacy", "rooms": ["living"]}) == []
    assert rooms({"kind": "action", "msg": "👁️ cameras active (away)", "rooms": ["living"]}) == []
    assert rooms({"kind": "action", "msg": "🙈 cameras private (living)", "rooms": ["living"]}) == []
    assert rooms({"kind": "action", "msg": "🚨 sirens"}) == []


def test_events_without_a_place_or_shown_elsewhere():
    for ev in ({"kind": "tamper", "event": "internet_lost"}, {"kind": "alarm", "state": "triggered"},
               {"kind": "summary", "text": "…"}, {"kind": "contact", "entity": "binary_sensor.x"},
               {"kind": "camera", "room": "living"}):
        assert rooms(ev) == []


def test_area_entry_shape():
    ev = {"id": "e1", "t": 100.0, "kind": "tamper", "event": "light_on", "entity": "light.kitchen", "alarm": "triggered",
          "session_id": "s1"}
    out = E.area_entry(ev, "kitchen")
    assert out["mode"] == E.AREA_MODE == "area" and out["area"] == "tamper" and out["room"] == "kitchen"
    assert out["kind"] == "camera" and out["status"] == "trace" and out["frames"] == [] and out["hd"] is None
    assert out["event"] == "light_on" and out["entity"] == "light.kitchen" and out["ref"] == "e1" and out["t"] == 100.0
    assert "session_id" not in out  # never counted again in a session


def test_siren_rooms():
    def zone(sirens=(), speakers=(), camera=True):
        return SimpleNamespace(sirens=sirens, sound_speakers=speakers, camera=object() if camera else None)
    zones = {"living": zone(("living",)), "garden": zone(speakers=("media_player.garden",)), "kitchen": zone(),
             "cellar": zone(("cellar",), camera=False)}
    cfg = SimpleNamespace(zones=zones, sirens_for=lambda g: (["living", "cellar"], ["media_player.garden"]))
    assert E.siren_rooms(cfg, "full_away") == ["living", "garden", "cellar"]  # a zone without a camera has a timeline too


def test_session_manager_calls_on_record_for_every_event():
    sm, seen = E.SessionManager(clock=lambda: 50.0), []
    sm.on_record = seen.append
    ev = sm.record_event({"kind": "tamper", "event": "camera_lost", "room": "living"})
    assert seen == [ev] and ev["session_id"] is None  # disarmed: an outside-session event, still announced
