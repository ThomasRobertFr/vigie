"""Presence simulation (core/vacation.py): parsing the `vacation:` section and planning a day."""

from datetime import date, datetime, timedelta, timezone

import pytest

import vigie_core as E
from vigie_core.vacation import Step, Vacation, parse_vacation, plan_around, plan_day

TZ = timezone(timedelta(hours=1))
DAY = date(2026, 12, 8)  # a Tuesday
SUNSET = datetime(2026, 12, 8, 16, 55, tzinfo=TZ)


def sun(event: str, day: date):
    base = datetime.combine(day, SUNSET.timetz())
    return base if event == "sunset" else base.replace(hour=8, minute=40)


def vac(*scenarios, **kw) -> Vacation:
    return parse_vacation({"scenarios": list(scenarios), **kw})


def test_absent_section_has_no_scenario():
    assert parse_vacation(None).scenarios == ()
    assert parse_vacation(None).when == ("armed_vacation",)


def test_waits_move_the_steps_after_them():
    v = vac({"name": "a", "at": "22:00", "steps": [{"close": "cover.v"}, {"wait": 120}, {"turn_off": "light.x"},
                                                   {"wait": 60}, {"turn_off": ["switch.tv", "light.y"]}]})
    plan = plan_day(v, DAY, sun, TZ)
    assert [(p.when.strftime("%H:%M"), p.step.kind, p.index) for p in plan] == [
        ("22:00", "close", 0), ("22:02", "turn_off", 2), ("22:03", "turn_off", 4)]
    assert plan[2].step.entities == ("switch.tv", "light.y")


def test_a_wait_past_midnight_lands_the_next_day_and_is_still_scheduled():
    v = vac({"name": "late", "at": "23:50", "steps": [{"turn_on": "light.x"}, {"wait": 1200}, {"turn_off": "light.x"}]})
    now = datetime(2026, 12, 9, 0, 0, 30, tzinfo=TZ)  # the midnight replan, during the wait
    todo = plan_around(v, now, sun)
    assert [(p.day, p.when.strftime("%H:%M"), p.step.kind) for p in todo][0] == (DAY, "00:10", "turn_off")


def test_random_is_the_same_after_a_restart_and_different_another_day():
    v = vac({"name": "r", "at": "20:00", "random": 900, "steps": [{"turn_on": "light.x"}, {"wait": [60, 600]},
                                                                  {"turn_off": "light.x"}]})
    a, b = plan_day(v, DAY, sun, TZ), plan_day(v, DAY, sun, TZ)
    assert [p.when for p in a] == [p.when for p in b]
    assert abs(a[0].when - datetime(2026, 12, 8, 20, 0, tzinfo=TZ)) <= timedelta(seconds=900)
    assert timedelta(seconds=60) <= a[1].when - a[0].when <= timedelta(seconds=600)
    starts = {plan_day(v, DAY + timedelta(days=d), sun, TZ)[0].when.time() for d in range(10)}
    assert len(starts) > 1


def test_days_and_sunrise():
    v = vac({"name": "we", "sun": "sunrise", "offset": 3600, "days": ["sat", "sun"], "steps": [{"open": "cover.v"}]})
    assert plan_day(v, DAY, sun, TZ) == []  # a Tuesday
    sat = DAY + timedelta(days=4)
    assert plan_day(v, sat, sun, TZ)[0].when == datetime(2026, 12, 12, 9, 40, tzinfo=TZ)


def test_no_sun_event_that_day_skips_the_scenario():
    v = vac({"name": "s", "sun": "sunset", "steps": [{"turn_on": "light.x"}]})
    assert plan_day(v, DAY, lambda e, d: None, TZ) == []


def test_plan_around_keeps_only_what_is_to_come_and_keys_are_stable():
    v = vac({"name": "m", "at": "08:00", "steps": [{"open": "cover.v"}]},
            {"name": "e", "at": "22:00", "steps": [{"close": "cover.v"}]})
    now = datetime(2026, 12, 8, 12, 0, tzinfo=TZ)
    todo = plan_around(v, now, sun)
    assert [p.key for p in todo] == ["2026-12-08|e|0", "2026-12-09|m|0", "2026-12-09|e|0"]


def test_an_unquoted_time_works():
    v = vac({"name": "u", "at": 22 * 60 + 12, "steps": [{"open": "cover.v"}]})  # YAML 1.1: at: 22:12
    assert plan_day(v, DAY, sun, TZ)[0].when.strftime("%H:%M") == "22:12"


def test_brightness_and_steps():
    v = vac({"name": "b", "at": "18:00", "steps": [{"turn_on": ["light.a"], "brightness": 40}]})
    assert v.scenarios[0].steps[0] == Step("turn_on", ("light.a",), 40)


@pytest.mark.parametrize("bad, msg", [
    ({"name": "x", "at": "25:00", "steps": [{"turn_on": "light.a"}]}, "HH:MM"),
    ({"name": "x", "steps": [{"turn_on": "light.a"}]}, "either at"),
    ({"name": "x", "at": "08:00", "sun": "sunset", "steps": [{"turn_on": "light.a"}]}, "either at"),
    ({"name": "x", "sun": "noon", "steps": [{"turn_on": "light.a"}]}, "sunrise or sunset"),
    ({"name": "x", "at": "08:00", "offset": 60, "steps": [{"turn_on": "light.a"}]}, "goes with sun"),
    ({"name": "x", "at": "08:00", "steps": [{"open": "light.a"}]}, "not a cover"),
    ({"name": "x", "at": "08:00", "steps": [{"turn_on": "switch.a", "brightness": 50}]}, "lights only"),
    ({"name": "x", "at": "08:00", "steps": [{"turn_off": "light.a", "brightness": 50}]}, "goes with turn_on"),
    ({"name": "x", "at": "08:00", "steps": [{"turn_on": "light.a", "turn_off": "light.b"}]}, "exactly one"),
    ({"name": "x", "at": "08:00", "steps": [{"toggle": "light.a"}]}, "unknown key"),
    ({"name": "x", "at": "08:00", "steps": [{"wait": 10}]}, "only waits"),
    ({"name": "x", "at": "08:00", "steps": [{"wait": [600, 60]}, {"turn_on": "light.a"}]}, "min > max"),
    ({"name": "x", "at": "08:00", "days": ["funday"], "steps": [{"turn_on": "light.a"}]}, "days"),
    ({"name": "x", "at": "08:00", "steps": [{"turn_on": "nolight"}]}, "not an entity"),
    ({"at": "08:00", "steps": [{"turn_on": "light.a"}]}, "missing 'name'"),
    ({"name": "x", "at": "08:00", "colour": "red", "steps": [{"turn_on": "light.a"}]}, "unknown key"),
])
def test_bad_scenarios_are_refused_at_startup(bad, msg):
    with pytest.raises(E.ConfigError, match=msg):
        from test_engine import RAW
        E.parse_config({**RAW, "vacation": {"scenarios": [bad]}})


def test_bad_section_is_refused():
    from test_engine import RAW
    with pytest.raises(E.ConfigError, match="unknown key"):
        E.parse_config({**RAW, "vacation": {"scenario": []}})
    with pytest.raises(E.ConfigError, match="armed states"):
        E.parse_config({**RAW, "vacation": {"when": ["disarmed"], "scenarios": []}})
    with pytest.raises(E.ConfigError, match="same name"):
        s = {"name": "x", "at": "08:00", "steps": [{"turn_on": "light.a"}]}
        E.parse_config({**RAW, "vacation": {"scenarios": [s, s]}})


def test_config_carries_the_section():
    from test_engine import RAW
    cfg = E.parse_config({**RAW, "vacation": {"when": ["armed_away", "armed_vacation"],
                                              "scenarios": [{"name": "x", "at": "08:00", "steps": [{"turn_on": "light.a"}]}]}})
    assert cfg.vacation.when == ("armed_away", "armed_vacation")
    assert cfg.vacation.scenarios[0].name == "x"
