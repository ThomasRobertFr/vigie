"""Vigie's services (documented in services.yaml): one table of (name, schema, handler).

A handler takes the call's data and returns what to await (or None, for the instant ones). The table is
built at setup, since several schemas list the configured cameras, contacts, speakers or chats
(core/service_options.py); the same lists then fill services.yaml's selectors, so the developer tools offer
the installation's own keys. Every service is admin-only: a call from a non-admin user (a dashboard, the API, a
script they run) is refused; automations and Vigie's own calls carry no user and run.
"""

from __future__ import annotations

import inspect
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

import probatio as vol  # HA's voluptuous (it installs probatio under that name too)
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service, async_set_service_schema
from homeassistant.helpers.typing import VolSchemaType
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml import load_yaml

from .const import DOMAIN, SERVICE_TEST_SOUNDS
from .core import CheckCameras
from .core.report import CAPTURE_FOLDER_RE
from .core.service_options import describe, options

_LOGGER = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .vigie import Vigie


def _stamp() -> str:
    return dt_util.now().strftime("%Y%m%d_%H%M%S")


async def async_register_services(hass: HomeAssistant, vigie: Vigie) -> None:
    cfg = vigie.cfg
    opts = options(cfg)
    rooms = vol.All(cv.ensure_list, [vol.In(list(cfg.cameras))])
    apply = vol.Schema({vol.Optional("apply", default=False): cv.boolean})
    none = vol.Schema({})

    def check_cameras(d: dict) -> Any:
        r = tuple(d.get("rooms") or [k for k, c in cfg.cameras.items() if c.check])
        # A test incident id: the result never feeds a live incident (engine.human_seen).
        return vigie.check_cameras(CheckCameras(r, f"test_{_stamp()}", why="manual"))

    def privacy(d: dict) -> None:
        # without rooms: every camera at "off" (as at arming); at "on", every camera with house privacy on,
        # none without (as at a disarm); `all`: every camera either way
        vigie.request_privacy(d["on"], d["away"], [c.key for c in cfg.privacy] if d["all"] else d.get("rooms"))

    async def capture_test(d: dict) -> None:
        if vigie.incident_capture() is not None:
            await vigie._log("🧪 capture test refused: an incident's capture is running")
            return
        folder = f"test_{_stamp()}"
        await vigie.start_capture(folder, d.get("rooms"), seconds=d["seconds"])
        if d["backfill"]:  # as an incident's start: the last minutes to its folder too, timed in the journal
            vigie._spawn(vigie.upload_recent(folder, d["backfill"] * 60), "test backfill")

    async def incident_report(d: dict) -> None:
        # the incident report of a past (or running) incident, rebuilt now in its Drive folder
        folder = d["folder"]
        ok = await vigie.incident_report(folder, running=(vigie.incident_capture() or {}).get("folder") == folder)
        await vigie._log(f"📄 incident report {folder}: " + ("in its Drive folder" if ok else "failed (see the log)"),
                         detail=False)

    table: list[tuple[str, VolSchemaType, Callable[[dict], Any]]] = [
        (SERVICE_TEST_SOUNDS, vol.Schema({vol.Optional("targets", default=list): vol.All(
            cv.ensure_list, [vol.In(opts["test_sounds"]["targets"])])}),
         lambda d: vigie.test_sounds(d["targets"])),
        ("check_cameras", vol.Schema({vol.Optional("rooms"): rooms}), check_cameras),
        ("person_check", vol.Schema({vol.Required("room"): vol.In(list(cfg.cameras))}),
         lambda d: vigie._person_check(d["room"], "llm", why="manual")),
        # manual tests: inject an event into the engine (it reacts as to the real thing)
        ("simulate", vol.Schema({vol.Required("scenario"): vol.In(opts["simulate"]["scenario"]),
                                 vol.Optional("room"): vol.In(opts["simulate"]["room"]), vol.Optional("entity"): cv.entity_id}),
         lambda d: vigie.simulate(d["scenario"], d.get("room"), d.get("entity"))),
        ("mark_closed", vol.Schema({vol.Required("entity"): vol.In([*cfg.main_doors, *cfg.other_contacts])}),
         lambda d: vigie.mark_closed(d["entity"])),
        ("garden_check", none, lambda d: vigie._check_garden(why="manual")),
        ("privacy", vol.Schema({vol.Required("on"): cv.boolean, vol.Optional("away", default=False): cv.boolean,
                                vol.Optional("all", default=False): cv.boolean,
                                vol.Optional("rooms"): vol.All(cv.ensure_list, [vol.In([c.key for c in cfg.privacy])])}),
         privacy),
        ("capture_test", vol.Schema({vol.Optional("rooms"): rooms,
                                     vol.Optional("seconds", default=30): vol.All(int, vol.Range(10, 300)),
                                     vol.Optional("backfill", default=0): vol.All(int, vol.Range(0, 120))}),
         capture_test),
        ("incident_report", vol.Schema({vol.Required("folder"): vol.Match(CAPTURE_FOLDER_RE)}), incident_report),
        ("drive_test", none, lambda d: vigie.drive_test(notify=True)),
        ("drive_cleanup", apply, lambda d: vigie.drive_cleanup(apply=d["apply"])),
        ("purge", apply, lambda d: vigie.purge(apply=d["apply"])),
        ("test_message", vol.Schema({vol.Required("message"): vol.In(opts["test_message"]["message"]),
                                     vol.Required("speaker"): vol.In(opts["test_message"]["speaker"]),
                                     vol.Optional("volume", default=0.2): vol.All(vol.Coerce(float), vol.Range(0.05, 1.0))}),
         lambda d: vigie.test_message(d["message"], d["speaker"], d["volume"])),
        ("test_notification", vol.Schema({vol.Required("kind"): vol.In(opts["test_notification"]["kind"])}),
         lambda d: vigie.test_notification(d["kind"])),
        ("drill", vol.Schema({vol.Required("action"): vol.In(["start", "stop"]),
                              vol.Optional("minutes", default=3): vol.All(int, vol.Range(2, 10)),
                              vol.Optional("cheap", default=False): bool}),
         lambda d: vigie.drill_start(d["minutes"], d["cheap"]) if d["action"] == "start" else vigie.drill_stop("stopped by hand")),
        ("delete_session", vol.Schema({vol.Required("session_id"): cv.string, vol.Optional("pictures", default=False): bool}),
         lambda d: vigie.delete_session(d["session_id"], d["pictures"])),
        ("summary_test", none, lambda d: vigie.summarize(f"test_{_stamp()}", test=True)),
    ]
    if not cfg.llm:  # these ask the vision model
        table = [t for t in table if t[0] not in ("check_cameras", "person_check", "garden_check", "summary_test")]
    if not cfg.drive.folder:
        table = [t for t in table if t[0] not in ("drive_test", "drive_cleanup")]
    def vacation_run(d: dict) -> None:
        # in the background, returning nothing: a Task is awaitable, and the handler awaiting it would hold the
        # call open for the scenario's waits, and cancel the scenario if the caller gives up
        vigie._spawn(vigie.vacation_run(d["scenario"]), "vacation test")

    if scenarios := opts["vacation_run"]["scenario"]:
        table.append(("vacation_run", vol.Schema({vol.Required("scenario"): vol.In(scenarios)}), vacation_run))
    if cfg.whatsapp.enabled:
        if chats := opts["whatsapp_test"]["chat"]:
            # the test chat first (service_options.whatsapp_chats): the default is never an alert group
            table.append(("whatsapp_test", vol.Schema({vol.Optional("chat", default=chats[0]): vol.In(chats)}),
                          lambda d: vigie.whatsapp_test(d["chat"])))
        table += [
            ("whatsapp_check", none, lambda d: vigie.whatsapp_check(manual=True)),
            ("whatsapp_simulate", vol.Schema({vol.Optional("session"): cv.string}),
             lambda d: vigie.whatsapp_simulate(d.get("session"))),
        ]
    for name, schema, fn in table:
        async def handler(call: ServiceCall, fn: Callable[[dict], Any] = fn) -> None:
            res = fn(dict(call.data))
            if inspect.isawaitable(res):
                await res

        async_register_admin_service(hass, DOMAIN, name, handler, schema=schema)

    # services.yaml with this installation's choices in its selectors (after registering: HA keeps a description
    # only for a known service)
    try:
        doc = await hass.async_add_executor_job(load_yaml, str(Path(__file__).with_name("services.yaml")))
        for name, desc in describe(dict(doc or {}), cfg).items():  # type: ignore[arg-type]
            if hass.services.has_service(DOMAIN, name):
                async_set_service_schema(hass, DOMAIN, name, desc)
    except Exception:  # noqa: BLE001 - the services work without it; the UI then shows services.yaml as is
        _LOGGER.exception("vigie: services' descriptions not set")
