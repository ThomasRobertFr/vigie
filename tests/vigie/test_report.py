"""The incident report page (core/report.py)."""

import time

from vigie_core.report import build_report, folder_start, pick_session

F = "incident_20261129_171237"
T0 = time.mktime(time.strptime("20261129171237", "%Y%m%d%H%M%S"))


def _rep(events, **kw):
    args = dict(folder=F, t0=T0, session={"started": T0 - 600, "ended": None, "mode": "armed_away"}, events=events,
                captures=None, updated=T0 + 60, running=True, image_since=T0 - 3600)
    args.update(kw)
    return build_report(**args)


def test_folder_start_and_session_by_time():
    assert folder_start(F) == T0
    assert folder_start("not_a_folder") is None
    sessions = [{"id": "a", "started": T0 - 9000, "ended": T0 - 5000},
                {"id": "b", "started": T0 - 600, "ended": T0 + 300}]
    assert pick_session(sessions, T0)["id"] == "b"  # found by time, even once it has ended
    assert pick_session(sessions, T0 - 4000) is None


def test_escaping_links_and_copied_images():
    evs = [
        {"t": T0 + 5, "kind": "camera", "room": "living", "status": "human", "mode": "check",
         "verdict": {"human": True, "confidence": 0.9, "description": "<script>alert(1)</script> a man"},
         "frames": [f"/media/cameras/{F}/{F}_living_1.jpg", "/media/cameras/living_x_1.jpg"]},
        {"t": T0 + 6, "kind": "camera", "room": "doorbell", "status": "trace", "mode": "recording",
         "frames": ["/media/cameras/frontdoor/2026/11/29/Front door_00_1.jpg"],
         "video": "/media/cameras/frontdoor/2026/11/29/Front door_00_1.mp4"},
        {"t": T0 - 7200, "kind": "camera", "room": "garden", "status": "pet", "mode": "llm",
         "frames": ["/media/cameras/garden_old_1.jpg"]},  # before the window: not copied
    ]
    r = _rep(evs, folder_files={"Front door_00_1.mp4"})
    assert "<script>" not in r.html and "&lt;script&gt;" in r.html
    assert 'src="Front%20door_00_1.jpg"' in r.html and 'href="Front%20door_00_1.mp4"' in r.html
    assert 'src="/' not in r.html  # relative links only
    # the capture's own image is already in the folder; the old one stays in its day folder
    assert r.images == ["/media/cameras/living_x_1.jpg", "/media/cameras/frontdoor/2026/11/29/Front door_00_1.jpg"]
    assert "Drive day folder 2026-11-29" in r.html
    # a video not in the folder isn't linked (videos are never copied)
    assert "Front%20door_00_1.mp4" not in _rep(evs, folder_files=set()).html


def test_detail_lines_marked_and_hash_ignores_the_time():
    evs = [{"t": T0, "kind": "action", "msg": "🎞️ capture", "detail": True},
           {"t": T0 + 1, "kind": "alarm", "milestone": "triggered", "reason": "porte"}]
    a, b = _rep(evs), _rep(evs, updated=T0 + 120)
    assert a.key == b.key and a.html != b.html
    assert 'class="action detail"' in a.html and "low-level lines (1)" in a.html
    assert _rep(evs, running=False).key != a.key


def test_capture_gallery_shows_the_hd_frames():
    cap = {"rooms": {"living": [[T0, f"{F}_living_a.jpg", False], [T0 + 30, f"{F}_living_b_hd.jpg", True]]}}
    r = _rep([], captures=cap)
    assert f'src="{F}_living_b_hd.jpg"' in r.html and f"{F}_living_a.jpg" not in r.html
    assert r.images == []
    assert "<h3>living " in r.html  # no name given: the key
    assert "<h3>Living room " in _rep([], captures=cap, names={"living": "Living room"}).html


def test_extra_camera_events_recordings_and_snapshots():
    from vigie_core.report import extra_camera_events
    rec = lambda t: {"t": t, "room": "doorbell", "kind": "camera", "why": "recording", "mode": "recording"}
    tr = lambda t: {"t": t, "room": "living", "kind": "camera", "mode": "trace"}
    history = {"doorbell": [rec(T0 - 9000), rec(T0 - 7200), rec(T0 - 1800), rec(T0 + 60)], "living": [{"t": T0, "mode": "llm"}]}
    traces = {"living": [tr(T0 - 7200), tr(T0 - 1200), tr(T0 + 9999)]}
    in_session = [rec(T0 + 60)]  # already a session event
    got = extra_camera_events(in_session, history, traces, since=T0 - 3600, until=T0 + 600, session_start=T0 - 8000)
    # recordings from the session's start (earlier than the hour before), snapshots from the hour before
    assert sorted((e["room"], e["t"]) for e in got) == [("doorbell", T0 - 7200), ("doorbell", T0 - 1800), ("living", T0 - 1200)]


def test_tamper_events_name_their_zone():
    evs = [{"t": T0 + 1, "kind": "tamper", "event": "siren_lost", "siren": "living_2", "room": "living"},
           {"t": T0 + 2, "kind": "tamper", "event": "siren_back", "siren": "bedroom", "room": "bedroom"},
           {"t": T0 + 3, "kind": "tamper", "event": "camera_lost", "room": "street"},
           {"t": T0 + 4, "kind": "tamper", "event": "light_on", "entity": "light.x", "room": "kitchen"},
           {"t": T0 + 5, "kind": "tamper", "event": "cameras_unreachable_at_arming", "rooms": ["living", "street"]},
           {"t": T0 + 6, "kind": "tamper", "event": "sirens_unreachable_at_arming", "sirens": ["living_2"]},
           {"t": T0 + 7, "kind": "tamper", "event": "internet_lost"}]
    h = _rep(evs, names={"living": "Living room", "street": "Street", "kitchen": "Kitchen", "bedroom": "Bedroom"}).html
    assert "<b>Living room</b> siren lost" in h and "living_2" in h
    assert "<b>Bedroom</b> siren back" in h and "<b>Street</b> camera lost" in h
    assert "<b>Kitchen</b> light switched on during the alarm: light.x" in h
    assert "Cameras unreachable at arming: Living room, Street" in h and "Sirens unreachable at arming: living_2" in h
    assert "Internet lost" in h and "<b>?</b>" not in h
