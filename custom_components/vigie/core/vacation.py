"""Presence simulation while away (vigie.yaml `vacation:`): the scenarios and each day's plan.

A scenario starts at a time of day (`at: "22:12"`) or at sunrise / sunset with an offset, moved each day by
up to ± `random` s, and runs its steps (lights or switches turned on / off, blinds open / closed) with `wait`s
between them. The plan of a day is pure: drawn from (date, scenario, step), so a restart rebuilds the same
plan and no step runs twice or is skipped. Each step is a moment of its own (its scenario's start plus the
waits before it), so a restart during a wait doesn't lose the steps after it. A step runs only while the
alarm is in one of `when`'s states (vacation.py, the HA side)."""

from __future__ import annotations

import random as _random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any, Callable, Optional

from .const import ARMED_STATES, ARMED_VACATION

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SUN_EVENTS = ("sunrise", "sunset")
_SCENARIO_KEYS = {"name", "at", "sun", "offset", "random", "days", "steps"}
_STEP_KINDS = ("turn_on", "turn_off", "open", "close", "wait")  # not on / off: YAML reads those as true / false
_STEP_KEYS = {*_STEP_KINDS, "brightness"}


class VacationError(ValueError):
    """Invalid `vacation:` section (config.py turns it into a ConfigError)."""


@dataclass(frozen=True)
class Step:
    """One action: `turn_on` / `turn_off` (any entity; lights may get a brightness in %), `open` / `close` (covers).
    `wait` (s, or a random [min, max]) is not a Step: it moves the steps after it."""
    kind: str
    entities: tuple[str, ...]
    brightness: Optional[int] = None  # %: lights only, with `turn_on`


@dataclass(frozen=True)
class Scenario:
    name: str
    at: Optional[time] = None  # a time of day, or:
    sun: Optional[str] = None  # sunrise / sunset
    offset: int = 0  # s added to the sun event (negative: before)
    random: int = 0  # s: the start moves by up to ± this, a new draw each day
    days: tuple[int, ...] = tuple(range(7))  # weekdays it runs on (0 = Monday)
    steps: tuple[Any, ...] = ()  # Step, or a wait: int or (min, max) seconds


@dataclass(frozen=True)
class Vacation:
    when: tuple[str, ...] = (ARMED_VACATION,)  # alarm states the steps run in
    scenarios: tuple[Scenario, ...] = ()


@dataclass(frozen=True)
class Planned:
    """One step on one day: `day` and `index` identify it (the same after a restart)."""
    when: datetime
    scenario: str
    day: date
    index: int  # among the scenario's steps (waits included)
    step: Step

    @property
    def key(self) -> str:
        return f"{self.day.isoformat()}|{self.scenario}|{self.index}"


# --------------------------------------------------------------------------- parsing

def _seconds(v: Any, where: str, allow_negative: bool = False) -> int:
    try:
        s = int(float(v))
    except (TypeError, ValueError):
        raise VacationError(f"{where}: expected a number of seconds, got {v!r}") from None
    if s < 0 and not allow_negative:
        raise VacationError(f"{where}: expected seconds >= 0")
    return s


def _time_of_day(v: Any, where: str) -> time:
    if isinstance(v, int) and not isinstance(v, bool):  # YAML 1.1 reads an unquoted 22:12 as 1332 (minutes)
        v = f"{v // 60}:{v % 60:02d}"
    parts = str(v).split(":")
    if len(parts) not in (2, 3) or not all(p.isdigit() for p in parts):
        raise VacationError(f"{where}: expected HH:MM, got {v!r}")
    h, m = int(parts[0]), int(parts[1])
    if not (0 <= h < 24 and 0 <= m < 60):
        raise VacationError(f"{where}: expected HH:MM, got {v!r}")
    return time(h, m)


def _entities(v: Any, where: str, domains: Optional[tuple[str, ...]] = None) -> tuple[str, ...]:
    items = v if isinstance(v, list) else [v]
    out = []
    for e in items:
        ent = str(e or "")
        if "." not in ent or not ent.split(".", 1)[1]:
            raise VacationError(f"{where}: {e!r} is not an entity id")
        if domains and ent.split(".", 1)[0] not in domains:
            raise VacationError(f"{where}: {ent} is not a {' or '.join(domains)}")
        out.append(ent)
    if not out:
        raise VacationError(f"{where}: no entity")
    return tuple(out)


def _step(raw: Any, where: str) -> Any:
    if not isinstance(raw, dict):
        raise VacationError(f"{where}: expected a mapping like {{turn_on: light.x}}, {{close: cover.y}} or {{wait: 120}}")
    unknown = sorted(set(map(str, raw)) - _STEP_KEYS)
    if unknown:
        raise VacationError(f"{where}: unknown key(s) {', '.join(unknown)}")
    kinds = [k for k in _STEP_KINDS if k in raw]
    if len(kinds) != 1:
        raise VacationError(f"{where}: exactly one of {', '.join(_STEP_KINDS)}")
    kind = kinds[0]
    if "brightness" in raw and kind != "turn_on":
        raise VacationError(f"{where}: brightness goes with turn_on")
    if kind == "wait":
        w = raw["wait"]
        if isinstance(w, list):
            if len(w) != 2:
                raise VacationError(f"{where}.wait: a number of seconds or [min, max]")
            lo, hi = _seconds(w[0], f"{where}.wait"), _seconds(w[1], f"{where}.wait")
            if lo > hi:
                raise VacationError(f"{where}.wait: min > max")
            return (lo, hi)
        return _seconds(w, f"{where}.wait")
    if kind in ("open", "close"):
        return Step(kind, _entities(raw[kind], f"{where}.{kind}", ("cover",)))
    ents = _entities(raw[kind], f"{where}.{kind}")
    brightness = None
    if "brightness" in raw:
        if any(not e.startswith("light.") for e in ents):
            raise VacationError(f"{where}.brightness: lights only")
        brightness = int(raw["brightness"])
        if not 1 <= brightness <= 100:
            raise VacationError(f"{where}.brightness: 1 to 100 (%)")
    return Step(kind, ents, brightness)


def _scenario(raw: Any, where: str) -> Scenario:
    if not isinstance(raw, dict):
        raise VacationError(f"{where}: expected a mapping")
    unknown = sorted(set(map(str, raw)) - _SCENARIO_KEYS)
    if unknown:
        raise VacationError(f"{where}: unknown key(s) {', '.join(unknown)}")
    name = str(raw.get("name") or "").strip()
    if not name:
        raise VacationError(f"{where}: missing 'name'")
    if ("at" in raw) == ("sun" in raw):
        raise VacationError(f"{where} ({name}): either at (HH:MM) or sun (sunrise / sunset)")
    at = _time_of_day(raw["at"], f"{where}.at") if "at" in raw else None
    sun = None
    if "sun" in raw:
        sun = str(raw["sun"])
        if sun not in SUN_EVENTS:
            raise VacationError(f"{where}.sun: sunrise or sunset, got {sun!r}")
    elif "offset" in raw:
        raise VacationError(f"{where}.offset: goes with sun")
    offset = _seconds(raw.get("offset", 0), f"{where}.offset", allow_negative=True)
    rnd = _seconds(raw.get("random", 0), f"{where}.random")
    days: tuple[int, ...] = tuple(range(7))
    if "days" in raw:
        dl = raw["days"] if isinstance(raw["days"], list) else [raw["days"]]
        try:
            days = tuple(sorted({DAYS.index(str(d).lower()[:3]) for d in dl}))
        except ValueError:
            raise VacationError(f"{where}.days: among {', '.join(DAYS)}") from None
        if not days:
            raise VacationError(f"{where}.days: at least one day")
    steps_raw = raw.get("steps")
    if not isinstance(steps_raw, list) or not steps_raw:
        raise VacationError(f"{where}.steps: expected a list of steps")
    steps = tuple(_step(s, f"{where}.steps[{i}]") for i, s in enumerate(steps_raw))
    if not any(isinstance(s, Step) for s in steps):
        raise VacationError(f"{where}.steps: only waits")
    return Scenario(name=name, at=at, sun=sun, offset=offset, random=rnd, days=days, steps=steps)


def parse_vacation(raw: Any) -> Vacation:
    """vigie.yaml `vacation:` -> Vacation (absent: no scenario)."""
    if raw is None:
        return Vacation()
    if not isinstance(raw, dict):
        raise VacationError("vacation: expected a mapping")
    unknown = sorted(set(map(str, raw)) - {"when", "scenarios"})
    if unknown:
        raise VacationError(f"vacation: unknown key(s) {', '.join(unknown)}")
    when_raw = raw.get("when", [ARMED_VACATION])
    when = tuple(str(w) for w in (when_raw if isinstance(when_raw, list) else [when_raw]))
    bad = [w for w in when if w not in ARMED_STATES]
    if bad or not when:
        raise VacationError(f"vacation.when: armed states among {', '.join(ARMED_STATES)}")
    sc_raw = raw.get("scenarios") or []
    if not isinstance(sc_raw, list):
        raise VacationError("vacation.scenarios: expected a list")
    scenarios = tuple(_scenario(s, f"vacation.scenarios[{i}]") for i, s in enumerate(sc_raw))
    names = [s.name for s in scenarios]
    if len(set(names)) != len(names):
        raise VacationError("vacation.scenarios: two scenarios with the same name")
    return Vacation(when=when, scenarios=scenarios)


# --------------------------------------------------------------------------- planning

SunFn = Callable[[str, date], Optional[datetime]]  # (sunrise | sunset, day) -> its moment, None if none


def _rng(day: date, name: str, what: str) -> _random.Random:
    return _random.Random(f"{day.isoformat()}|{name}|{what}")


def scenario_start(sc: Scenario, day: date, sun: SunFn, tz: tzinfo) -> Optional[datetime]:
    """When the scenario starts on that day (its random shift included), or None (not that weekday, no sun event)."""
    if day.weekday() not in sc.days:
        return None
    if sc.at is not None:
        base = datetime.combine(day, sc.at, tzinfo=tz)
    else:
        ev = sun(str(sc.sun), day)
        if ev is None:
            return None
        base = ev + timedelta(seconds=sc.offset)
    if sc.random:
        base += timedelta(seconds=_rng(day, sc.name, "start").randint(-sc.random, sc.random))
    return base


def plan_day(vac: Vacation, day: date, sun: SunFn, tz: tzinfo) -> list[Planned]:
    """Every step of every scenario starting on `day`, in time order (a step after a wait may fall on the next day)."""
    out: list[Planned] = []
    for sc in vac.scenarios:
        t = scenario_start(sc, day, sun, tz)
        if t is None:
            continue
        for i, st in enumerate(sc.steps):
            if isinstance(st, Step):
                out.append(Planned(when=t, scenario=sc.name, day=day, index=i, step=st))
            elif isinstance(st, tuple):
                t += timedelta(seconds=_rng(day, sc.name, f"wait{i}").randint(st[0], st[1]))
            else:
                t += timedelta(seconds=st)
    out.sort(key=lambda p: (p.when, p.scenario, p.index))
    return out


def plan_around(vac: Vacation, now: datetime, sun: SunFn) -> list[Planned]:
    """The steps still to come, from the scenarios of yesterday (a long wait past midnight), today and
    tomorrow: what to schedule now (again at midnight and after a restart)."""
    tz = now.tzinfo
    assert tz is not None
    today = now.date()
    steps = [p for d in (today - timedelta(days=1), today, today + timedelta(days=1))
             for p in plan_day(vac, d, sun, tz) if p.when > now]
    steps.sort(key=lambda p: (p.when, p.scenario, p.index))
    return steps


def describe(step: Step) -> str:
    """A step for the journal: « on 100 %: light.a, light.b »."""
    what = {"turn_on": "on", "turn_off": "off", "open": "opened", "close": "closed"}[step.kind]
    pct = f" {step.brightness} %" if step.brightness is not None else ""
    return f"{what}{pct}: {', '.join(step.entities)}"
