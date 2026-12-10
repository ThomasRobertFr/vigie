"""What another house may leave out: with no camera, no vision model, no Drive, no WhatsApp, Vigie still
runs (the doors, the sirens, the messages)."""

import vigie_core as E
from test_engine import RAW


def test_minimal_house_needs_no_cloud():
    cfg = E.parse_config(RAW)
    assert not cfg.cameras and not cfg.vision.provider and not cfg.drive.folder and not cfg.whatsapp.enabled


def test_storage_root_and_cleanup_time():
    import pytest
    cfg = E.parse_config(RAW)
    assert (cfg.storage.root, cfg.storage.capture, cfg.drive.cleanup_at) == ("/media/cameras", "/media/cameras/capture", "04:10")
    cfg = E.parse_config({**RAW, "storage": {"root": "/media/vigie/"}, "drive": {"cleanup_at": "3:05"}})
    assert (cfg.storage.tmp, cfg.drive.cleanup_at) == ("/media/vigie/tmp", "03:05")
    for bad in ("/media", "/media/", "/config/x", "/media/../etc", "/media//x"):
        with pytest.raises(E.ConfigError, match="storage.root"):
            E.parse_config({**RAW, "storage": {"root": bad}})
