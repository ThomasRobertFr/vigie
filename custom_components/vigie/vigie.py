"""Vigie runtime: the class that feeds the engine and executes its commands.

Each topic is a mixin in its own module (listeners, journal, sirens, cameras, cloud,
privacy, tts, testing); this module keeps setup, start/stop, handle() and _execute().

`handle()` passes the engine's commands through the filters, in this order: the rehearsal (drill.py), the
silent alarm and visits (core.split_silent), the alert groups' gate (core.GroupGate), sounds off
(core.split_muted).

Executing commands:
- Timers run first. Messages, blinds and "every light off" run in the background; the rest in order
  (tag-based notifications must not reorder), each given up after 20 s so a slow service never holds up
  the next ones. Sirens are bounded per target instead, never cut short (sirens.py).
- Arming away runs in the background (it may wait for the disarm).
- A siren "on" or camera LEDs whose turn comes after the engine stopped wanting them (a disarm handled
  meanwhile) are dropped.
- Background tasks (`_spawn`: checks, person checks, capture, uploads, privacy) journal their crash and
  are cancelled when HA stops. A crashed person check sends the "LLM unavailable" notification.

After a restart, the state saved in the Store comes back without reacting (no new bypass alert), and the
cameras that answer pings are watched again, silently. A delay running at the stop goes on: a countdown
gets at least 30 s, an exit delay over during the stop arms, a trigger time over goes back to armed.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Any, Callable, Optional

from homeassistant.const import (
    EVENT_HOMEASSISTANT_STARTED,
    EVENT_HOMEASSISTANT_STOP,
    EVENT_STATE_CHANGED,
)
from homeassistant.core import CoreState, Event, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.storage import Store

from .cameras import CamerasMixin
from .capture import CamState, CaptureMixin
from .cloud import CloudMixin
from .const import (
    COMMAND_TIMEOUT,
    HISTORY_SIZE,
    LLM_CALLS_SIZE,
    SESSION_EVENTS_MAX,
    SESSIONS_SIZE,
    SYSTEM_EVENTS_SIZE,
    SIGNAL_UPDATE,
    STORAGE_KEY,
    BACKFILL_PARALLEL,
    UPLOAD_PARALLEL,
)
from .core import (
    QUIET_OFF,
    Quiet,
    AlarmChanged,
    CodeCheck,
    DISARMED,
    PENDING,
    visit_can_start,
    TRIGGERED,
    drill_notify,
    CARD_EVENT,
    CaptureIndex,
    LiveHub,
    siren_rooms,
    COUNTDOWN_TAG,
    FULL_NIGHT,
    AllLightsOff,
    ArmAway,
    ArmNight,
    CameraLeds,
    CancelTimer,
    CheckCameras,
    CheckGarden,
    Chime,
    ClearNotification,
    CloseBlinds,
    Command,
    Config,
    Disarm,
    Engine,
    GardenSiren,
    GroupGate,
    VisitorWatch,
    GroupPost,
    LightOff,
    LightOn,
    Notify,
    PersonCheck,
    Presence,
    Privacy,
    RecordEvent,
    Say,
    SessionManager,
    SirensOff,
    SirensOn,
    StartCapture,
    StartTimer,
    StopCapture,
    Summarize,
    TriggerAlarm,
    UploadRecent,
    WelcomeLight,
    light_watched,
    split_silent,
    split_muted,
)
from .core.clients import Drive, VisionClient
from .core.notify import platform_data
from .incident import IncidentMixin
from .journal import JournalMixin
from .leds import LedsMixin
from .listeners import ListenersMixin
from .privacy import PrivacyMixin
from .purge import PurgeMixin
from .recordings import RecordingsMixin
from .sirens import SirensMixin
from .testing import TestingMixin
from .doors import DoorsMixin
from .tts import TtsMixin
from .util import _is_light_event, _read_json
from .whatsapp import WhatsAppMixin
from .card import CardMixin
from .drill import DrillMixin
from .household import HouseholdMixin
from .vacation import VacationMixin

_LOGGER = logging.getLogger(__package__)


class Vigie(ListenersMixin, JournalMixin, SirensMixin, LedsMixin, PurgeMixin, DoorsMixin, RecordingsMixin, CamerasMixin, CaptureMixin,
            CloudMixin, IncidentMixin, PrivacyMixin, TtsMixin, TestingMixin, WhatsAppMixin, DrillMixin,
            CardMixin, HouseholdMixin, VacationMixin):
    """Runtime: feeds the engine and executes its commands."""

    def __init__(self, hass: HomeAssistant, cfg: Config) -> None:
        self.hass = hass
        self.cfg = cfg
        self.loaded_at = time.time()  # Vigie's start (the Setup tab: sensors that haven't spoken since)
        self.engine = Engine(cfg)
        self.codes = CodeCheck(cfg.alarm.codes)  # the panel's codes and lockout (alarm_control_panel.py)
        self._saved_alarm: Optional[dict] = None  # the alarm's state in the Store, for start()
        self.google_pin = ""  # Google Home's PIN (secrets.yaml google_assistant.pin_secret; alarm_control_panel.py)
        self.sounds_on = False  # the sirens really sound (Vigie tools › Settings); kept in Vigie's Store
        self.camera_loud = True  # the camera speakers' alarm sound: loud, else quiet (Settings); in the Store
        self.house_privacy = False  # guests: every camera private while disarmed, else none (switch.vigie_privacy); in the Store
        # Off, the silent alarm (the alarm still goes off, records, checks, uploads and notifies the owner, but
        # nothing is seen or heard in the house; not the mute, sounds_on) or a visit (silent too, and nothing sets
        # the alarm off: Engine.set_visitor). Changed by journal.set_quiet only; in the Store.
        self.quiet = Quiet()
        self.waha = None  # the WhatsApp bridge's client (whatsapp.py), if configured
        self._saved_visit: Optional[dict] = None
        self.visitor_watch = VisitorWatch(off_after=cfg.visitors.off_after)  # the visitors' devices (household.py)
        self._resident_states: dict[str, Optional[str]] = {}
        self._visitor_timer: Optional[Callable[[], None]] = None
        self._visitor_lock = asyncio.Lock()  # one visitor decision at a time (household.py)
        self._vacation_handles: dict[str, Callable[[], None]] = {}  # the presence simulation's steps to come (vacation.py)
        self._vacation_ctx: deque = deque(maxlen=100)  # the contexts of its service calls (not a human sign)
        self.wa_stats: dict = {"day": "", "sent": 0, "failed": 0, "last_ok": None, "last_error": None,
                               "last_in": None, "ok": None, "status": None, "status_text": "", "checked": None}
        self._wa_gate = GroupGate()  # the alert groups' rule (core.GroupGate)
        self.drill: Optional[dict] = None  # the alarm rehearsal running (drill.py)
        self._card_at = 0.0  # the last NFC card tap handled (card.py)
        self._drill_leftover: Optional[dict] = None  # one interrupted by a restart (its shutters to close)
        self.last_summary: Optional[dict] = None  # the incident's latest summary (incident.py)
        self._summarizing = False
        self._timers: dict[str, Callable[[], None]] = {}
        self._unsubs: list[Callable[[], None]] = []
        self._checking_garden = False
        self._automation_ctx: dict[str, str] = {}  # context id -> automation entity (recent runs)
        self.presence: dict[str, Any] = {}  # room -> PresenceSensor (binary_sensor platform)
        self.sessions = SessionManager(max_sessions=SESSIONS_SIZE, max_events_per_session=SESSION_EVENTS_MAX,
                                       max_system_events=SYSTEM_EVENTS_SIZE)  # arm sessions + outside-session events
        self.history: dict[str, deque] = {r: deque(maxlen=HISTORY_SIZE) for r in cfg.cameras}  # per camera, by age (purge.py)
        self.last_check: Optional[dict] = None  # last camera check: room -> result
        self.llm_calls: deque = deque(maxlen=LLM_CALLS_SIZE)  # every vision model call (panel)
        self.prompts: dict[str, str] = {}  # prompt hash -> text (the calls refer to it)
        self._cams: dict[str, CamState] = {}  # per camera: request queue, failures, stats, latest images
        self.live = LiveHub()  # the panels subscribed to new live images (vigie/live/subscribe)
        # per zone: the journal's events that happened there (core/area.py), rebuilt from the journal
        self.area_events: dict[str, deque] = {r: deque(maxlen=HISTORY_SIZE) for r in cfg.zones}  # every zone's
        self.sessions.on_record = self._area_record
        self._capture: Optional[dict] = None  # the capture, always running once HA runs (capture.py)
        self._capture_pending: Optional[tuple] = None  # an incident asked for before the capture started
        self._capture_wait = False  # the capture waits for HA to run
        self.capture_index = CaptureIndex()  # the capture's images on disk, per camera (the panel's timelines)
        self._purging = False  # the hourly purge runs (purge.py)
        self._measuring = False  # the storage measurement runs (purge.py)
        self.storage_stats: Optional[dict] = None  # disk use per retention category (purge.measure_storage), not persisted
        self._incident_files: dict[str, set[str]] = {}  # incident folder -> the file names in its Drive folder
        self._reports: dict[str, dict] = {}  # incident folder -> its report's Drive id, last content hash, failures
        self._last_frame: dict[str, tuple[str, float]] = {}  # room -> (last check image, time)
        self._trusted_at: dict[str, float] = {}  # room -> last images of a trusted detection
        self._store = Store(hass, 1, STORAGE_KEY)
        self.vision: Optional[VisionClient] = None  # None: no vision model, nothing to check
        self.drive: Optional[Drive] = None
        self._upload_sem = asyncio.Semaphore(UPLOAD_PARALLEL)  # live uploads
        self._backfill_sem = asyncio.Semaphore(BACKFILL_PARALLEL)  # the incident's backfill and report
        self._upload_refresh: Optional[Callable[[], None]] = None  # a panel refresh due (throttled)
        self._siren_lock = asyncio.Lock()  # sirens on/off/chime never interleave (disarm during a trigger)
        self._sounding: dict[str, object] = {}  # camera speaker -> its alarm sound's token (sirens.py)
        self._sound_timers: dict[str, Callable[[], None]] = {}  # speaker -> the end of a timed alarm sound
        self._sound_played: dict[str, float] = {}  # speaker -> monotonic of its last play (watchdog)
        self._speaker_locks: dict[str, asyncio.Lock] = {}  # one message at a time per speaker
        # Today's Gemini use and Drive uploads (panel); reset at the first call of a new day.
        self.llm_stats: dict = {"day": "", "models": {}, "last_error": None}
        self.uploads: dict = {"day": "", "ok": 0, "failed": 0, "bytes": 0, "last_ok": None, "last_error": None}
        self._stuck: dict[str, Callable[[], None]] = {}
        self._ping_rooms: dict[str, str] = {}  # ping entity -> room
        self._siren_keys: dict[str, str] = {}  # a siren's entity (NEO alarm switch, siren.*) -> siren key
        self._person_rooms: dict[str, str] = {}  # zone sensor with `check` -> its zone
        self._privacy_tasks: dict[str, asyncio.Task] = {}  # per camera: its sequence running or run last
        self._privacy_want: dict[str, tuple] = {}  # per camera: (on, away) being applied or applied last
        self._leds_task: Optional[asyncio.Task] = None  # camera LEDs being switched (leds.py)
        self._leds_want: Optional[bool] = None  # applied last
        self.door_events: dict[str, deque] = {r: deque(maxlen=HISTORY_SIZE) for r in cfg.zones}  # doors.py, every zone's
        self._door_busy: set[str] = set()  # cameras taking a door burst (doors.py)
        self._door_last: dict[str, dict] = {}  # zone -> its latest door event (later contacts join it)
        self._person_busy: set[str] = set()  # cameras whose person check is taking its pictures
        self._rec_seen: dict[str, set[str]] = {}  # camera -> recording files already turned into events
        self._scanning_recordings = False
        self._frame_tried: set[str] = set()  # clips a frame was already asked from (this run)
        self._incident_saved: Optional[str] = None  # incident id last written to the Store
        self._last_trigger_reason = ""
        self._save_handle: Optional[Callable[[], None]] = None  # the Store write due (journal._save)
        self._save_at = 0.0  # monotonic: when it is due
        self._tasks: set[asyncio.Task] = set()  # background tasks (_spawn), cancelled when HA stops
        self._checking_rooms: set[str] = set()  # cameras whose check is running (cameras.py)

    # ------------------------------------------------------------------ setup
    @callback
    def stop(self) -> None:
        """HA stopping: no timer, listener or background task carries on half-way through the shutdown;
        the journal goes to the Store's final write."""
        for unsub in [*self._unsubs, *self._timers.values(), *self._stuck.values(), *self._sound_timers.values()]:
            unsub()
        self._sound_timers.clear()
        self._sounding.clear()  # the sound itself ends with HA (it streams it)
        if self._visitor_timer is not None:
            self._visitor_timer()
            self._visitor_timer = None
        self._vacation_stop()
        self._capture = None
        for task in list(self._tasks):  # captures, checks, uploads, privacy, LEDs...
            task.cancel()
        self._unsubs.clear()
        self._timers.clear()
        self._stuck.clear()
        self.save_final()

    async def setup_clients(self) -> None:
        session = async_get_clientsession(self.hass)
        v = self.cfg.vision
        self.vision = VisionClient(session, v.provider, v.api_key, v.url) if v.provider else None
        if self.cfg.drive.credentials:
            try:
                creds = await self.hass.async_add_executor_job(_read_json, self.cfg.drive.credentials)
                self.drive = Drive(session, creds, self.cfg.drive.folder)
            except Exception as err:  # noqa: BLE001 - no Drive: Vigie works, without off-site copies
                _LOGGER.error("vigie: Drive disabled: %s", err)
                self.uploads["last_error"] = {"t": time.time(), "file": "", "error": f"Drive disabled: {err}"}

    def start(self) -> None:
        hass, cfg = self.hass, self.cfg
        # pings first: resume() monitors the cameras that answer
        self._ping_rooms = {c.ping: room for room, c in cfg.cameras.items() if c.ping}
        for ent, room in self._ping_rooms.items():
            pst = hass.states.get(ent)
            if pst is not None and pst.state in ("on", "off"):
                self.engine.cam_up[room] = pst.state == "on"
        self._siren_keys = {s.entity: k for k, s in cfg.sirens.items()}
        for ent, key in self._siren_keys.items():
            sst = hass.states.get(ent)
            if sst is not None and sst.state != "unknown":
                self.engine.siren_up[key] = sst.state != "unavailable"
        # The alarm: the contacts' states first (auto-bypass if the exit delay ended while stopped), then the
        # state saved in the Store, its delay going on; an alarm going off when HA stopped is picked up again.
        for ent in [*cfg.main_doors, *cfg.other_contacts]:
            cst = hass.states.get(ent)
            if cst is not None:
                self.engine.contact_changed(ent, None, cst.state)
        resume_cmds: list[Command] = self.engine.restore_alarm(self._saved_alarm)
        resume_cmds += self.engine.resume_visit(self._saved_visit)  # its capture goes on into the same record
        self._on_session_alarm(None, self.engine.state, self.engine.alarm_attributes(), startup=True,
                               bypass_labels=[self.cfg.label(e) for e in self.engine.bypassed])
        contacts = list(cfg.main_doors) + list(cfg.other_contacts)
        self._unsubs.append(async_track_state_change_event(hass, contacts, self._on_contact))
        # entrance light: after dark = the sun's elevation under entrance_light.dark_below
        if cfg.entrance_light.light:
            sun = hass.states.get(cfg.entrance_light.sun)
            self.engine.dark = bool(sun and cfg.entrance_light.is_dark(sun.state, sun.attributes.get("elevation")))
            self._unsubs.append(async_track_state_change_event(hass, [cfg.entrance_light.sun], self._on_sun))
        self._start_recordings()
        self._start_capture_index()
        self._start_purge()
        self._start_whatsapp()
        self._start_drill()
        self._spawn(self.capture_sync(), "capture")  # all the time, once HA runs
        # garden (optional external trigger; normally the person check starts the watch)
        if cfg.garden.trigger:
            self._unsubs.append(async_track_state_change_event(hass, [cfg.garden.trigger], self._on_garden))
        # tampering: camera pings, internet; lights
        if self._ping_rooms:
            self._unsubs.append(async_track_state_change_event(hass, list(self._ping_rooms), self._on_ping))
        if self._siren_keys:  # the sirens' availability (Zigbee2MQTT's for the NEOs)
            self._unsubs.append(async_track_state_change_event(hass, list(self._siren_keys), self._on_siren))
        # the camera speakers' alarm sound: played again if it stops by itself (sirens.py)
        speakers = sorted(set(cfg.sound_speakers()))
        if speakers:
            self._unsubs.append(async_track_state_change_event(hass, speakers, self._on_speaker))
        if cfg.tamper.internet_ping:
            st = hass.states.get(cfg.tamper.internet_ping)
            if st is not None and st.state in ("on", "off"):
                self.engine.internet_up = st.state == "on"
            self._unsubs.append(async_track_state_change_event(hass, [cfg.tamper.internet_ping], self._on_internet))
        self._unsubs.append(hass.bus.async_listen(EVENT_STATE_CHANGED, self._on_state_changed,
                                                  event_filter=_is_light_event))
        self._unsubs.append(hass.bus.async_listen("automation_triggered", self._on_automation))
        # person check
        self._person_rooms = {ent: s.zone for ent, s in cfg.check_sensors().items()}
        if self._person_rooms:
            self._unsubs.append(async_track_state_change_event(hass, list(self._person_rooms), self._on_person))
        # automatic arming (the residents) and visitor mode (the visitors' devices)
        self._household_listen()
        self._vacation_start()  # the presence simulation while away (vacation.py)
        for at, fn in ((cfg.night.at, self.engine.night_time), (cfg.night.wake_at, self.engine.wake_time)):
            if at:
                h, m = (int(x) for x in at.split(":"))
                self._unsubs.append(async_track_time_change(hass, self._time_cb(fn), hour=h, minute=m, second=0))
        # Daily Drive test upload: a broken token is found before an incident needs it.
        if self.drive:
            @callback
            def _daily_drive_test(_now: Any) -> None:
                self._spawn(self.drive_test(notify=False), "daily Drive test")

            self._unsubs.append(async_track_time_change(hass, _daily_drive_test, hour=12, minute=0, second=0))
        # countdown notification buttons
        self._unsubs.append(hass.bus.async_listen("mobile_app_notification_action", self._on_notif_action))
        if cfg.visitors.card:  # the visitor card's event (card.py): whoever can fire it silences the house
            self._unsubs.append(hass.bus.async_listen(CARD_EVENT, self._on_card))

        @callback
        def _stopping(_event: Event) -> None:
            self.stop()

        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stopping)

        async def _on_started() -> None:
            if self.quiet.visit and not visit_can_start(self.engine.state):
                # A visit flag with the house disarmed (an older Store, or a stop between a disarm and the visit's
                # end): nothing would set the alarm off at the next arming. Ended now.
                await self.set_quiet(QUIET_OFF, source=self.cfg.t("journal.visit_why_disarmed", who="?"))
            if resume_cmds:  # after startup: cameras, TTS and covers must be there
                if self.engine.state in (PENDING, TRIGGERED):
                    await self._log(f"♻️ alarm still going off after a restart: resuming {self.engine.incident}"
                                    if self.engine.incident else "♻️ countdown in progress after a restart: capture started",
                                    detail=False)
                await self.handle(resume_cmds)
            await self._precache_tts()
            self.visitors_sync()  # after the Store and the alarm's state: a restart mid-visit changes nothing

        if hass.state is CoreState.running:
            hass.async_create_task(_on_started())
        else:
            async def _started(_event: Event) -> None:
                await _on_started()

            hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _started)

    # ------------------------------------------------------------------ execution
    async def handle(self, cmds: list[Command]) -> None:
        if self.drill is not None:  # an alarm rehearsal: only its allow-list runs (drill.py)
            cmds = self._drill_filter(cmds)
        cmds = self._alarm_requests(cmds)
        if not cmds:
            return
        cmds, skipped = split_silent(cmds, self.quiet.silent)
        if skipped:
            await self._log("🤫 silent alarm, skipped: " + ", ".join(sorted({type(c).__name__ for c in skipped})))
        cmds, held = self._wa_gate.split(cmds, self._group_why_not())
        for post, why in held:
            await self._group_held(post, why)  # a journal line; the test chat in the background
        run, muted = split_muted(cmds, self.sounds_on)
        # Timers first (instant, and a slow action must not delay the next check), in their order.
        for cmd in run:
            if isinstance(cmd, (StartTimer, CancelTimer)):
                await self._safe(self._execute, cmd)
        for cmd in muted:
            await self._safe(self._log_muted, cmd)
        for cmd in run:
            if isinstance(cmd, (Say, CloseBlinds, AllLightsOff)):
                # TTS takes seconds: in the background, one message at a time per speaker (in order).
                # Blinds and lights: a slow cover or light group never delays the checks behind them.
                self._spawn(self._safe(self._execute, cmd), type(cmd).__name__)
            elif isinstance(cmd, (SirensOn, SirensOff, Chime, GardenSiren)):
                await self._safe(self._execute, cmd)  # bounded per target (sirens._each); never cut short
            elif not isinstance(cmd, (StartTimer, CancelTimer)):
                await self._safe(self._execute, cmd, timeout=COMMAND_TIMEOUT)
        if self.engine.incident != self._incident_saved:
            self._incident_saved = self.engine.incident
            self._save(1)  # an incident started or ended: on disk at once (restart resume)
        self.refresh()

    def _alarm_requests(self, cmds: list[Command]) -> list[Command]:
        """The engine's own TriggerAlarm / Disarm / ArmAway / ArmNight are carried out by it now, its commands
        following each one. The requests stay in the list, for the journal lines."""
        out: list[Command] = []
        for c in cmds:
            out.append(c)
            if isinstance(c, (TriggerAlarm, Disarm, ArmAway, ArmNight)):
                out += self._alarm_requests(self.engine.request(c, by="Vigie"))
        return out

    async def alarm_request(self, action: str, mode: Optional[str] = None, by: Optional[str] = None,
                            reason: str = "") -> None:
        """Arm, disarm or trigger from outside the engine (the panel entity, WhatsApp).
        A rehearsal running ends first: the request then finds the engine disarmed, as the house is."""
        if self.drill is not None:
            self._drill_abort(f"{action} requested by {by or 'Home Assistant'}")
        e = self.engine
        if action == "disarm":
            cmds = e.disarm(by)
        elif action == "arm" and mode:
            cmds = e.arm(mode, by)
        elif action == "trigger":
            if self.quiet.visit:  # nothing sets the alarm off during a visit: asking for it ends the visit first
                await self.set_quiet(QUIET_OFF, source=by or reason or "Home Assistant")
            cmds = e.trigger(reason)
        else:
            return
        if not cmds:
            await self._log(f"🛡️ {action}{' ' + mode if mode else ''} by {by or '?'}: nothing to do "
                            f"(alarm {e.state}{', a visit going on' if e.visitor else ''})", detail=False)
        await self.handle(cmds)

    @callback
    def _alarm_changed(self, cmd: AlarmChanged) -> None:
        """The alarm changed state: the session journal, visitors, vacation, the Store, the entities."""
        attrs = dict(cmd.attrs)
        if cmd.new == PENDING:
            attrs["open_labels"] = self._labels(attrs.get("open_sensors"))
        if cmd.new == TRIGGERED and cmd.reason:
            self._last_trigger_reason = cmd.reason
        self._on_session_alarm(cmd.old, cmd.new, attrs, bypass_labels=[self.cfg.label(e) for e in self.engine.bypassed])
        if cmd.new == DISARMED and self.quiet.visit:  # someone disarmed (a resident's code, coming home): the visit is over
            self._spawn(self.set_quiet(QUIET_OFF, source=self.cfg.t("journal.visit_why_disarmed",
                                                                 who=self.engine.changed_by or "?")), "visit end")
        self.visitors_sync()
        self.vacation_alarm_changed(cmd.old, cmd.new)
        self._save(1)  # the alarm's state and its deadline: on disk at once (restart)
        self.refresh()

    def _run(self, cmds: list[Command]) -> None:
        """The engine's commands, from an event callback: in the background, through `_spawn`."""
        if cmds:
            self._spawn(self.handle(cmds), "commands")

    def _spawn(self, coro: Any, what: str, on_error: Optional[Callable[[], Any]] = None) -> asyncio.Task:
        """A background task whose crash is journalled (and handled by on_error), never lost."""
        async def run() -> None:
            try:
                await coro
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                _LOGGER.exception("vigie: %s crashed", what)
                await self._log(f"⚠️ {what} crashed: {type(err).__name__} {err}", detail=False)
                if on_error is not None:
                    try:
                        await on_error()
                    except Exception:  # noqa: BLE001
                        _LOGGER.exception("vigie: error handler of %s failed", what)

        task = self.hass.async_create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _safe(self, fn: Callable, cmd: Command, timeout: Optional[float] = None) -> None:
        try:
            async with asyncio.timeout(timeout):
                await fn(cmd)
        except TimeoutError:
            if timeout is None:  # the command's own timeout, not ours
                _LOGGER.exception("vigie: %s failed", cmd)
                return
            _LOGGER.error("vigie: %s still running after %s s, going on with the next command", cmd, timeout)
            await self._log(f"⚠️ {type(cmd).__name__} took over {timeout} s: next commands run anyway", detail=False)
        except Exception:  # noqa: BLE001 - one failing action must not stop the others
            _LOGGER.exception("vigie: %s failed", cmd)

    async def _execute(self, cmd: Command) -> None:
        if isinstance(cmd, StartTimer):
            self._cancel(cmd.name)
            self._timers[cmd.name] = async_call_later(self.hass, cmd.seconds, self._timer_cb(cmd.name))
        elif isinstance(cmd, CancelTimer):
            self._cancel(cmd.name)
        elif isinstance(cmd, Say):
            await self._log(f"🔊 {cmd.speaker}: \"{cmd.text}\"")  # every 15-30 s: not on the timelines
            async with self._speaker_locks.setdefault(cmd.speaker, asyncio.Lock()):
                await self._say(cmd.speaker, cmd.text)
        elif isinstance(cmd, Chime):
            await self._log(f"🔔 chime {cmd.siren}",
                            rooms=[s.zone if (s := self.cfg.sirens.get(cmd.siren)) else None])
            async with self._siren_lock:
                await self._siren_sound(cmd.siren, "chime")
        elif isinstance(cmd, SirensOff):
            async with self._siren_lock:
                await self._sirens_off()
        elif isinstance(cmd, SirensOn):
            async with self._siren_lock:
                # The engine is the truth: a disarm handled while this batch waited (its SirensOff already
                # sent) must not be followed by sirens set to ring for minutes.
                if not self.engine.sirens_on:
                    await self._log(f"🚨 sirens ({cmd.group}) not started: no longer wanted", detail=False)
                    return
                await self._log(f"🚨 sirens ({cmd.group})", detail=False, rooms=siren_rooms(self.cfg, cmd.group))
                await self._sirens_on(cmd.group)
        elif isinstance(cmd, CloseBlinds):
            await self._log("🪟 closing all blinds")
            await self.hass.services.async_call("cover", "close_cover",
                                                target={"entity_id": self.cfg.blinds}, blocking=True)
        elif isinstance(cmd, CheckCameras):
            # In the background: snapshots + Gemini take ~10-20 s, must not block the rest.
            self._spawn(self.check_cameras(cmd), "camera check")
        elif isinstance(cmd, CheckGarden):
            self._spawn(self._check_garden(), "garden check")
        elif isinstance(cmd, WelcomeLight):
            self._spawn(self._welcome_light(cmd.entity), "entrance light")
        elif isinstance(cmd, CameraLeds):
            if cmd.on == self.engine.leds:  # else a later batch already changed it
                self.request_leds(cmd.on)
        elif isinstance(cmd, GardenSiren):
            await self._log(f"🌳 garden alarm sound ({cmd.seconds} s)", detail=False, rooms=[self.cfg.garden.zone])
            async with self._siren_lock:
                await self._garden_siren(cmd.seconds)
        elif isinstance(cmd, LightOn):
            await self._log(f"💡 turning on {cmd.entity}", rooms=[self._contact_room(cmd.entity)])
            await self.hass.services.async_call("light", "turn_on", target={"entity_id": cmd.entity},
                                                blocking=True)
        elif isinstance(cmd, LightOff) and not cmd.tamper:
            await self._log(f"💡 turning off {cmd.entity} (turned on by Vigie)", rooms=[self._contact_room(cmd.entity)])
            await self.hass.services.async_call("light", "turn_off", target={"entity_id": cmd.entity},
                                                blocking=True)
        elif isinstance(cmd, LightOff):
            self.sessions.record_event({
                "kind": "tamper",
                "event": "light_on",
                "entity": cmd.entity,
                "room": self._contact_room(cmd.entity),  # its zone (core/area.py)
                "alarm": self.engine.state,
            })
            await self._log(f"💡 turning off {cmd.entity} (switched on during the alarm)")
            await self.hass.services.async_call("light", "turn_off", target={"entity_id": cmd.entity},
                                                blocking=True)
        elif isinstance(cmd, AllLightsOff):
            lights = sorted(st.entity_id for st in self.hass.states.async_all("light")
                            if st.state == "on" and light_watched(self.cfg, st.entity_id))
            await self._log(f"💡 turning off every light ({len(lights)} on)" + (f": {', '.join(lights)}" if lights else ""),
                            rooms=[self._contact_room(x) for x in lights])
            if lights:
                await self.hass.services.async_call("light", "turn_off", target={"entity_id": lights}, blocking=True)
        elif isinstance(cmd, AlarmChanged):
            self._alarm_changed(cmd)
        elif isinstance(cmd, TriggerAlarm):
            self._last_trigger_reason = cmd.reason
            await self._log(f"🚨 triggering the alarm: {cmd.reason}", detail=False)  # done: _alarm_requests
        elif isinstance(cmd, Notify):
            await self._notify(cmd.title, cmd.message, cmd.data)
        elif isinstance(cmd, RecordEvent):
            self.sessions.record_event(dict(cmd.event))
        elif isinstance(cmd, PersonCheck):
            # A crash must fail visibly: the "LLM unavailable" notification, as when Gemini is down.
            self._spawn(self._person_check(cmd.room, cmd.mode, sensor=cmd.sensor), f"person check {cmd.room}",
                        on_error=lambda c=cmd: self.handle(self.engine.person_result(c.room, c.mode, None, 1)))
        elif isinstance(cmd, Presence):
            sensor = self.presence.get(cmd.room)
            if sensor is not None:
                await self._log(f"🧍 presence confirmed: {cmd.room}" + (f" ({cmd.reason})" if cmd.reason else ""),
                                detail=False)
                sensor.pulse()
            else:  # the engine counted it already: the pulse is only history
                await self._log(f"🧍 presence confirmed: {cmd.room} (no presence sensor loaded)", detail=False)
        elif isinstance(cmd, ClearNotification):
            await self._notify("", "clear_notification", {"tag": cmd.tag})
        elif isinstance(cmd, Disarm):
            await self._log("🔓 disarming")  # done: _alarm_requests
        elif isinstance(cmd, ArmAway):
            await self._log("🚶 arming away" + (" (\"Je pars\" button)" if cmd.notify else " (departure detected)"))
            if cmd.notify:  # done (_alarm_requests): the exit delay is known
                await self._armed_away_notify(self.engine.delay if self.engine.state == "arming" else None)
        elif isinstance(cmd, ArmNight):
            await self._log("🌙 arming night mode")  # done: _alarm_requests
        elif isinstance(cmd, StartCapture):
            await self.start_capture(cmd.folder)  # spawns one loop per camera: returns at once
        elif isinstance(cmd, StopCapture):
            await self.stop_capture()
        elif isinstance(cmd, Privacy):
            self.request_privacy(cmd.on, cmd.away)
        elif isinstance(cmd, Summarize):
            self._spawn(self.summarize(cmd.incident), "incident summary")
        elif isinstance(cmd, GroupPost):
            self._spawn(self.group_post(cmd), "WhatsApp post")  # in order: group_post holds a lock
        elif isinstance(cmd, UploadRecent):
            self._spawn(self.upload_recent(cmd.folder, cmd.seconds), "past-hour upload")
        else:  # a command type the HA layer doesn't know: never dropped silently
            _LOGGER.error("vigie: no handler for %s", cmd)
            await self._log(f"⚠️ no handler for {type(cmd).__name__}", detail=False)

    async def _welcome_light(self, entity: str) -> None:
        """A main door opened after dark: the room light, unless something is already on there."""
        st = self.hass.states.get(entity)
        if st is not None and st.state == "on":
            return
        await self._log(f"💡 entrance door opened after dark: turning on {entity}", detail=False,
                        rooms=[self._contact_room(entity)])
        await self.hass.services.async_call("light", "turn_on", target={"entity_id": entity}, blocking=True)

    async def mark_closed(self, entity: str) -> None:
        """A contact shown open whose "closed" Zigbee packet was lost: closed in HA's state only.

        Nothing is sent to the sensor. Its next report (the real opening) sets it open again,
        a normal off -> on that Vigie reacts to. on -> off itself triggers nothing."""
        st = self.hass.states.get(entity)
        if st is None or st.state != "on":
            await self._log(f"🚪 {self.cfg.label(entity)}: not open, nothing to mark closed")
            return
        self.hass.states.async_set(entity, "off", dict(st.attributes))
        await self._log(f"🚪 {self.cfg.label(entity)} marked closed by hand (its \"closed\" packet was lost)")

    async def _armed_away_notify(self, delay: Any) -> None:
        await self._notify(self.cfg.t("journal.armed_away_title"),
                           self.cfg.t("journal.armed_away_delay", delay=int(delay)) if delay
                           else self.cfg.t("journal.armed_away"), {"tag": COUNTDOWN_TAG, "timeout": 60})

    def _cancel(self, name: str) -> None:
        unsub = self._timers.pop(name, None)
        if unsub:
            unsub()

    async def _log_muted(self, cmd: Command) -> None:
        if isinstance(cmd, Say):
            what = f"\"{cmd.text}\" on {cmd.speaker}"
        elif isinstance(cmd, SirensOn):
            night = ", ".join(z.name for z in self.cfg.zones.values() if z.night == "full")
            what = "the sirens " + (f"for the night ({night})" if cmd.group == FULL_NIGHT else "(all)")
        elif isinstance(cmd, GardenSiren):
            what = f"the garden alarm sound ({cmd.seconds} s)"
        else:
            what = str(cmd)
        await self._log(f"🔇 muted, would have played: {what}", detail=False)
        await self._notify(self.cfg.t("journal.muted_title"), self.cfg.t("journal.muted", what=what),
                           {"tag": "vigie_muted", "level": "low"})

    @callback
    def refresh(self) -> None:
        """Entities and the panel: the engine state may have changed."""
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    async def _notify(self, title: str, message: str, data: Optional[dict] = None) -> None:
        if self.drill is not None and title:  # an alarm rehearsal: marked, its own tags, no buttons
            n = drill_notify(Notify(title, message, data or {}))
            title, data = n.title, n.data
        payload = {"title": title, "message": message,
                   "data": platform_data(data or {}, self.cfg.notify.critical)}  # Android + iOS (core/notify.py)
        for target in self.cfg.notify.targets:
            domain, name = target.split(".", 1)
            await self.hass.services.async_call(domain, name, payload, blocking=False)
