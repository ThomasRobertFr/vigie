"""The Vigie panels: admin-only sidebar pages in an iframe, both www/panel.html (assembled with its
style and scripts, www/panel.css and www/js/*.js, by core/page.py).

"Vigie" is the main page (cameras, journal, situation); "Vigie tools" opens the
same page with `?view=tools` (tabs: setup, settings, monitoring, tests).

The page borrows the frontend's websocket connection
(`window.parent.hassConnection`): it calls `vigie/state`, `vigie/image` (a live image of a camera the capture doesn't take) and services,
subscribes to `vigie/live/subscribe` (each new live image, pushed) and listens to `vigie_event` bus events. The page is served with `no-store`: editing it only
needs a page reload.

Websocket commands (all admin-only):
- `vigie/state`: everything the page shows. `hours` widens the camera histories to the timeline's
  window; `since` / `until`, a chosen period instead. Its sessions carry their incident spans
  (`core.incident_spans`) and `visits` the visit spans.
- `vigie/live/subscribe`, `vigie/image` (a camera's live image through Vigie's queue, served from memory
  by `/api/vigie/image/…` with signed URLs), `vigie/capture_images` (one camera's capture around a
  moment, for its timeline).
- `vigie/llm_calls` (the call log, on demand), `vigie/settings`, `vigie/settings_set`, `vigie/set_flag`,
  `vigie/set_quiet`, `vigie/google_pin_set` (the Settings section; core/settings.py).
- `vigie/setup`: the Setup tab (core/setup.py): the zones and roles of vigie.yaml with each entity's live
  state, what each part does per mode, and the problems seen now. Never a code, key or chat id.
- `vigie/doc`: README.md, for the **?** button (www/js/docs.js renders it with marked and mermaid from the
  jsDelivr CDN, pinned with integrity hashes since the page holds an admin connection).

The page follows HA's current theme (same-origin iframe: `applyTheme()` reads the frontend's colours and
font) and embeds its icons, so it works without internet.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import probatio as vol  # HA's voluptuous (it installs probatio under that name too)
from aiohttp import web
from homeassistant.components import frontend, websocket_api
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.core import HomeAssistant, callback
from homeassistant.util.yaml import Secrets, load_yaml

from .const import CONFIG_FILE, DOMAIN, PAGE_URL, PANEL_URL, TOOLS_PANEL_URL
from .core.config import MAX_TIMELINE_HOURS, parse_config
from .core.const import VIGIE_ALARM
from .core.google_mirror import check_pin, set_secret
from .core.page import assemble_page
from .core.samples import sample_kinds
from .core.service_options import message_speakers
from .core.sessions import is_recording
from .core.settings import apply_settings, available, check_settings, set_yaml_values, settings_values
from .core.setup import entities as setup_entities, setup_view
from .core.sessions import recent_incidents
from .core.visit import QUIET_MODES, QUIET_OFF
from .util import contact_area

WWW_DIR = Path(__file__).parent / "www"
DOC_FILE = Path(__file__).parent / "README.md"
BROWSE_HISTORY = 3000  # events sent for a camera whose past the panel is browsing (◀ ▶)


class PanelPage(HomeAssistantView):
    """The page itself. No data in it (that comes over the websocket), so no auth."""

    url = PAGE_URL
    name = "vigie:panel"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        hass = request.app["hass"]
        html = await hass.async_add_executor_job(assemble_page, WWW_DIR)
        return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-store"})


class LiveImage(HomeAssistantView):
    """A camera's latest image in Vigie's memory (`vigie/image` signs its URL). `stamp` only makes
    each image's URL unique (browser caching); the image served is that kind's latest."""

    url = "/api/vigie/image/{room}/{kind}/{stamp}"
    name = "api:vigie:image"
    requires_auth = True

    async def get(self, request: web.Request, room: str, kind: str, stamp: str) -> web.Response:
        vigie = request.app["hass"].data.get(DOMAIN)
        img = vigie.panel_image_bytes(room, kind) if vigie is not None and kind in ("direct", "hd") else None
        if img is None:
            return web.Response(status=404)
        return web.Response(body=img, content_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=600"})


def async_setup_panel(hass: HomeAssistant) -> None:
    hass.http.register_view(PanelPage())
    hass.http.register_view(LiveImage())
    frontend.async_register_built_in_panel(
        hass,
        component_name="iframe",
        sidebar_title="Vigie",
        sidebar_icon="mdi:shield-home-outline",
        frontend_url_path=PANEL_URL,
        config={"url": PAGE_URL},
        require_admin=True,
        update=True,
    )
    frontend.async_register_built_in_panel(
        hass,
        component_name="iframe",
        sidebar_title="Vigie tools",
        sidebar_icon="mdi:shield-search",
        frontend_url_path=TOOLS_PANEL_URL,
        config={"url": f"{PAGE_URL}?view=tools"},
        require_admin=True,
        update=True,
    )
    websocket_api.async_register_command(hass, ws_state)
    websocket_api.async_register_command(hass, ws_llm_calls)
    websocket_api.async_register_command(hass, ws_capture_images)
    websocket_api.async_register_command(hass, ws_image)
    websocket_api.async_register_command(hass, ws_live_subscribe)
    websocket_api.async_register_command(hass, ws_settings)
    websocket_api.async_register_command(hass, ws_settings_set)
    websocket_api.async_register_command(hass, ws_set_flag)
    websocket_api.async_register_command(hass, ws_set_quiet)
    websocket_api.async_register_command(hass, ws_doc)
    websocket_api.async_register_command(hass, ws_setup)
    websocket_api.async_register_command(hass, ws_google_pin_set)


def _history(events, doors, areas, count: int, cutoff: float, until: float | None = None) -> list[dict]:
    """The last `count` camera events, door events and area events (core/area.py) together (◀ ▶ from
    the live image: the same kinds before the timeline's start as on it), plus every one between `cutoff`
    and `until` (the timeline; `until` None: up to now)."""
    both = sorted([*events, *doors, *areas], key=lambda e: e.get("t", 0))  # stable: a recording stays after the events that followed it
    hi = float("inf") if until is None else until
    first = max(0, len(both) - count) if count > 0 else len(both)
    return [e for i, e in enumerate(both) if i >= first or cutoff <= e.get("t", 0) <= hi]


def _zone_sensors(hass: HomeAssistant, cfg: Any, zone: str) -> list[dict]:
    """A zone's presence sensors for its card: {entity, kind, check, name, state…}; their pulses come from the
    recorder (the page asks history for its window)."""
    return [{"kind": s.kind, "check": s.check, **(_state(hass, s.entity) or {})} for s in cfg.zones[zone].sensors]


def _check_state(hass: HomeAssistant, cfg: Any, zone: str) -> dict | None:
    """The state of the zone's sensors that start its camera's check: one that is on, else the first; None
    without any (the page: "detecting", and what the camera watches)."""
    states = [_state(hass, s.entity) for s in cfg.zones[zone].sensors if s.check]
    return next((x for x in states if x and x.get("state") == "on"), states[0] if states else None)


def _zone_sirens(hass: HomeAssistant, cfg: Any, zone: str) -> list[dict]:
    """A zone's sirens for its card: {key (None for a speaker), kind, entity, state, since…}, in file order
    (the ones with an entity of their own first, then the speakers playing the alarm sound)."""
    z = cfg.zones[zone]
    return [*({"key": k, "kind": cfg.sirens[k].kind, **(_state(hass, cfg.sirens[k].entity) or {})} for k in z.sirens),
            *({"key": None, "kind": "speaker", **(_state(hass, e) or {})} for e in z.sound_speakers)]


def _state(hass: HomeAssistant, entity: str | None) -> dict | None:
    if not entity:
        return None
    st = hass.states.get(entity)
    if st is None:
        return {"entity": entity, "state": "missing"}
    return {"entity": entity, "state": st.state, "since": st.last_changed.timestamp(),
            "name": st.attributes.get("friendly_name", entity)}


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "vigie/state",
                                  vol.Optional("history", default=25): int,
                                  vol.Optional("browse", default=[]): [str],  # cameras whose past is browsed
                                  vol.Optional("hours"): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=MAX_TIMELINE_HOURS)),
                                  # the panel's period mode: every event since this time (overrides `hours`);
                                  # bounded by what is kept (retention.keep: 45 days)
                                  vol.Optional("since"): vol.Coerce(float),
                                  vol.Optional("until"): vol.Coerce(float),  # and up to this time (absent: now)
                                  vol.Optional("session_id"): vol.Any(None, str)})
@callback
def ws_state(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    vigie = hass.data[DOMAIN]
    cfg = vigie.cfg
    alarm = hass.states.get(VIGIE_ALARM)
    privacy = {c.key: c for c in cfg.privacy}
    # The camera timelines need every event of their window (panel.timeline_hours, the page's choice of
    # hours, or the start of its period).
    hours = msg.get("hours") or cfg.panel.timeline_hours
    cutoff = msg["since"] if msg.get("since") is not None else time.time() - hours * 3600
    cameras = []
    for room, cam in cfg.cameras.items():
        priv = privacy.get(room)
        cameras.append({
            "room": room,
            "image": cam.image,
            "hd": cam.hd, "night": cam.night, "capture": cam.capture, "check": cam.check,
            "images": vigie.camera_summary(room),  # request stats, backoff, latest image; `captured`: live images pushed, never asked
            "ping": _state(hass, cam.ping),
            "person": _check_state(hass, cfg, room),
            "sensors": _zone_sensors(hass, cfg, room),
            "presence": _state(hass, f"binary_sensor.vigie_presence_{room}") if room in vigie.presence else None,
            "history": _history(vigie.history.get(room, ()), vigie.door_events.get(room, ()),
                                vigie.area_events.get(room, ()),
                                max(msg["history"], BROWSE_HISTORY if room in msg["browse"] else 0), cutoff,
                                msg.get("until")),
            "privacy": None if priv is None else (_state(hass, priv.switch) or {}),
            "garden": room == cfg.garden.zone,
            "captures": vigie.captures_of(room),  # the stretches of capture images on disk: bands on the timeline
            "sirens": _zone_sirens(hass, cfg, room),
        })
    # the zones without a camera: a card with their doors, sirens and timeline (doors, area events), no picture
    zones = [{"room": key, "sirens": _zone_sirens(hass, cfg, key), "sensors": _zone_sensors(hass, cfg, key),
              "history": _history((), vigie.door_events.get(key, ()), vigie.area_events.get(key, ()),
                                  max(msg["history"], BROWSE_HISTORY if key in msg["browse"] else 0), cutoff,
                                  msg.get("until"))}
             for key, z in cfg.zones.items() if z.camera is None]

    contacts = [{**(_state(hass, e) or {}), "label": label, "main": e in cfg.main_doors, "area": contact_area(hass, cfg, e)}
                for e, label in [*cfg.main_doors.items(), *cfg.other_contacts.items()]]
    sid = msg.get("session_id")
    if sid == "system":
        session_detail = {"id": "system", "events": list(vigie.sessions.system_events)}
    elif sid and (sess := vigie.sessions.get_session(sid)) is not None:
        # the cameras' own recordings are session events for the incident report only: the journal and
        # its band keep them on the camera's timeline
        session_detail = {"id": sess["id"], "events": [e for e in sess.get("events", ()) if not is_recording(e)]}
    else:
        session_detail = None
    connection.send_result(msg["id"], {
        "engine": vigie.engine.snapshot(),
        "sounds_on": vigie.sounds_on,
        "camera_loud": vigie.camera_loud,
        "house_privacy": vigie.house_privacy,
        "quiet": {"mode": vigie.quiet.mode, "until": vigie.quiet.until},
        "drill": vigie.drill_state(),
        "summary": vigie.last_summary,
        "recent": recent_incidents(vigie.sessions.active, time.time()),  # the orange glow: incidents of the last 5 min
        "alarm": None if alarm is None else {
            "state": alarm.state, "since": alarm.last_changed.timestamp(),
            "delay": alarm.attributes.get("delay"),
            "bypassed_sensors": alarm.attributes.get("bypassed_sensors"),
            "changed_by": alarm.attributes.get("changed_by"),
        },
        "person": vigie.household_state(),  # header
        "internet": _state(hass, cfg.tamper.internet_ping),
        "cameras": cameras,
        "zones": zones,
        # every zone, in vigie.yaml's order (the cards'): its heading, and its sounds for the Tests tab
        "zone_info": [{"key": k, "name": z.name, "icon": z.icon, "outdoors": k == cfg.garden.zone, "chimes": list(z.sirens),
                       "say": bool(cfg.speakers_of(k)), "alarm": bool(z.sound_speakers)}
                      for k, z in cfg.zones.items()],
        "contacts": contacts,
        "sirens": {k: _state(hass, s.entity) or {} for k, s in cfg.sirens.items()},
        "last_check": vigie.last_check,
        "capture": vigie.capture_state(),
        "sessions": vigie.sessions.summaries(),
        "visits": list(vigie.sessions.visits),  # visitor-mode spans (period bar, timeline strips)
        "system_count": len(vigie.sessions.system_events),
        "session_detail": session_detail,
        "llm_stats": vigie.llm_stats,
        "uploads": vigie.uploads,
        "storage": vigie.storage_stats,
        "drive": vigie.drive is not None,
        "whatsapp": None if not cfg.whatsapp.enabled else {
            **vigie.wa_stats, "test": bool(cfg.whatsapp.test_chat), "visitor": len(cfg.whatsapp.visitor_chats),
            "alert": len(cfg.whatsapp.alert_chats)},
        "tests": {  # what the Tests tab offers
            "messages": {k: cfg.message(k, label=next(iter(cfg.main_doors.values()), cfg.t("journal.door_fallback"))) for k in cfg.messages},
            "speakers": message_speakers(cfg),
            "notifications": sample_kinds(cfg.language),
        },
        "config": {
            "timeline_hours": cfg.panel.timeline_hours,
            "llm": cfg.llm, "drive": bool(cfg.drive.folder), "garden": bool(cfg.garden.zone),
            # the Monitoring tab's Engine card: the settings it names when a stage is idle (no rule, only values)
            "engine": {
                "entry": cfg.alarm.entry, "lock": cfg.person_check.lock,
                "garden": {"level2_after": cfg.garden.level2_after, "alarm_after": cfg.garden.alarm_after,
                           "end_after": cfg.garden.end_after, "check_every": cfg.garden.check_every},
                "sustain": cfg.triggered.sustain, "night_sirens_for": cfg.night.sirens_for,
                "capture": {"cameras": len(cfg.capture.rooms), "every": cfg.capture.every,
                            "backfill": cfg.drive.backfill},
            },
        },
    })


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "vigie/llm_calls",
                                  vol.Optional("ids"): [str],
                                  vol.Optional("limit", default=60): int})
@callback
def ws_llm_calls(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """The Gemini call log (newest last): all, or the calls of one timeline event (`ids`), with
    their prompts. Separate from vigie/state, which the panel polls every 3 s."""
    vigie = hass.data[DOMAIN]
    calls = list(vigie.llm_calls)
    if "ids" in msg:
        wanted = set(msg["ids"])
        calls = [c for c in calls if c.get("id") in wanted]
    else:
        calls = calls[-msg["limit"]:]
    prompts = {c["prompt"]: vigie.prompts.get(c["prompt"], "") for c in calls if c.get("prompt")}
    connection.send_result(msg["id"], {"calls": calls, "prompts": prompts})


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "vigie/capture_images",
                                  vol.Required("room"): str,
                                  vol.Required("at"): vol.Coerce(float)})
@callback
def ws_capture_images(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """One camera's capture images around a moment (from the in-memory index, no disk access), by time:
    the panel browses them from a band on that camera's timeline, and asks again past either end."""
    vigie = hass.data[DOMAIN]
    if msg["room"] not in vigie.cfg.cameras:
        connection.send_error(msg["id"], "unknown_camera", msg["room"])
        return
    connection.send_result(msg["id"], vigie.capture_images(msg["room"], msg["at"]))


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "vigie/image", vol.Required("room"): str,
                                  vol.Optional("want", default="sd"): vol.In(("sd", "hd"))})
@websocket_api.async_response
async def ws_image(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """A camera's live image for the panel, through Vigie's queue (`Vigie.panel_image`): {kind, t,
    url} (a signed URL of `LiveImage`), or None when there is none. Asked only for a camera the capture
    doesn't take and that isn't private (the others' images are pushed, or there are none). "sd": a card;
    "hd": the camera opened in the viewer (an HD frame, asked again as soon as the previous one is shown)."""
    vigie = hass.data[DOMAIN]
    room = msg["room"]
    if room not in vigie.cfg.cameras:
        connection.send_error(msg["id"], "unknown_camera", f"no camera {room}")
        return
    got = await vigie.panel_image(room, msg["want"])
    if got is None:
        connection.send_result(msg["id"], None)
        return
    kind, t = got
    connection.send_result(msg["id"], {"kind": kind, "t": t, "url": _live_url(hass, connection, room, kind, t)})


def _live_url(hass: HomeAssistant, connection, room: str, kind: str, t: float) -> str:
    """A live image's URL (`LiveImage`), signed for 10 min with the panel's own token."""
    return async_sign_path(hass, f"/api/vigie/image/{room}/{kind}/{int(t * 1000)}", timedelta(minutes=10),
                           refresh_token_id=connection.refresh_token_id)


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "vigie/live/subscribe"})
@callback
def ws_live_subscribe(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """Every new live image, pushed as it is kept (`Vigie.live`, from `_fetch_now`): {room, kind, t, url}.
    First, each camera's images in memory up to LIVE_MAX_AGE old. A camera the capture takes (vigie/state's
    `images.captured`) gets nothing else: the panel never asks for it, and dims it when its pushes stop."""
    vigie = hass.data[DOMAIN]
    msg_id = msg["id"]

    @callback
    def _send(room: str, kind: str, t: float) -> None:
        connection.send_message(websocket_api.event_message(msg_id, {
            "room": room, "kind": kind, "t": t, "url": _live_url(hass, connection, room, kind, t)}))

    connection.subscriptions[msg_id] = vigie.live.add(_send)
    connection.send_result(msg_id)
    for room in vigie.cfg.cameras:
        for kind, t in vigie.live_newest(room):
            _send(room, kind, t)


# Settings whose label quotes a spoken message: in the configured language (core/lang/journal.py).


def _settings_result(vigie) -> dict:
    values = settings_values(vigie.cfg)
    return {"settings": [{"id": s.id, "group": s.group,
                          "label": s.label, "help": s.help, "lo": s.lo, "hi": s.hi,
                          "unit": s.unit, "step": s.step, "value": values[s.id]} for s in available(vigie.cfg)],
            "sounds_on": vigie.sounds_on, "camera_loud": vigie.camera_loud, "quiet": {"mode": vigie.quiet.mode, "until": vigie.quiet.until},
            "google": bool(vigie.cfg.google_pin_secret),
            "google_pin_set": bool(vigie.google_pin)}


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "vigie/settings"})
@callback
def ws_settings(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """The vigie.yaml settings the Vigie tools panel edits (running values), sounds and silent alarm."""
    connection.send_result(msg["id"], _settings_result(hass.data[DOMAIN]))


_SAVE_LOCK = asyncio.Lock()


def _rewrite_config(path: str, config_dir: str, changes: dict[str, Any]):
    """Executor: vigie.yaml with `changes` -> validated (whole file, secrets, every rule) -> written
    atomically. Returns the parsed Config of the new file. Raises on any problem (nothing written)."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    new_text = set_yaml_values(text, changes)
    fd, tmp = tempfile.mkstemp(prefix=".vigie-", suffix=".yaml", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(new_text)
        parsed = parse_config(load_yaml(tmp, Secrets(Path(config_dir))))
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
    return parsed


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "vigie/settings_set", vol.Required("changes"): dict})
@websocket_api.async_response
async def ws_settings_set(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """Write settings to vigie.yaml (comments kept) and apply them live: only the editable fields
    are taken from the new file, anything else that differs in it waits for a restart."""
    vigie = hass.data[DOMAIN]
    try:
        old = settings_values(vigie.cfg)
        changes = {k: v for k, v in check_settings(msg["changes"]).items() if old[k] != v}
        if not changes:
            connection.send_result(msg["id"], {**_settings_result(vigie), "changed": [], "restart_needed": False})
            return
        async with _SAVE_LOCK:
            parsed = await hass.async_add_executor_job(_rewrite_config, hass.config.path(CONFIG_FILE),
                                                       hass.config.config_dir, changes)
            vigie.cfg = apply_settings(vigie.cfg, parsed)
            vigie.engine.cfg = vigie.cfg
    except Exception as err:  # noqa: BLE001 - a bad value, a bad file: nothing changed
        connection.send_error(msg["id"], "invalid", str(err))
        return
    txt = ", ".join(f"{k} {old[k]} → {v}" for k, v in changes.items())
    await vigie._log(f"⚙️ settings (Vigie tools): {txt}", detail=False)
    vigie.refresh()
    if vigie.cfg.panel.on_save:  # e.g. commit the file (a versioned config)
        domain, name = vigie.cfg.panel.on_save.split(".", 1)
        hass.async_create_task(hass.services.async_call(
            domain, name, {"message": f"vigie.yaml: {txt} (Vigie tools)"}, blocking=False))
    connection.send_result(msg["id"], {**_settings_result(vigie), "changed": list(changes),
                                       "restart_needed": parsed != vigie.cfg})


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "vigie/set_flag",
                                  vol.Required("flag"): vol.In(["sounds", "camera_loud"]),
                                  vol.Required("on"): bool})
@websocket_api.async_response
async def ws_set_flag(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """Sounds (the sirens really sound) and the camera alarm sound (loud or quiet): Vigie's own settings, kept in
    its Store."""
    vigie = hass.data[DOMAIN]
    if msg["flag"] == "sounds":
        if vigie.sounds_on != msg["on"]:
            vigie.set_sounds(msg["on"])
            await vigie._log("🔊 sounds on: the sirens really sound" if msg["on"]
                             else "🔇 sounds off: the sirens are only logged and notified", detail=False)
            vigie.refresh()
    elif msg["flag"] == "camera_loud":
        if vigie.camera_loud != msg["on"]:
            vigie.set_camera_loud(msg["on"])
            await vigie._log(f"🔊 camera alarm sound: {'loud' if msg['on'] else 'quiet'} ({vigie.sound_url()})",
                             detail=False)
            vigie.refresh()
    connection.send_result(msg["id"], _settings_result(vigie))


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "vigie/set_quiet", vol.Required("mode"): vol.In(QUIET_MODES),
                                  vol.Optional("minutes"): vol.All(int, vol.Range(5, 1440))})
@websocket_api.async_response
async def ws_set_quiet(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """Off, the silent alarm or a visit; `minutes`: it ends by itself then (the panel's 1 / 2 / 3 h)."""
    vigie = hass.data[DOMAIN]
    on = msg["mode"] != QUIET_OFF
    until = time.time() + msg["minutes"] * 60 if on and msg.get("minutes") else None
    if not await vigie.set_quiet(msg["mode"], until=until, source=vigie.cfg.t("journal.source_panel")):
        connection.send_error(msg["id"], "not_armed", "The alarm is disarmed: no visit needed")
        return
    connection.send_result(msg["id"], _settings_result(vigie))


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "vigie/setup"})
@callback
def ws_setup(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """The Setup view (core/setup.py): vigie.yaml's zones and roles with every entity's live state, what each
    does per mode, and the problems seen now."""
    vigie = hass.data[DOMAIN]
    states = {}
    for e in setup_entities(vigie.cfg):
        st = _state(hass, e)
        if st and st["state"] != "missing":
            states[e] = {k: v for k, v in st.items() if k != "entity"}
    connection.send_result(msg["id"], setup_view(vigie.cfg, states, {"sounds_on": vigie.sounds_on,
                                                                     "quiet": vigie.quiet.mode,
                                                                     "loaded_at": vigie.loaded_at,
                                                                     "wa_chats": vigie.wa_stats.get("chats")}))


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "vigie/doc"})
@websocket_api.async_response
async def ws_doc(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """README.md (the overview, with its diagrams), for the panel's "?" pop-up."""
    try:
        text = await hass.async_add_executor_job(DOC_FILE.read_text, "utf-8")
    except OSError as err:
        connection.send_error(msg["id"], "not_found", f"{DOC_FILE}: {err}")
        return
    connection.send_result(msg["id"], {"markdown": text})




def _write_text(path: str, text: str) -> None:
    """Executor: write `path` atomically, keeping its permissions (secrets.yaml)."""
    mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o600
    fd, tmp = tempfile.mkstemp(prefix=".vigie-", suffix=".yaml", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def _read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _google_runtime_pin(hass: HomeAssistant) -> str | None:
    """The PIN Google Assistant checks right now (its YAML config, as last loaded)."""
    for entry in hass.config_entries.async_entries("google_assistant"):
        conf = getattr(entry, "runtime_data", None)
        if conf is not None and hasattr(conf, "secure_devices_pin"):
            return str(conf.secure_devices_pin or "")
    return None


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "vigie/google_pin_set", vol.Required("pin"): str})
@websocket_api.async_response
async def ws_google_pin_set(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """Google Home's alarm PIN, checked twice: by Google Assistant (`secure_devices_pin`) and by the mirror
    entity (`vigie.google_pin`). Both change together or neither: secrets.yaml is rewritten, Google
    Assistant's YAML reloaded and checked, then Vigie's copy changed; on any failure the old file is put
    back. The PIN is never logged, sent back or committed (secrets.yaml is not versioned)."""
    vigie = hass.data[DOMAIN]
    if not vigie.cfg.google_pin_secret:
        connection.send_error(msg["id"], "not_configured", "no google_assistant section in vigie.yaml")
        return
    path = hass.config.path("secrets.yaml")
    try:
        pin = check_pin(msg["pin"], [c.code for c in vigie.cfg.alarm.keypad_codes()])
    except ValueError as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    async with _SAVE_LOCK:
        if pin == vigie.google_pin and _google_runtime_pin(hass) == pin:
            connection.send_result(msg["id"], {**_settings_result(vigie), "changed": False})
            return
        try:
            old_text = await hass.async_add_executor_job(_read_text, path)
            await hass.async_add_executor_job(_write_text, path, set_secret(old_text, vigie.cfg.google_pin_secret, pin))
        except Exception as err:  # noqa: BLE001 - unreadable file, the key twice: nothing changed
            connection.send_error(msg["id"], "invalid", f"secrets.yaml not changed: {err}")
            return
        try:
            await hass.services.async_call("google_assistant", "reload", {}, blocking=True)
            if _google_runtime_pin(hass) != pin:
                raise RuntimeError("Google Assistant did not take the new PIN")
        except Exception as err:  # noqa: BLE001 - put everything back as it was
            await hass.async_add_executor_job(_write_text, path, old_text)
            try:
                await hass.services.async_call("google_assistant", "reload", {}, blocking=True)
            except Exception:  # noqa: BLE001 - it still has the old one in memory then
                pass
            connection.send_error(msg["id"], "failed", f"PIN not changed: {err}")
            return
        vigie.google_pin = pin
    await vigie._log("🔑 Google Home alarm PIN changed (Vigie tools)", detail=False)
    vigie.refresh()
    connection.send_result(msg["id"], {**_settings_result(vigie), "changed": True})
