"""Doors and windows on the camera timelines: the rules (custom_components/vigie/core/doors.py)."""

from vigie_core.doors import (DOOR_MERGE, DOOR_SHOTS, DOOR_SPACING, contact_camera, door_joins,  # noqa: E402
                              door_mode, door_slot)

CAMS = ["living", "kitchen", "hall"]


def test_contact_camera_override_then_area():
    assert contact_camera("binary_sensor.a", {"binary_sensor.a": "hall"}, "living", CAMS) == "hall"
    assert contact_camera("binary_sensor.b", {}, "kitchen", CAMS) == "kitchen"
    assert contact_camera("binary_sensor.c", {}, "laundry", CAMS) is None  # no camera there
    assert contact_camera("binary_sensor.d", {}, None, CAMS) is None


def test_door_joins_within_merge_or_while_running():
    assert not door_joins(None, False, 100.0)
    assert door_joins(None, True, 100.0)  # a burst running
    assert door_joins(100.0, False, 100.0 + DOOR_MERGE - 1)
    assert not door_joins(100.0, False, 100.0 + DOOR_MERGE)


def test_door_mode():
    assert door_mode(True, False, None) == "borrow"  # the capture runs: no new request
    assert door_mode(False, True, "busy") == "borrow"  # a person check is taking its pictures
    assert door_mode(False, False, "privacy mode") == "skip"
    assert door_mode(False, False, None) == "snap"
    # borrowing with nothing borrowed: from the third picture (~4 s), the burst takes its own
    assert door_mode(True, False, None, i=1, borrowed=False) == "borrow"
    assert door_mode(True, False, None, i=2, borrowed=False) == "snap"
    assert door_mode(True, False, "privacy mode", i=2, borrowed=False) == "skip"
    assert door_mode(True, False, None, i=4, borrowed=True) == "borrow"


def test_door_slot_never_bursts():
    assert door_slot(100.0, 0, 100.0) == 0
    assert door_slot(100.0, 1, 100.5) == DOOR_SPACING - 0.5
    assert door_slot(100.0, 2, 104.4) == 0  # the HD frame ran late: at once, not catching up twice


def test_shots_mix_sd_and_hd():
    assert DOOR_SHOTS[0] == "direct" and "hd" in DOOR_SHOTS and len(DOOR_SHOTS) >= 4


def test_contact_in_a_zone_without_camera_has_a_timeline():
    zones = ["living", "cellar"]  # every zone has a timeline, with or without a camera
    assert contact_camera("binary_sensor.cellar", {"binary_sensor.cellar": "cellar"}, None, zones) == "cellar"
    assert contact_camera("binary_sensor.x", {}, "living", zones) == "living"  # by its HA area's zone
    assert contact_camera("binary_sensor.x", {}, "garage", zones) is None
