"""The Setup view of the Vigie tools panel: vigie.yaml as the house it describes, and what each part of it
does in each alarm mode, with the problems that can be seen before anything happens.

`setup_view(cfg, states, runtime)` is pure: the HA layer passes the live state of every entity it names
(`entities(cfg)`) and Vigie's own flags. The page only turns the codes below into words (www/js/setup.js;
test_setup checks it has a label for each).

What a contact or a sensor does is not restated here: a throwaway Engine is put in each mode and sent the
event, and its answer is read (`_ask_engine`). The sirens use the engine's own `cfg.sirens_for` and
`cfg.entry_sirens`. So a change to the engine's rules shows here by itself.

Modes (MODES): "away" (armed away or vacation), "countdown" (an away entry countdown running), "night".

Effect codes (EFFECTS):
- contacts: "countdown" (starts the entry countdown), "alarm" (the alarm at once), "none" (nothing new);
- sensors, from the engine's PersonCheck: "check" (the vision model looks; "check_garden" in the garden zone),
  "believed" (trusted without the model: detect / trusted), "record" (pictures and a notification),
  "pictures" (pictures only), "trace" (no check: a mark on the timeline);
- sirens: "rings", "silent" (the night alarm leaves this zone out), "chime" (during the countdown), "none".

Nothing secret leaves here: codes by name only, no API key, chat id or Drive id."""

from __future__ import annotations

from typing import Any, Mapping, Optional

from .commands import PersonCheck
from .const import ARMED_AWAY, ARMED_NIGHT, ARMING, DISARMED, FULL_NIGHT, PENDING, TRIGGERED
from .engine import Engine

__all__ = ["setup_view", "entities", "ISSUE_LEVELS", "MODES", "EFFECTS", "ISSUES"]

MODES = ("away", "countdown", "night")
EFFECTS = ("countdown", "alarm", "none", "check", "check_garden", "believed", "record", "pictures", "trace",
           "rings", "silent", "chime")
ISSUES = ("missing", "unavailable", "unavailable_private", "unavailable_since_start", "open", "no_ping", "no_check",
          "zone_silent", "no_main_door", "no_sirens", "night_silent", "no_residents", "no_internet_ping",
          "sounds_off", "quiet_silent", "quiet_visit")

ISSUE_LEVELS = ("error", "warn", "info")
_BAD = ("unavailable",)  # "unknown" is normal for some (a TTS entity, an event sensor after a restart)
_HOME = ("home", "on")
BOOT_GRACE = 600  # s: a presence sensor unavailable since this soon after Vigie started may wait for its first event


def entities(cfg: Any) -> list[str]:
    """Every entity the Setup view shows a state for, in no particular order (no duplicates)."""
    out: list[str] = []
    for z in cfg.zones.values():
        cam = z.camera
        if cam is not None:
            out += [e for e in (cam.image, cam.hd, cam.ping, cam.led, cam.privacy_switch) if e]
        out += list(z.contacts) + [s.entity for s in z.sensors] + [cfg.sirens[k].entity for k in z.sirens]
        out += list(z.sound_speakers) + [s.entity for s in z.speakers]
    out += list(cfg.arming.residents) + list(cfg.visitors.devices)
    out += [e for e in (cfg.tts.entity, cfg.blinds, cfg.entrance_light.light, cfg.tamper.internet_ping,
                        cfg.garden.light, cfg.garden.spots) if e]
    return list(dict.fromkeys(out))


def _st(states: Mapping[str, Mapping[str, Any]], entity: Optional[str]) -> Optional[dict]:
    if not entity:
        return None
    st = states.get(entity)
    return {"entity": entity, **st} if st is not None else {"entity": entity, "state": "missing"}


def _engine_in(cfg: Any, mode: str) -> Engine:
    """A throwaway Engine armed away (and in its entry countdown for "countdown") or armed night."""
    eng = Engine(cfg, clock=lambda: 1e9)
    arm = ARMED_NIGHT if mode == "night" else ARMED_AWAY
    eng.alarm_changed(DISARMED, ARMING, {"arm_mode": arm})
    eng.alarm_changed(ARMING, arm, {"arm_mode": arm})
    if mode == "countdown":
        eng.alarm_changed(arm, PENDING, {"arm_mode": arm, "delay": cfg.alarm.entry, "open_sensors": {}})
    return eng


_CHECK_EFFECT = {"llm": "check", "detect": "believed", "trusted": "believed", "record": "record",
                 "evidence": "pictures"}


def _ask_engine(cfg: Any) -> dict[str, dict[str, str]]:
    """entity -> {mode: effect code}, for every contact and zone sensor: what the engine answers when it opens
    (a contact) or detects (a sensor with `check`) in each mode."""
    out: dict[str, dict[str, str]] = {}
    for mode in MODES:
        for e in [*cfg.main_doors, *cfg.other_contacts]:
            eng = _engine_in(cfg, mode)
            before = eng.state
            eng.contact_changed(e, "off", "on")
            out.setdefault(e, {})[mode] = ("alarm" if eng.state == TRIGGERED else
                                          "countdown" if eng.state == PENDING and before != PENDING else "none")
        for key, z in cfg.zones.items():
            for s in z.sensors:
                code = "trace"
                if s.check and key in cfg.cameras:
                    cmds = _engine_in(cfg, mode).person_detected(key, s.kind, s.check, s.entity)
                    pc = next((c for c in cmds if isinstance(c, PersonCheck)), None)
                    code = _CHECK_EFFECT.get(pc.mode, "pictures") if pc else "trace"
                    if code == "check" and key == cfg.garden.zone:
                        code = "check_garden"
                out.setdefault(s.entity, {})[mode] = code
    return out


def _zone(cfg: Any, key: str, states: Mapping[str, Mapping[str, Any]], asked: dict[str, dict[str, str]]) -> dict:
    z = cfg.zones[key]
    roles = [r for r, zone in (("entry", cfg.entry.zone), ("night", cfg.night.zone), ("garden", cfg.garden.zone))
             if zone == key]
    cam = z.camera
    privacy = next((p for p in cfg.privacy if p.key == key), None)
    camera = None if cam is None else {
        **(_st(states, cam.image) or {}),
        "hd": _st(states, cam.hd), "ping": _st(states, cam.ping), "led": _st(states, cam.led),
        "privacy": _st(states, privacy.switch if privacy else cam.privacy_switch),
        "capture": cam.capture, "check": cam.check, "summary": cam.summary,
    }
    night_keys, night_speakers = cfg.sirens_for(FULL_NIGHT)  # the night alarm's sirens (the engine's own list)
    chimes = cfg.entry_sirens()
    sirens = [{**(_st(states, cfg.sirens[k].entity) or {}), "kind": cfg.sirens[k].kind,
               "effects": {"away": "rings", "countdown": "chime" if k in chimes else "none",
                           "night": "rings" if k in night_keys else "silent"}} for k in z.sirens]
    sirens += [{**(_st(states, e) or {}), "kind": "speaker",
                "effects": {"away": "rings", "countdown": "none", "night": "rings" if e in night_speakers else "silent"}}
               for e in z.sound_speakers]
    return {
        "key": key, "name": z.name, "icon": z.icon, "area": z.area, "roles": roles, "night": z.night,
        "camera": camera,
        "contacts": [{**(_st(states, e) or {}), "label": cfg.label(e), "main": e in cfg.main_doors,
                      "effects": asked[e]} for e in z.contacts],
        "sensors": [{**(_st(states, s.entity) or {}), "kind": s.kind, "check": s.check, "stuck_reload": s.stuck_reload,
                     "effects": asked[s.entity]} for s in z.sensors],
        "sirens": sirens,
        "speakers": [{**(_st(states, s.entity) or {}), "volume": s.volume} for s in z.speakers],
    }


def _issues(cfg: Any, zones: list[dict], house: dict, states: Mapping[str, Mapping[str, Any]],
            runtime: Mapping[str, Any]) -> list[dict]:
    out: list[dict] = []

    def add(level: str, code: str, **kw: Any) -> None:
        out.append({"level": level, "code": code, **kw})

    if not runtime.get("sounds_on", True):
        add("warn", "sounds_off")
    quiet = runtime.get("quiet") or "off"
    if quiet != "off":
        add("warn" if quiet == "silent" else "info", f"quiet_{quiet}")
    private = {x["entity"] for z in zones if z["camera"] and (z["camera"]["privacy"] or {}).get("state") == "on"
               for x in [z["camera"], *z["sensors"]]}  # a camera's shutter closed: its own entities may go away
    loaded = runtime.get("loaded_at")
    boot = {s["entity"] for z in zones for s in z["sensors"]  # event sensors (some cameras'): unavailable until their first event
            if loaded and s.get("state") in _BAD and (s.get("since") or 0) <= loaded + BOOT_GRACE}
    zone_of = {x["entity"]: z["key"] for z in zones
               for x in [*([z["camera"], *z["camera"].values()] if z["camera"] else []), *z["contacts"], *z["sensors"], *z["sirens"], *z["speakers"]]
               if isinstance(x, dict) and "entity" in x}
    for e in entities(cfg):
        state = (states.get(e) or {}).get("state", "missing")
        where = {"zone": zone_of[e]} if e in zone_of else {}
        if state == "missing":
            add("error", "missing", entity=e, **where)
        elif state in _BAD:
            # since the start: still a warning (a dead sensor looks the same), with the first-detection hint
            level, code = (("info", "unavailable_private") if e in private else ("warn", "unavailable_since_start")
                           if e in boot else ("warn", "unavailable"))
            add(level, code, entity=e, **where)
    for z in zones:
        for c in z["contacts"]:
            if c.get("state") == "on":
                add("warn", "open", entity=c["entity"], zone=z["key"], label=c["label"])
        cam = z["camera"]
        if cam is not None and cam["ping"] is None:
            add("info", "no_ping", zone=z["key"])
        if cam is not None and not any(s["check"] for s in z["sensors"]):
            add("info", "no_check", zone=z["key"])
        if not z["sirens"] and (z["contacts"] or any(s["check"] for s in z["sensors"])):
            add("info", "zone_silent", zone=z["key"])
    if not cfg.main_doors:
        add("warn", "no_main_door")
    if not any(z["sirens"] for z in zones):
        add("warn", "no_sirens")
    elif not house["night"]["ringing"]:
        add("warn", "night_silent")
    if not cfg.arming.residents:
        add("info", "no_residents")
    if not cfg.tamper.internet_ping:
        add("info", "no_internet_ping")
    order = {lvl: i for i, lvl in enumerate(ISSUE_LEVELS)}
    return sorted(out, key=lambda i: order[i["level"]])


def setup_view(cfg: Any, states: Mapping[str, Mapping[str, Any]], runtime: Optional[Mapping[str, Any]] = None) -> dict:
    """The Setup view. `states`: entity -> {state, name, since} for every entity of `entities(cfg)` that
    exists (absent: missing); `runtime`: {sounds_on, quiet (off, silent, visit), loaded_at (Vigie's start, a
    timestamp)}."""
    runtime = runtime or {}
    asked = _ask_engine(cfg)
    zones = [_zone(cfg, k, states, asked) for k in cfg.zones]
    exit_ = {mode.removeprefix("armed_"): s for mode, s in cfg.alarm.exit.items()}
    house = {
        "residents": [{**(_st(states, e) or {}), "home": (states.get(e) or {}).get("state") in _HOME}
                      for e in cfg.arming.residents],
        "leave_after": cfg.arming.leave_after,
        "delays": {"exit": exit_, "entry": cfg.alarm.entry, "trigger_time": cfg.alarm.trigger_time,
                   "warnings": [w.before for w in cfg.entry.warnings or () if w.before < cfg.alarm.entry]},  # those said
        "night": {"at": cfg.night.at, "wake_at": cfg.night.wake_at, "zone": cfg.night.zone,
                  "sirens_for": cfg.night.sirens_for,  # the night alarm: once, these zones only, no sustain
                  "ringing": [z.key for z in cfg.zones.values()
                              if set(z.sirens) & set(cfg.sirens_for(FULL_NIGHT)[0])
                              or set(z.sound_speakers) & set(cfg.sirens_for(FULL_NIGHT)[1])]},
        "entry_zone": cfg.entry.zone,
        "garden": None if not cfg.garden.zone else {
            "zone": cfg.garden.zone, "light": _st(states, cfg.garden.light), "spots": _st(states, cfg.garden.spots),
            "level2_after": cfg.garden.level2_after, "alarm_after": cfg.garden.alarm_after},
        "codes": [{"name": c.name, "google": c.google, "visitor": c.visitor is not None} for c in cfg.alarm.codes],
        "notify": len(cfg.notify.targets),
        "tts": _st(states, cfg.tts.entity),
        "blinds": _st(states, cfg.blinds),
        "entrance_light": _st(states, cfg.entrance_light.light),
        "internet": _st(states, cfg.tamper.internet_ping),
        "vision": None if not cfg.llm else {"provider": cfg.vision.provider, "fast": list(cfg.vision.fast),
                                            "strong": list(cfg.vision.strong)},
        "drive": bool(cfg.drive.folder),
        "whatsapp": None if not cfg.whatsapp.enabled else {
            "alert": len(cfg.whatsapp.alert_chats), "visitor": len(cfg.whatsapp.visitor_chats),
            "test": bool(cfg.whatsapp.test_chat),
            "chats": runtime.get("wa_chats")},  # as WhatsApp named them at the last connection check
        "visitors": {"devices": len(cfg.visitors.devices), "card": cfg.visitors.card},
        "vacation": [s.name for s in cfg.vacation.scenarios],
        "language": cfg.language,
    }
    return {"zones": zones, "house": house, "issues": _issues(cfg, zones, house, states, runtime)}
