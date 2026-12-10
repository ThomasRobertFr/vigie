"""A camera's own recordings -> events: file grouping, config, and the session cap."""

from datetime import datetime

import pytest
import yaml

import vigie_core as E  # noqa: E402 - loaded by conftest.py

NOW = 1_800_000_000.0


def f(name, age=120.0):
    return name, NOW - age


def test_parse_names():
    assert E.parse_recording_name("Front door_00_20261127162107.jpg") == (datetime(2026, 11, 27, 16, 21, 7), "jpg")
    assert E.parse_recording_name("Front door_00_20261127162102.MP4") == (datetime(2026, 11, 27, 16, 21, 2), "mp4")
    for bad in ("notes.txt", "Front door_00_20261327162107.jpg", "Front door_00_2026112716.jpg"):
        assert E.parse_recording_name(bad) is None


def test_clip_and_picture_are_one_event():
    recs = E.group_recordings([f("Front door_00_20261127162107.jpg"), f("Front door_00_20261127162102.mp4")])
    assert len(recs) == 1
    assert (recs[0].mp4, recs[0].jpg) == ("Front door_00_20261127162102.mp4", "Front door_00_20261127162107.jpg")
    assert recs[0].start == datetime(2026, 11, 27, 16, 21, 2)  # the clip's start


def test_two_clips_in_a_row_are_two_events():
    recs = E.group_recordings([f("Front door_00_20261127005536.mp4"), f("Front door_00_20261127005546.mp4"),
                               f("Front door_00_20261127005550.jpg")])
    assert [(r.mp4, r.jpg) for r in recs] == [("Front door_00_20261127005536.mp4", None),
                                             ("Front door_00_20261127005546.mp4", "Front door_00_20261127005550.jpg")]


def test_far_apart_files_are_separate_events_and_other_files_ignored():
    recs = E.group_recordings([f("Front door_00_20261127001748.mp4"), f("Front door_00_20261127001753.jpg"),
                               f("Front door_00_20261127002455.mp4"), f("README.txt")])
    assert len(recs) == 2 and recs[1].jpg is None


def test_orphan_picture_and_input_order():
    recs = E.group_recordings([f("Front door_00_20261127100000.jpg"), f("Front door_00_20261127090000.jpg")])
    assert [r.start.hour for r in recs] == [9, 10] and all(r.mp4 is None for r in recs)


def test_second_picture_during_a_clip_joins_it():
    # 11:50:26 clip, its picture 4 s later, a second detection's picture a minute later
    recs = E.group_recordings([f("Front door_00_20261128115026.mp4"), f("Front door_00_20261128115030.jpg"),
                               f("Front door_00_20261128115131.jpg"), f("Front door_00_20261128120258.mp4")])
    assert len(recs) == 2
    assert (recs[0].jpg, recs[0].extra) == ("Front door_00_20261128115030.jpg", ["Front door_00_20261128115131.jpg"])
    assert recs[0].names == ["Front door_00_20261128115030.jpg", "Front door_00_20261128115131.jpg",
                             "Front door_00_20261128115026.mp4"]


def test_picture_just_before_a_clip_without_one_is_its_picture():
    recs = E.group_recordings([f("Front door_00_20261128100000.jpg"), f("Front door_00_20261128100045.mp4")])
    assert len(recs) == 1
    assert (recs[0].jpg, recs[0].mp4, recs[0].start) == ("Front door_00_20261128100000.jpg",
                                                         "Front door_00_20261128100045.mp4", datetime(2026, 11, 28, 10))


def test_a_follow_on_clip_has_no_picture_and_a_late_lone_picture_stays_alone():
    recs = E.group_recordings([f("Front door_00_20261128082546.mp4"), f("Front door_00_20261128082552.jpg"),
                               f("Front door_00_20261128082632.mp4"), f("Front door_00_20261128083500.jpg")])
    assert [(r.jpg, r.mp4) for r in recs] == [("Front door_00_20261128082552.jpg", "Front door_00_20261128082546.mp4"),
                                             (None, "Front door_00_20261128082632.mp4"),
                                             ("Front door_00_20261128083500.jpg", None)]


def test_settled_waits_for_the_upload():
    rec = E.group_recordings([("Front door_00_20261127162102.mp4", NOW - 10)])[0]
    assert not E.settled(rec, NOW)
    assert E.settled(rec, NOW + 25)


RAW = yaml.safe_load("""
alarm: {codes: [{name: Alice, code: "1234"}]}
language: en
notify:
  targets: [notify.mobile_app_phone]
tts: {entity: tts.test}
entry: {zone: living}
zones:
  living: {contacts: [{entity: binary_sensor.porte, name: Porte, main: true}], sirens: [switch.siren_1_alarm],
          speakers: [{entity: media_player.living, volume: 0.5}]}
  bedroom: {sirens: [switch.siren_2_alarm], speakers: [{entity: media_player.bedroom, volume: 0.5}]}
  street: {check: false, camera: {image: camera.doorbell, recordings: /media/cameras/frontdoor/}}
gemini: {api_key: KEY, strong: [gemini-4-carbon]}
night: {zone: bedroom}
""")


def test_config_recordings_folder():
    assert E.parse_config(RAW).cameras["street"].recordings == "/media/cameras/frontdoor"


def test_config_recordings_layout():
    cam = E.parse_config(RAW).cameras["street"]
    assert (cam.recordings_folders, cam.recordings_time) == ("%Y/%m/%d", "%Y%m%d%H%M%S")  # a typical camera's layout
    raw = yaml.safe_load(yaml.safe_dump(RAW))
    raw["zones"]["street"]["camera"]["recordings"] = {"path": "/media/ftp/cam1/", "folders": "",
                                                       "time": "%Y-%m-%d_%H-%M-%S"}
    cam = E.parse_config(raw).cameras["street"]
    assert (cam.recordings, cam.recordings_folders, cam.recordings_time) == ("/media/ftp/cam1", "", "%Y-%m-%d_%H-%M-%S")


@pytest.mark.parametrize("value,match", [
    ({"folders": "%Y%m%d"}, "recordings.path: missing"),
    ({"path": "/media/x", "folders": "%Y/%H"}, "folders: %H is not supported"),
    ({"path": "/media/x", "folders": "../%Y"}, "folders: no '..'"),
    ({"path": "/media/x", "time": "%Y%m%d%H%M"}, "time: needs"),
    ({"path": "/media/x", "time": "%s"}, "time: %s is not supported"),
    ({"path": "/media/x", "pattern": "x"}, "unknown key"),
    ({"path": "/config/x"}, "expected a folder under /media"),
])
def test_config_recordings_layout_errors(value, match):
    raw = yaml.safe_load(yaml.safe_dump(RAW))
    raw["zones"]["street"]["camera"]["recordings"] = value
    with pytest.raises(E.ConfigError, match=match):
        E.parse_config(raw)


def test_other_name_layouts():
    t = "%Y-%m-%d_%H-%M-%S"
    assert E.parse_recording_name("cam1_2026-11-27_16-21-07.jpg", t) == (datetime(2026, 11, 27, 16, 21, 7), "jpg")
    assert E.parse_recording_name("cam1_20261127162107.jpg", t) is None
    # Another vendor's format: milliseconds and a suffix after the time; the IP's digits before it don't match
    assert E.parse_recording_name("192.0.2.64_01_20261127162107123_MOTION.jpeg") == \
        (datetime(2026, 11, 27, 16, 21, 7), "jpg")
    recs = E.group_recordings([("a_2026-11-27_16-21-02.mp4", NOW), ("a_2026-11-27_16-21-07.jpg", NOW)], t)
    assert len(recs) == 1 and recs[0].mp4 and recs[0].jpg


def test_sub_folders_and_paths():
    days = [datetime(2026, 11, 30), datetime(2026, 12, 1)]
    assert E.recording_subs(days) == ["2026/11/30", "2026/12/01"]
    assert E.recording_subs(days, "%Y-%m") == ["2026-11", "2026-12"]
    assert E.recording_subs([datetime(2026, 12, 1), datetime(2026, 12, 2)], "%Y%m") == ["202612"]  # no repeat
    assert E.recording_subs(days, "") == [""]
    assert E.recording_path("/media/x", "", "a.jpg") == "/media/x/a.jpg"
    assert E.recording_path("/media/x", "2026/12/01", "a.jpg") == "/media/x/2026/12/01/a.jpg"


def test_config_camera_summary_flag():
    assert E.parse_config(RAW).cameras["street"].summary is True  # default
    raw = yaml.safe_load(yaml.safe_dump(RAW))
    raw["zones"]["street"]["summary"] = False
    assert E.parse_config(raw).cameras["street"].summary is False


@pytest.mark.parametrize("value", ["/config/x", "media/x", "/media/../etc"])
def test_config_recordings_must_be_under_media(value):
    raw = yaml.safe_load(yaml.safe_dump(RAW))
    raw["zones"]["street"]["camera"]["recordings"] = value
    with pytest.raises(E.ConfigError, match="recordings"):
        E.parse_config(raw)


def test_session_cap_drops_pictures_with_nothing_in_them_first():
    sm = E.SessionManager(max_events_per_session=5)
    sm.on_alarm_state(None, "armed_away", {"arm_mode": "armed_away"}, now=NOW)
    sess = sm.active
    sm.record_event({"kind": "camera", "status": "human", "room": "living"}, now=NOW + 1)
    for i in range(10):
        sm.record_event({"kind": "camera", "status": "trace", "room": "doorbell"}, now=NOW + 2 + i)
    events = sess["events"]
    assert len(events) == 5
    assert sum(e.get("status") == "human" for e in events) == 1  # the real event stayed
    assert not any(e.get("room") == "doorbell" and e is events[0] for e in events)  # the oldest picture went first
