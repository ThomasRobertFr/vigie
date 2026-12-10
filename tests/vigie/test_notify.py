"""Phone notifications: levels -> the Companion app's fields for Android and iOS, and the `notify:` targets."""

import copy

import pytest
import vigie_core as E
from test_engine import RAW


def test_alarm_level_android_and_ios():
    d = E.platform_data({"level": "alarm", "tag": "t", "image": "/media/x.jpg", "url": "/vigie"})
    assert {k: d[k] for k in ("priority", "ttl", "channel")} == {"priority": "high", "ttl": 0, "channel": "alarm_stream"}
    assert d["push"] == {"interruption-level": "time-sensitive"} and "level" not in d
    assert d["tag"] == "t" and d["image"] == "/media/x.jpg" and d["url"] == d["clickAction"] == "/vigie"
    crit = E.platform_data({"level": "alarm"}, critical=True)["push"]
    assert crit["interruption-level"] == "critical" and crit["sound"]["critical"] == 1


def test_other_levels():
    assert E.platform_data({"level": "important"}) == {"priority": "high", "ttl": 0,
                                                      "push": {"interruption-level": "time-sensitive"}}
    assert E.platform_data({"level": "important"}, critical=True)["push"] == {"interruption-level": "time-sensitive"}
    assert E.platform_data({"level": "low", "tag": "m"}) == {"tag": "m", "priority": "low",
                                                            "push": {"interruption-level": "passive"}}
    assert E.platform_data({"tag": "x"}) == {"tag": "x"}  # info: nothing added
    with pytest.raises(ValueError):
        E.platform_data({"level": "loud"})


def test_every_engine_notification_has_a_known_level():
    """No Android-only field left in what the engine sends: a level, or nothing (info)."""
    import inspect
    from vigie_core import engine, samples
    for mod in (engine, samples):
        src = inspect.getsource(mod)
        for field in ('"channel"', '"priority"', '"ttl"', '"clickAction"'):
            assert field not in src, (mod.__name__, field)


def test_notify_targets_config():
    cfg = E.parse_config(RAW)
    assert cfg.notify.targets == ("notify.mobile_app_phone",) and not cfg.notify.critical
    raw = copy.deepcopy(RAW)
    raw["notify"] = ["notify.mobile_app_a", "script.my_notifier"]  # a bare list: the targets
    assert E.parse_config(raw).notify.targets == ("notify.mobile_app_a", "script.my_notifier")
    raw["notify"] = {"targets": "notify.mobile_app_a", "critical": True}
    n = E.parse_config(raw).notify
    assert n.targets == ("notify.mobile_app_a",) and n.critical
    for bad, match in (({}, "at least one"), (None, "at least one"), ({"targets": ["light.x"]}, "not a notify"),
                       ({"targets": ["notify.a", "notify.a"]}, "twice"), ({"targets": ["notify.a"], "loud": 1}, "unknown key")):
        raw["notify"] = bad
        with pytest.raises(E.ConfigError, match=match):
            E.parse_config(raw)
    raw.pop("notify")
    raw["notify_script"] = "script.notify_owner"
    with pytest.raises(E.ConfigError):
        E.parse_config(raw)
