"""Vigie engine: the alarm's deterrence logic, with no Home Assistant imports.

The HA layer (`vigie.py` and its mixins) feeds it events (alarm state changes, contact
changes, person detections, pings, lights, timers firing) and executes the commands it
returns. Everything here is deterministic and unit-tested (`tests/vigie/test_engine.py`).

It is also the alarm itself: `arm`, `disarm` and `trigger` requests, the exit and entry delays, the
trigger time, the contacts and confirmed presences as alarm sensors, auto-bypass, and `restore_alarm` after
a restart. Every state change goes through `alarm_changed` (the rehearsal feeds it fake ones); the HA layer
routes the engine's own TriggerAlarm / Disarm / ArmAway / ArmNight back to it (`request`).

What it covers: the entry countdown (courtesy messages, chime, notification with
buttons), immediate alarm for the other contacts when away, bypassed sensors, the
alarm going off (sirens sustained by human signs, blinds, messages, camera checks,
snapshots from the countdown on) and its resumption after a restart, the person check, the garden escalation,
tampering signs, lights, automatic arming and camera privacy. Behaviour: docs/how-it-works.md.
"""

from __future__ import annotations

import math

import time as _time
from typing import Any, Callable, Optional, cast

from .commands import (
    AlarmChanged,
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
    Disarm,
    GardenSiren,
    GroupPost,
    LightOff,
    LightOn,
    Notify,
    PersonCheck,
    Presence,
    Privacy,
    RecordEvent,
    Say,
    SirensOff,
    SirensOn,
    StartCapture,
    StartTimer,
    StopCapture,
    Summarize,
    TriggerAlarm,
    UploadRecent,
    WelcomeLight,
)
from .config import Config, light_watched
from .whatsapp import disarmed_text, group_start_text
from .const import (
    ACTION_ARM_AWAY,
    ACTION_DISARM,
    ARM_MODES,
    ARMED_AWAY,
    ARMED_NIGHT,
    ARMED_STATES,
    ARMING,
    AWAY_MODES,
    COUNTDOWN_TAG,
    DISARMED,
    FULL_AWAY,
    GARDEN_SPEAKER,
    FULL_NIGHT,
    LOST_PREFIX,
    SIREN_LOST_PREFIX,
    NIGHT_MODES,
    PENDING,
    PRESENCE_PREFIX,
    T_ENTRY,
    T_EXIT,
    T_TRIGGER_END,
    T_GARDEN,
    T_GARDEN_WARN,
    T_INTERNET,
    T_WARNING_PREFIX,
    T_LEAVE,
    T_MESSAGE,
    T_NIGHT_STOP,
    T_GROUP_START,
    T_SUMMARY,
    T_TICK,
    T_CHECK,
    TRIGGERED,
    UNKNOWN_STATES,
    VISIT_PREFIX,
)
from .prompts import Verdict


VISIT_NOTIFY_EVERY = 60  # s: visitor mode notifies a person at most this often per room
SIREN_TICK = 30  # s: while the alarm goes off, the sirens' sustain and refresh are looked at this often
HUMAN_NOTIFY_EVERY = 25  # s: a person seen by the camera checks is notified at most this often per room
CHANGES_NOTIFY_EVERY = 120  # s: burglary signs (changes between images) are notified at most this often
LIGHTS_MESSAGE_EVERY = 60  # s: "lights off" is said at most this often while lights are switched on
RESUME_WINDOW = 3600  # s: an incident saved before a restart is resumed if it started less than this ago
RESUME_MIN_COUNTDOWN = 30.0  # s: a countdown resumed after a restart gets at least this much
LEGACY_MODES = {"armed_home": ARMED_NIGHT}  # an earlier name of the night mode, in a store saved by an older version
CHANGES_TEXT_MAX = 400  # characters of the burglary signs in one notification
TAMPER_TAGS = {"camera": "vigie_cam_", "siren": "vigie_siren_"}  # notification tag + camera zone / siren key
GARDEN_SEEN_MARGIN = 15  # s: a garden person counts as still there up to check_every + this after a sighting


def _sensors(attr: Any) -> list[str]:
    """open_sensors / bypassed_sensors: dict, list or None."""
    if not attr:
        return []
    if isinstance(attr, dict):
        return list(attr)
    if isinstance(attr, (list, tuple)):
        return [str(x) for x in attr]
    return []


class Engine:
    def __init__(self, cfg: Config, clock: Optional[Callable[[], float]] = None):
        self.cfg = cfg
        self.clock = clock or _time.time
        self.state: Optional[str] = None
        self.arm_mode: Optional[str] = None
        self.bypassed: list[str] = []
        # alarm going off
        self.incident: Optional[str] = None  # set while triggered
        self.incident_night = False
        self.incident_started = 0.0
        self.capture: Optional[str] = None  # folder of the snapshots, from the countdown on (= the incident id)
        self.saved_incident: Optional[dict] = None  # from the Store at startup; used by the first resume
        self.last_sign = 0.0
        self.strong_until = 0.0
        self.sirens_on = False
        self.sirens_sent_at = 0.0
        self.last_changes_notify = 0.0
        self.check_step = 0  # rounds since the last person seen (triggered.check_backoff)
        self.check_due = 0.0  # when the next round starts
        # garden
        self.garden_first: Optional[float] = None  # watch active while set
        self.garden_last = 0.0
        self.garden_level = 0
        self.garden_spots = False  # garden.spots turned on by the garden watch (turned off when it ends)
        # tampering
        self.cam_up: dict[str, bool] = {}  # last known ping state per room
        self.monitored: set[str] = set()  # cameras seen alive since arming
        self.lost: set[str] = set()
        self.siren_up: dict[str, bool] = {}  # Zigbee siren key -> available in HA (Zigbee2MQTT availability)
        self.sirens_monitored: set[str] = set()  # sirens seen alive since arming
        self.sirens_lost: set[str] = set()
        self.internet_up = True
        self.internet_reported = False  # "internet lost" was notified (its return goes to the journal)
        self.last_lights_message = 0.0
        # person check
        self.pc_locks: dict[str, float] = {}
        self.person_state: Optional[str] = None
        self.pc_trusted_notified: dict[str, float] = {}
        self.alert_rooms: set[str] = set()  # rooms whose person was already notified in this incident
        self.human_notified: dict[str, float] = {}  # room -> last "Personne vue" (camera check) of this incident
        # the WhatsApp alert groups: this incident is posted there (away, whatsapp configured)
        self.id_prefix = "incident_"  # "drill_" during an alarm rehearsal (its folders and journal stand apart)
        self.group_incident: Optional[str] = None  # incident id
        self.group_started = False  # its start message was posted (start_after s after the trigger)
        # entrance light, alert outputs
        self.dark = False  # sun elevation under entrance_light.dark_below (the HA layer follows sun.sun)
        self.disarmed_at: Optional[float] = None  # the alarm was last disarmed then
        self.leds = False  # camera LEDs on
        # A visit (visitor mode, set by the HA layer, only while armed): someone expected is in the house. The
        # alarm stays armed but nothing sets it off: doors and indoor person detections are recorded and count
        # as activity (the HA layer ends the visit `visit.idle` s after the last one). No Gemini, no garden
        # watch; the capture runs for the whole visit into its record (visit_record, its Drive folder); a person
        # is notified at most once per room per VISIT_NOTIFY_EVERY. Shown as armed_custom_bypass « Visite ».
        self.visitor = False
        self.visit_notified: dict[str, float] = {}  # room -> last "👋 Visite" notification
        self.visit_record: Optional[str] = None  # the visit's capture folder: visit_<date>_<time>, or the incident_
        #   folder of the countdown (or alarm) it took over
        self.visit_started: Optional[float] = None
        self.visit_last = 0.0  # last activity: a door or window, an indoor person detection
        # the alarm itself
        self.contacts_on: set[str] = set()  # contacts open now (auto-bypass at the end of the exit delay)
        self.changed_by: Optional[str] = None  # who armed or disarmed last (a code's name, an HA user)
        self.deadline: Optional[float] = None  # end of the running delay (exit, entry, trigger time)
        self.delay: Optional[float] = None  # its length
        self.open_sensors: dict[str, str] = {}  # what started the countdown

    # ---- helpers
    def _away(self) -> bool:
        return self.arm_mode in AWAY_MODES

    def _night(self) -> bool:
        return self.arm_mode in NIGHT_MODES

    def _counting(self) -> bool:
        """The entry countdown runs."""
        return self.state == PENDING

    def _entry_courtesy(self, delay: float) -> list[Command]:
        cfg = self.cfg
        out: list[Command] = [Say(cfg.entry.zone, cfg.message("welcome")),
                              *[Chime(k) for k in cfg.entry_sirens()]]
        for i, w in enumerate(cfg.entry.warnings or (), 1):  # those that still fit in this countdown
            if delay - w.before > 0:
                out.append(StartTimer(f"{T_WARNING_PREFIX}{i}", delay - w.before))
        return out

    def _cancel_all(self) -> list[Command]:
        return [CancelTimer(f"{T_WARNING_PREFIX}{i}") for i in range(1, len(self.cfg.entry.warnings or ()) + 1)]

    def _cancel_incident(self) -> list[Command]:
        return [CancelTimer(T_TICK), CancelTimer(T_CHECK), CancelTimer(T_MESSAGE), CancelTimer(T_NIGHT_STOP), CancelTimer(T_SUMMARY),
                CancelTimer(T_GROUP_START)]

    def _check_rooms(self) -> tuple:
        rooms = [k for k, c in self.cfg.cameras.items() if c.check and not (self.incident_night and c.night == "off")]
        return tuple(rooms)

    def _sirens_on(self, now: float) -> list[Command]:
        self.sirens_on = True
        self.sirens_sent_at = now
        return [SirensOn(FULL_NIGHT if self.incident_night else FULL_AWAY)]

    def _sustained(self, now: float) -> bool:
        return now - self.last_sign < self.cfg.triggered.sustain or now < self.strong_until

    def _new_id(self, now: float) -> str:
        return self.id_prefix + _time.strftime("%Y%m%d_%H%M%S", _time.localtime(now))

    def _summaries(self) -> bool:
        return bool(self.cfg.summary.every and self.cfg.llm)

    # ---- the WhatsApp alert groups (away only: at night the occupants are home)
    def _group_started(self) -> list[Command]:
        if not self.group_incident or self.group_started or self.state != TRIGGERED:
            return []
        self.group_started = True
        return [GroupPost(group_start_text(self.cfg), kind="start", incident=self.group_incident)]

    def _group_disarmed(self) -> list[Command]:
        """Disarmed by someone after the alert groups were told: they hear it is over. Back to armed at the
        end of the trigger time: nothing (nobody turned it off)."""
        out: list[Command] = ([GroupPost(disarmed_text(self.cfg), kind="disarmed", incident=self.group_incident)]
               if self.group_incident and self.group_started else [])
        self.group_incident, self.group_started = None, False
        return out

    def _group_timer(self, saved: Optional[dict] = None) -> list[Command]:
        """The alarm went off: the alert groups are told `whatsapp.start_after` s later (T_GROUP_START), if it
        is still going off, so a legitimate person who set it off can disarm it before they hear of it. After a
        restart (`saved`): the groups already told stay told; otherwise the message comes when it was due."""
        wa = self.cfg.whatsapp
        self.group_incident = self.incident if wa.enabled and not self.incident_night else None
        self.group_started = bool(self.group_incident and isinstance(saved, dict) and saved.get("group_started")
                                  and str(saved.get("id")) == self.incident)
        if not self.group_incident or self.group_started:
            return []
        return [StartTimer(T_GROUP_START, max(1.0, wa.start_after - (self.clock() - self.incident_started)))]

    def _alert_on(self, folder: str) -> list[Command]:
        """From the countdown on (the cameras first: before any siren): the capture to the incident's
        Drive folder (one folder for the countdown and the alarm that follows it), the last
        drive.backfill of images to that folder, and the cameras' LEDs. The summaries start at the
        trigger (`_summary_timer`). Safe to call again."""
        out: list[Command] = []
        if self.capture is None and self.cfg.capture.rooms:
            self.capture = folder  # alert_rooms is kept: the room whose confirmed person started it is notified
            out.append(StartCapture(folder))
            if self.cfg.drive.folder and self.cfg.drive.backfill:
                out.append(UploadRecent(folder, self.cfg.drive.backfill))
        return out + self._leds_on()

    def _alert_off(self) -> list[Command]:
        """The countdown or the alarm is over (disarmed, or back to armed)."""
        out: list[Command] = []
        self.alert_rooms = set()
        self.pc_trusted_notified = {}
        self.human_notified = {}
        if self.capture is not None and self.capture != self.visit_record:  # a visit's capture runs on
            self.capture = None
            out.append(StopCapture())
        return out + self._leds_off()

    def _summary_timer(self) -> list[Command]:
        """The Gemini summaries run while the alarm goes off (not during the countdown): the first one
        `summary.first_after` s after the trigger (the first camera checks have answered by then), then
        every `summary.every` s."""
        s = self.cfg.summary
        return [StartTimer(T_SUMMARY, min(s.first_after, s.every))] if self._summaries() and self.capture else []

    def _new_alert_rooms(self, rooms: list[str]) -> list[str]:
        """Rooms whose person isn't notified yet in this incident (and marks them notified). With
        summaries off, every room again after `trusted_notify_every` (the old behaviour)."""
        now = self.clock()
        if not self._summaries():
            every = self.cfg.person_check.trusted_notify_every
            new = [r for r in rooms if now - self.pc_trusted_notified.get(r, 0) >= every]
            for r in new:
                self.pc_trusted_notified[r] = now
            return new
        new = [r for r in rooms if r not in self.alert_rooms]
        self.alert_rooms.update(new)
        return new

    def _leds_on(self) -> list[Command]:
        if self.leds or not self.cfg.leds_for():
            return []  # already on (pending, then triggered), or no camera has a LED
        self.leds = True
        return [CameraLeds(True)]

    def _leds_off(self) -> list[Command]:
        if not self.leds:
            return []
        self.leds = False
        return [CameraLeds(False)]

    def _begin_incident(self, resumed: bool = False, saved: Optional[dict] = None) -> list[Command]:
        """The alarm goes off, or (`resumed`) is still going off when Vigie starts. `saved`: the incident in
        progress before the restart (same id, so the Drive folder continues); nothing usable (or older than
        1 h): a new one, as if just triggered. The sirens sound at night for what is left of night.sirens_for,
        away while sustained (always, at the trigger)."""
        cfg, now = self.cfg, self.clock()
        if resumed:
            self.capture = None  # a capture of before the restart is gone with it
        if not (resumed and self._load_incident(saved, now)):
            self.incident = self.capture or self._new_id(now)  # the countdown's folder, if there was one
            self.incident_night = self._night()
            self.incident_started = self.last_sign = now
            self.strong_until = 0.0
        self.last_changes_notify = 0.0
        self.sirens_on = False
        night_left = cfg.night.sirens_for - (now - self.incident_started)
        out: list[Command] = self._alert_on(cast(str, self.incident))  # the cameras first (set just above)
        if resumed:
            out.append(Notify(cfg.t("engine.resume_title"), cfg.t("engine.resume_body"),
                              {"tag": "vigie_resume", "level": "alarm"}))
        if night_left > 0 if self.incident_night else self._sustained(now):
            out += self._sirens_on(now)
        out += [*self._summary_timer(), *self._group_timer(saved)]
        if cfg.blinds:
            out.append(CloseBlinds())
        if self.incident_night:
            if not resumed:
                out.append(Say(cfg.night.zone, cfg.message("night_intrusion")))
            if night_left > 0:
                out.append(StartTimer(T_NIGHT_STOP, night_left))
        else:
            out += [*self._intrusion_messages(), StartTimer(T_MESSAGE, cfg.triggered.message_every),
                    AllLightsOff()]  # no light to work by (at night the occupants are home: untouched)
        return out + self._rounds_start()

    def _load_incident(self, saved: Optional[dict], now: float) -> bool:
        """The incident saved before a restart, if usable: less than RESUME_WINDOW s old, readable."""
        if saved is None:
            return False
        try:
            if now - float(saved["started"]) > RESUME_WINDOW:
                return False
            self.incident = str(saved["id"])
            self.incident_night = bool(saved.get("night"))
            self.incident_started = float(saved.get("started") or now)
            self.last_sign = float(saved.get("last_sign") or now)
            self.strong_until = float(saved.get("strong_until") or 0)
        except (TypeError, KeyError, ValueError):
            return False
        return True

    def _intrusion_messages(self) -> list[Command]:
        text = self.cfg.message("intrusion")
        return [Say(key, text) for key in self.cfg.speakers]

    def _end_incident(self) -> list[Command]:
        self.incident = None
        self.sirens_on = False
        self.group_incident, self.group_started = None, False  # nothing told: nobody turned it off
        return [SirensOff(), *self._cancel_incident(), *self._alert_off()]

    def sign(self, what: str, strong: bool = False) -> list[Command]:
        """A human sign while the alarm is going off: keeps (or puts back) the sirens on."""
        if self.state != TRIGGERED or self.incident is None or self.incident_night:
            return []
        now = self.clock()
        self.last_sign = now
        if strong:
            self.strong_until = max(self.strong_until, now + self.cfg.triggered.strong_sustain)
        if not self.sirens_on:
            return [Notify(self.cfg.t("engine.sustain_title"), self.cfg.t("engine.sustain_body", what=what),
                           {"tag": "vigie_sustain", "level": "important"}), *self._sirens_on(now)]
        return []

    # ---- camera check rounds while the alarm goes off
    def _rounds_start(self) -> list[Command]:
        """The alarm goes off (or resumes): the sirens' 30 s tick (their sustain and refresh) and, with cameras
        and a vision model, a check round now, the next ones following triggered.check_backoff (the alarm going
        off counts as a person seen: 10 s, 15 s, 30 s…)."""
        tick = StartTimer(T_TICK, SIREN_TICK)
        if not (self.cfg.cameras and self.cfg.llm):
            return [tick]
        self.check_step = 0
        return [*self._check_round(), tick]

    def _check_round(self) -> list[Command]:
        """A round of camera checks now (none in visitor mode: an expected visit; the rounds go on in case it
        ends), and the next one after check_backoff[rounds since the last person seen]."""
        backoff = self.cfg.triggered.check_backoff
        delay = backoff[min(self.check_step, len(backoff) - 1)]
        self.check_step += 1
        self.check_due = self.clock() + delay
        out: list[Command] = [] if self.visitor else [CheckCameras(self._check_rooms(), self.incident or "",
                                                                   next_in=delay)]
        return out + [StartTimer(T_CHECK, delay)]

    def _person_seen(self) -> list[Command]:
        """A person seen while the alarm goes off (a camera check, the camera's own detection, a confirmed
        person check): the rounds start their backoff again. The next one comes check_backoff[0] s from now
        at the latest."""
        if self.state != TRIGGERED or self.incident is None or not self.cfg.cameras:
            return []
        first = self.cfg.triggered.check_backoff[0]
        self.check_step = 0
        if self.check_due - self.clock() <= first:
            return []  # the next round comes sooner anyway, and waits `first` after it
        self.check_step = 1
        self.check_due = self.clock() + first
        return [StartTimer(T_CHECK, first)]

    def human_seen(self, rooms: list[str], description: str = "", incident: Optional[str] = None,
                   image: str = "") -> list[Command]:
        """Result of a camera check (HA layer, after Gemini). `incident`: the check's incident;
        a result arriving for another one (finished, or a test check) is ignored.

        Each room where a person is seen is notified with the check's picture, at most once per
        HUMAN_NOTIFY_EVERY s per room. Each notification has its own tag, so they pile up on the phone
        instead of replacing each other. The check rounds start their backoff again (`_person_seen`)."""
        if not rooms or self.incident is None or (incident is not None and incident != self.incident):
            return []
        if self.visitor:
            return []  # a check started before visitor mode: its result isn't news
        out: list[Command] = []
        now = self.clock()
        for room in rooms:
            if now - self.human_notified.get(room, -math.inf) < HUMAN_NOTIFY_EVERY:
                continue
            self.human_notified[room] = now
            self.alert_rooms.add(room)  # the camera's own detection won't send its first alert again
            data = {"tag": f"vigie_human_{room}_{int(now)}", "level": "alarm"}
            if image:
                data["image"] = image
            out.append(Notify(self.cfg.t("engine.human_title", room=room),
                              description or self.cfg.t("engine.human_default"), data))
        return out + self.sign(self.cfg.t("engine.sign_person_seen", rooms=", ".join(rooms))) + self._person_seen()

    def changes_seen(self, rooms: dict[str, str], incident: Optional[str] = None) -> list[Command]:
        """Signs of a burglary between two images of a camera check (room -> what changed).
        Reported only: the house itself changes during an alarm (blinds, lights, night vision),
        so it never keeps the sirens on."""
        if not rooms or self.incident is None or (incident is not None and incident != self.incident):
            return []
        if self.visitor:
            return []
        now = self.clock()
        if now - self.last_changes_notify < CHANGES_NOTIFY_EVERY:
            return []
        self.last_changes_notify = now
        t = self.cfg.t
        return [Notify(t("engine.changes_title", rooms=", ".join(rooms)),
                       t("engine.changes_sep").join(t("engine.changes_item", room=r, text=txt)
                                                    for r, txt in rooms.items())[:CHANGES_TEXT_MAX],
                       {"tag": "vigie_changes", "level": "alarm"})]

    # ---- visits (visitor mode)
    def set_visitor(self, on: bool, exit_delay: bool = False) -> list[Command]:
        """A visit starts or ends (the HA layer decides when; it only starts one while armed).

        Start: armed (or arming), the capture starts into a new record (visit_<date>_<time>) with the last
        drive.backfill before it; during the countdown or the alarm (the visitor set it off), that stops (the
        sirens, the delays, the countdown notification; the alert groups hear it is over) and the countdown's
        capture becomes the visit's record. The garden watch ends.
        End: the record's capture stops. Still armed: with `exit_delay` (the visitor leaving: their code, Google,
        WhatsApp « fin ») the exit delay runs again, then armed with what is still open bypassed; without
        (nobody seen for a while, the Wi-Fi, a resident), armed at once, what is open bypassed."""
        if on == self.visitor:
            return []
        if on:
            return self._visit_start()
        return self._visit_end(exit_delay)

    def _visit_start(self) -> list[Command]:
        now = self.clock()
        self.visitor = True
        self.visit_notified = {}
        self.visit_started = self.visit_last = now
        out: list[Command] = self._end_garden(spots_off=True)
        if self.state in (PENDING, TRIGGERED):
            self.visit_record = self.capture  # kept by _alert_off: one record, from the countdown on
            if self.state == PENDING:
                out.append(ClearNotification(COUNTDOWN_TAG))
            out += self._group_disarmed()
            out += self._stop_delays()
            self.open_sensors = {}
            out += self._go(self.arm_mode or ARMED_AWAY)  # the countdown or the alarm ends (sirens off)
            self.sirens_on = False
        if self.visit_record is None and self.state in (*ARMED_STATES, ARMING):
            out += self._visit_capture(self.capture or self._visit_id(now), backfill=self.capture is None)
        return out

    def _visit_id(self, now: float) -> str:
        return VISIT_PREFIX + _time.strftime("%Y%m%d_%H%M%S", _time.localtime(now))

    def _visit_capture(self, folder: str, backfill: bool) -> list[Command]:
        """The visit's record: the capture into `folder` (no LEDs, nothing seen in the house)."""
        if not self.cfg.capture.rooms:
            return []
        self.visit_record = self.capture = folder
        out: list[Command] = [StartCapture(folder)]
        if backfill and self.cfg.drive.folder and self.cfg.drive.backfill:
            out.append(UploadRecent(folder, self.cfg.drive.backfill))
        return out

    def _visit_stop_record(self) -> list[Command]:
        record, self.visit_record = self.visit_record, None
        if record is not None and self.capture == record:
            self.capture = None
            return [StopCapture()]
        return []

    def _visit_end(self, exit_delay: bool) -> list[Command]:
        self.visitor = False
        self.visit_started = None
        out = self._visit_stop_record()
        if self.state in ARMED_STATES:
            seconds = self.cfg.alarm.exit.get(self.arm_mode or "", 0) if exit_delay else 0
            if seconds > 0:
                timer = self._start_delay(T_EXIT, seconds)
                return [*out, *self._go(ARMING), timer]  # _armed() bypasses what is still open
            return out + self._bypass_open()
        return out

    def _bypass_open(self) -> list[Command]:
        """Armed again after a visit: the contacts still open are bypassed (as at the end of an exit delay)."""
        cfg = self.cfg
        opened = sorted(e for e in self.contacts_on
                        if (e in cfg.main_doors or e in cfg.other_contacts) and e not in self.bypassed)
        if not opened:
            return []
        self.bypassed = sorted({*self.bypassed, *opened})
        labels = ", ".join(cfg.label(e) for e in opened)
        return [Notify(cfg.t("engine.bypass_title"), cfg.t("engine.bypass_body", labels=labels),
                       {"tag": "vigie_bypass", "level": "important"})]

    def _visit_activity(self) -> None:
        if self.visitor:
            self.visit_last = self.clock()

    def visit_state(self) -> Optional[dict]:
        """What survives a restart of the visit in progress (saved by the HA layer)."""
        if not self.visitor:
            return None
        return {"record": self.visit_record, "started": self.visit_started, "last": self.visit_last}

    def resume_visit(self, saved: Optional[dict]) -> list[Command]:
        """Vigie (re)starts with a visit going on (`visitor` set from the Store, the alarm restored): its times,
        and its capture into the same record (the Drive folder continues)."""
        if not self.visitor:
            return []
        saved = saved if isinstance(saved, dict) else {}
        now = self.clock()
        try:
            self.visit_started = float(saved.get("started") or now)
            self.visit_last = float(saved.get("last") or now)
        except (TypeError, ValueError):
            self.visit_started = self.visit_last = now
        record = saved.get("record")
        if self.state in (*ARMED_STATES, ARMING) and self.visit_record is None:
            if isinstance(record, str) and record:
                return self._visit_capture(record, backfill=False)
            return self._visit_capture(self._visit_id(now), backfill=True)
        return []

    def _visit_notify(self, room: str, image: str = "") -> list[Command]:
        """A person in visitor mode: notified at most once per room per VISIT_NOTIFY_EVERY s, one
        notification per room (its tag), replaced by the next one."""
        now = self.clock()
        if now - self.visit_notified.get(room, -math.inf) < VISIT_NOTIFY_EVERY:
            return []
        self.visit_notified[room] = now
        data: dict = {"tag": f"vigie_visit_{room}", "level": "important"}
        if image:
            data["image"] = image
        return [Notify(self.cfg.t("engine.visit_title", room=room), self.cfg.t("engine.visit_body"), data)]

    # ---- countdown notification
    def _countdown_notify(self, labels: list[str], delay: float, night: bool) -> Notify:
        t = self.cfg.t
        actions = [{"action": ACTION_DISARM, "title": t("engine.button_disarm")}]
        if night:
            actions.append({"action": ACTION_ARM_AWAY, "title": t("engine.button_leaving")})
        what = ", ".join(labels) if labels else t("engine.countdown_sensor")
        return Notify(t("engine.countdown_title"),
                      t("engine.countdown_body", what=what, delay=int(delay)),
                      {"tag": COUNTDOWN_TAG, "level": "alarm",
                       "timeout": int(delay), "actions": actions})

    def notification_action(self, action: str) -> list[Command]:
        """A button of the countdown notification was pressed."""
        if action == ACTION_DISARM:
            return [Disarm()] if self.state not in (DISARMED, None) else []
        if action == ACTION_ARM_AWAY:
            return [ArmAway()]
        return []

    # ---- introspection (panel, entities)
    def level(self) -> int:
        """Deterrence level: 0 quiet, 1 courtesy (countdown), 2 local deterrence (garden), 3 full alarm."""
        if self.state == TRIGGERED:
            return 3
        if self.garden_first is not None:
            return 2
        if self._counting():
            return 1
        return 0

    def snapshot(self) -> dict:
        """Everything the engine knows, JSON-friendly (times are epoch seconds)."""
        now = self.clock()
        sustain_until = None
        if self.incident and not self.incident_night:
            sustain_until = max(self.last_sign + self.cfg.triggered.sustain, self.strong_until)
        return {
            "now": now,
            "state": self.state,
            "arm_mode": self.arm_mode,
            "level": self.level(),
            "countdown": "entry" if self.state == PENDING else None,
            "bypassed": list(self.bypassed),
            "incident": self.incident,
            "incident_night": self.incident_night,
            "capture": self.capture,
            "leds": self.leds,
            "dark": self.dark,
            "sirens_on": self.sirens_on,
            "last_sign": self.last_sign or None,
            "strong_until": self.strong_until or None,
            "sustain_until": sustain_until,
            "garden": {"active": self.garden_first is not None, "first": self.garden_first,
                       "last": self.garden_last or None, "level": self.garden_level,
                       "level2_at": (self.garden_first + self.cfg.garden.level2_after) if self.garden_first else None,
                       "alarm_at": (self.garden_first + self.cfg.garden.alarm_after) if self.garden_first else None},
            "cameras_up": dict(self.cam_up),
            "monitored": sorted(self.monitored),
            "lost": sorted(self.lost),
            "sirens_up": dict(self.siren_up),
            "sirens_lost": sorted(self.sirens_lost),
            "internet_up": self.internet_up,
            "person": self.person_state,
            "pc_locks": {r: t for r, t in self.pc_locks.items() if now - t < self.cfg.person_check.lock},
            "visitor": self.visitor,
            "visit": self.visit_state(),
        }

    # ---- the alarm itself
    def alarm_attributes(self) -> dict:
        """The panel's attributes (the rest of Vigie reads them too)."""
        return {"arm_mode": self.arm_mode if self.state not in (DISARMED, None) else None,
                "delay": self.delay, "expires_at": self.deadline,
                "open_sensors": dict(self.open_sensors) or None, "bypassed_sensors": list(self.bypassed) or None,
                "changed_by": self.changed_by}

    def alarm_state(self) -> dict:
        """What survives a restart (the HA layer's Store). Never a rehearsal's state: the HA layer saves
        `disarmed` while one runs."""
        return {"state": self.state, "arm_mode": self.arm_mode, "bypassed": list(self.bypassed),
                "changed_by": self.changed_by, "deadline": self.deadline, "open_sensors": dict(self.open_sensors)}

    def request(self, cmd: Command, by: Optional[str] = None) -> list[Command]:
        """One of the engine's own alarm commands, carried out by the engine itself when it is the alarm."""
        if isinstance(cmd, TriggerAlarm):
            return self.trigger(cmd.reason)
        if isinstance(cmd, Disarm):
            return self.disarm(by)
        if isinstance(cmd, ArmAway):
            return self.arm(ARMED_AWAY, by)
        if isinstance(cmd, ArmNight):
            return self.arm(ARMED_NIGHT, by)
        return []

    def _go(self, new: str, reason: str = "") -> list[Command]:
        """A state change of its own: announced (AlarmChanged), then reacted to (alarm_changed)."""
        old = self.state or DISARMED
        attrs = self.alarm_attributes()
        if new != DISARMED:
            attrs["arm_mode"] = self.arm_mode  # the mode being entered, also from disarmed
        out: list[Command] = self.alarm_changed(old, new, attrs)
        return [AlarmChanged(old, new, {**self.alarm_attributes(), **({"arm_mode": self.arm_mode}
                                                                     if new != DISARMED else {})}, reason), *out]

    def _start_delay(self, name: str, seconds: float) -> StartTimer:
        self.deadline, self.delay = self.clock() + seconds, seconds
        return StartTimer(name, seconds)

    def _stop_delays(self) -> list[Command]:
        self.deadline = self.delay = None
        return [CancelTimer(T_EXIT), CancelTimer(T_ENTRY), CancelTimer(T_TRIGGER_END)]

    def arm(self, mode: str, by: Optional[str] = None) -> list[Command]:
        """Arm in `mode` (the code, if any, was checked by the HA layer). Already armed in another mode (night,
        even mid-countdown or going off, to away): disarmed first, then armed. The same mode during its exit
        delay: the delay is skipped, armed now (the dashboard keypad's « skip »). The same mode otherwise:
        nothing. No exit delay: armed at once."""
        if mode not in ARM_MODES:
            return []
        if self.state in (None, *UNKNOWN_STATES):
            self.state = DISARMED
        out: list[Command] = []
        if self.state != DISARMED:
            if self.arm_mode == mode:
                if self.state != ARMING:
                    return []
                self.changed_by = by
                return self._stop_delays() + self._armed()
            out += self.disarm(by)
        self.changed_by = by
        self.arm_mode = mode
        self.bypassed, self.open_sensors = [], {}
        seconds = self.cfg.alarm.exit[mode]
        if seconds > 0:
            timer = self._start_delay(T_EXIT, seconds)
            return [*out, *self._go(ARMING), timer]
        return out + self._armed()

    def _armed(self) -> list[Command]:
        """The exit delay is over (or there is none): armed, every contact still open bypassed."""
        self._stop_delays()
        self.bypassed = sorted(e for e in self.contacts_on if e in self.cfg.main_doors or e in self.cfg.other_contacts)
        return self._go(self.arm_mode or ARMED_AWAY)

    def disarm(self, by: Optional[str] = None) -> list[Command]:
        if self.state in (DISARMED, None, *UNKNOWN_STATES):
            return []
        self.changed_by = by
        out = self._stop_delays()
        self.open_sensors = {}
        return out + self._go(DISARMED)

    def trigger(self, reason: str) -> list[Command]:
        """The alarm goes off (armed or counting down), for the trigger time, notified with its cause. Never
        during a visit: whoever asks for the alarm then ends the visit first (the HA layer's set_quiet)."""
        if self.visitor or self.state not in (*ARMED_STATES, PENDING):
            return []
        out = self._stop_delays()
        timer = self._start_delay(T_TRIGGER_END, self.cfg.alarm.trigger_time)
        out += self._go(TRIGGERED, reason)
        out.append(Notify(self.cfg.t("engine.triggered_title"), reason, {"tag": "vigie_triggered", "level": "alarm"}))
        return [*out, timer]

    def _tripped(self, entity: str) -> list[Command]:
        """An alarm sensor went active while armed (a presence only when away). Away, a contact that isn't a
        main door: the alarm at once, also during the countdown. Otherwise the entry countdown. During the
        exit delay, otherwise during the countdown, and while the alarm goes off: nothing new."""
        cfg = self.cfg
        if self.visitor:
            return []  # a visit: recorded (doors, presence), never a countdown
        if self.state == PENDING and self._away() and entity in cfg.other_contacts:
            self.open_sensors[entity] = "on"  # a window during the countdown: no need to wait
            return self.trigger(cfg.t("engine.trigger_away_open", label=cfg.label(entity)))
        if self.state not in ARMED_STATES:
            return []
        if entity.startswith(PRESENCE_PREFIX) and not self._away():
            return []
        self.open_sensors = {entity: "on"}
        if self._away() and entity in cfg.other_contacts:
            return self.trigger(cfg.t("engine.trigger_away_open", label=cfg.label(entity)))
        timer = self._start_delay(T_ENTRY, cfg.alarm.entry)
        return [timer, *self._go(PENDING)]

    def _presence(self, room: str, reason: str) -> list[Command]:
        """A confirmed presence: its sensor's pulse (the history), and an alarm sensor."""
        return [Presence(room, reason), *self._tripped(PRESENCE_PREFIX + room)]

    def _delay_over(self, name: str) -> list[Command]:
        if name == T_EXIT and self.state == ARMING:
            return self._armed()
        if name == T_ENTRY and self.state == PENDING:
            labels = ", ".join(self.cfg.label(e) for e in self.open_sensors) or self.cfg.t("engine.countdown_sensor")
            return self.trigger(self.cfg.t("engine.trigger_entry_timeout", labels=labels))
        if name == T_TRIGGER_END and self.state == TRIGGERED:
            self._stop_delays()
            self.open_sensors = {}
            return self._go(self.arm_mode or ARMED_AWAY)
        return []

    def restore_alarm(self, saved: Optional[dict]) -> list[Command]:
        """Vigie (re)starts: the alarm's state saved by `alarm_state`, its delay going on from where it
        was. A delay over during the stop: arming -> armed (open contacts bypassed); triggered -> back to
        armed. A countdown always gets at least 30 s (the welcome and the code still work). Nothing usable:
        disarmed."""
        now = self.clock()
        saved = saved if isinstance(saved, dict) else {}
        state, mode = (LEGACY_MODES.get(s, s) if isinstance(s, str) else s
                       for s in (saved.get("state"), saved.get("arm_mode")))
        if state not in (DISARMED, ARMING, PENDING, TRIGGERED, *ARM_MODES) or (
                state != DISARMED and mode not in ARM_MODES):
            state = DISARMED
        self.changed_by = saved.get("changed_by") or None
        # Only what is still open: a contact that closed while Vigie was stopped is watched again, as if
        # its closing had been seen (contact_changed has read the contacts' states before this).
        self.bypassed = [str(e) for e in (saved.get("bypassed") or ()) if str(e) in self.contacts_on]
        self.open_sensors = {str(k): str(v) for k, v in (saved.get("open_sensors") or {}).items()}
        try:
            left = float(saved["deadline"]) - now
        except (KeyError, TypeError, ValueError):
            left = 0.0
        self.deadline = self.delay = None
        self.arm_mode = mode if state != DISARMED else self.arm_mode
        if state == DISARMED:
            self.bypassed, self.open_sensors = [], {}
            return self.resume(DISARMED, {})
        if state == ARMING:
            if left <= 0:
                self.state = ARMING
                return self._armed()
            timer = self._start_delay(T_EXIT, left)
            return [*self.resume(ARMING, self.alarm_attributes()), timer]
        if state == PENDING:
            timer = self._start_delay(T_ENTRY, max(RESUME_MIN_COUNTDOWN, left))
            return [*self.resume(PENDING, self.alarm_attributes()), timer]
        if state == TRIGGERED and left > 0:
            timer = self._start_delay(T_TRIGGER_END, left)
            return [*self.resume(TRIGGERED, self.alarm_attributes()), timer]
        self.open_sensors = {}
        self.saved_incident = None  # the trigger time ran out during the stop: no incident to resume
        return self.resume(mode, self.alarm_attributes())

    # ---- automatic arming
    def person_changed(self, new: Optional[str]) -> list[Command]:
        """The household's state (core.household: "home" while any resident is home)."""
        if new in (None, "unknown", "unavailable"):
            return []  # tracker glitch: keep the last known position
        old = self.person_state
        self.person_state = new
        if old == new:
            return []
        if new == "home":
            out: list[Command] = [CancelTimer(T_LEAVE)]
            if old is not None and self.state not in (DISARMED, None, "unknown", "unavailable"):
                out.append(Disarm())
            return out
        if old == "home":
            return [StartTimer(T_LEAVE, self.cfg.arming.leave_after)]
        return []

    def _left(self) -> list[Command]:
        if self.person_state in (None, "home", "unknown", "unavailable"):
            return []
        from_night = self.state in (PENDING, TRIGGERED) and self.arm_mode in NIGHT_MODES
        if self.state in (DISARMED, *NIGHT_MODES) or from_night:
            return [ArmAway(notify=False)]
        return []

    def night_time(self) -> list[Command]:
        if self.person_state == "home" and self.state == DISARMED:
            return [ArmNight()]
        return []

    def wake_time(self) -> list[Command]:
        if self.state in NIGHT_MODES:
            return [Disarm()]
        return []

    # ---- person check
    def person_detected(self, room: str, kind: str = "person", check: str = "llm", sensor: str = "") -> list[Command]:
        """A zone sensor with `check` turned on (`kind`: person, e.g. a camera's own person detection, or
        motion): the person check of the zone's camera. While the countdown or the alarm runs, a person
        sensor is trusted; a motion sensor gets an LLM check (one per room every person_check.lock).
        `check` (the sensor's): "llm" as above; "trust": the detection is believed without an LLM ("detect":
        pictures, then an alarm indoors, the garden watch outside); "record": pictures and a notification."""
        cfg = self.cfg
        if room not in cfg.cameras:
            return []
        state = self.state
        light: list[Command] = []
        if room == cfg.garden.zone and cfg.garden.light and state in (*ARMED_STATES, PENDING, TRIGGERED):
            light = [LightOn(cfg.garden.light)]  # at once, whatever the LLM says: someone may be coming home
        if state in (PENDING, TRIGGERED) and kind == "person":
            return [*light, PersonCheck(room, "trusted", sensor)]
        if state in (PENDING, TRIGGERED) and check == "trust":
            return [*light, PersonCheck(room, "trusted", sensor)]
        if state in (PENDING, TRIGGERED):  # motion: checked; a confirmed person is a sign (person_result)
            if check != "llm":
                return [*light, PersonCheck(room, "evidence", sensor)]
            now = self.clock()
            if now - self.pc_locks.get(room, 0) < cfg.person_check.lock:
                return [*light, PersonCheck(room, "evidence", sensor)]
            self.pc_locks[room] = now
            return [*light, PersonCheck(room, "llm", sensor)]
        # Watched while armed: away, and the garden at night (indoors at night: nothing, the occupants are home).
        if not (state in AWAY_MODES or (state in NIGHT_MODES and room == cfg.garden.zone)):
            return []
        if self.visitor:  # recorded, trusted, never sent to Gemini
            return [*light, PersonCheck(room, "visit", sensor)]
        now = self.clock()
        if check == "trust" and room == cfg.garden.zone and self.garden_first:
            return [*light, PersonCheck(room, "detect", sensor)]  # no LLM watch: each detection keeps the watch going
        if now - self.pc_locks.get(room, 0) < cfg.person_check.lock or (room == cfg.garden.zone and self.garden_first):
            return [*light, PersonCheck(room, "evidence", sensor)]
        self.pc_locks[room] = now
        return [*light, PersonCheck(room, {"trust": "detect", "record": "record"}.get(check, "llm"), sensor)]

    def should_escalate(self, v: Verdict) -> bool:
        return v.human or v.confidence >= self.cfg.person_check.escalate

    def person_result(self, room: str, mode: str, verdict: Optional[Verdict], n_images: int,
                      image: str = "", first: Optional[Verdict] = None) -> list[Command]:
        """Result of the pipeline. `verdict` is the final one (after escalation), None if every model failed."""
        cfg = self.cfg
        data = {"level": "alarm"}
        if image:
            data["image"] = image
        if mode == "visit":
            # Visitor mode while armed: the camera is trusted. Indoors (away) it is an alarm sensor, so a new silent
            # incident starts and the capture records the visit; the garden is only recorded.
            out: list[Command] = []
            if room != cfg.garden.zone and cfg.cameras[room].check and self.state in AWAY_MODES:
                self._visit_activity()  # the garden is not: passers-by, animals
                out += self._presence(room, "visit: the camera's own person detection, trusted without an LLM "
                                            "check (recorded, no countdown)")
            return out + self._visit_notify(room, image)
        if mode == "trusted":
            # The camera's own detection while the alarm goes off is a human sign (keeps the sirens on).
            sign = self.sign(cfg.t("engine.sign_camera_person", room=room))
            if self.visitor:
                out = [] if room == cfg.garden.zone else self._presence(
                    room, f"visitor mode: the camera's own person detection (alarm {self.state})")
                return out + self._visit_notify(room, image) + sign
            # The garden is no alarm sensor (no pulse), but once the countdown or the alarm runs it counts
            # like the indoors: closed to anyone but the occupants, a person there is likely carrying things out.
            out = [] if room == cfg.garden.zone else self._presence(
                room, f"the camera's own person detection, trusted without an LLM check while the alarm is {self.state}")
            if self._new_alert_rooms([room]):
                more = (cfg.t("engine.summary_every", minutes=cfg.summary.every // 60 or 1)
                        if self._summaries() else "")
                out.append(Notify(cfg.t("engine.person_title", room=room),
                                  cfg.t("engine.camera_detection_body", state=self.state, more=more),
                                  {**data, "tag": "vigie_human"}))
            return out + sign + self._person_seen()
        if mode == "record":  # check: record: the user is told, nothing else
            return [Notify(cfg.t("engine.person_title", room=room), cfg.t("engine.record_body", state=self.state),
                           {**data, "level": "info", "tag": f"vigie_record_{room}"})]
        if mode == "detect":  # check: trust, while armed: the camera's own detection is believed
            if self.state in (PENDING, TRIGGERED):
                return self.sign(cfg.t("engine.sign_camera_person", room=room)) + self._person_seen()
            if room == cfg.garden.zone:
                return self.garden_human()
            if self.state not in AWAY_MODES:
                return []
            self.alert_rooms.add(room)
            return [*self._presence(room, "the camera's own person detection (check: trust, no LLM)"),
                    Notify(cfg.t("engine.person_title", room=room), cfg.t("engine.detect_body"), data)]
        if mode != "llm":
            return []
        if n_images == 0:
            return [Notify(cfg.t("engine.no_image_title", room=room),
                           cfg.t("engine.no_image_body", state=self.state), data)]
        if verdict is None:
            return [Notify(cfg.t("engine.llm_down_title", room=room),
                           cfg.t("engine.llm_down_body", state=self.state), data)]
        if not (verdict.human and verdict.confidence >= cfg.person_check.confirm):
            return []
        if self.state in (PENDING, TRIGGERED):
            # Another check already started the countdown: no duplicate, but it's a sign.
            return self.sign(cfg.t("engine.sign_person_confirmed", room=room)) + self._person_seen()
        if room == cfg.garden.zone:
            return self.garden_human()
        if self.state not in AWAY_MODES:
            return []
        models = verdict.model if first is None else f"{first.model} → {verdict.model}"
        self.alert_rooms.add(room)  # notified here: not again by the trusted detections of the countdown
        return [*self._presence(room, f"LLM check ({models}, {verdict.confidence:.0%}): {verdict.description}"),
                Notify(cfg.t("engine.person_title", room=room),
                       cfg.t("engine.llm_confirmed_body", models=models, description=verdict.description), data)]

    # ---- garden
    def _end_garden(self, spots_off: bool = False) -> list[Command]:
        """The watch is over. `spots_off`: also turn off the spots it turned on (nobody there any more;
        on a disarm they stay: someone is home)."""
        active = self.garden_first is not None
        self.garden_first = None
        self.garden_level = 0
        out: list[Command] = [CancelTimer(T_GARDEN), CancelTimer(T_GARDEN_WARN)] if active else []
        if active and self.state in ARMED_STATES:  # a countdown, the alarm or a disarm closes its span anyway
            out.append(RecordEvent({"kind": "garden", "milestone": "ended", "level": 0, "room": self.cfg.garden.zone}))
        if self.garden_spots and spots_off and self.cfg.garden.spots:
            out.append(LightOff(self.cfg.garden.spots, tamper=False))
        self.garden_spots = False
        return out

    def _garden_warning(self) -> list[Command]:
        if not self.cfg.garden.speakers:
            return []
        return [Say(GARDEN_SPEAKER, self.cfg.message("garden_warning")),
                StartTimer(T_GARDEN_WARN, self.cfg.garden.warn_every)]

    def garden_human(self) -> list[Command]:
        """A person confirmed in the garden (person check or garden watch)."""
        cfg = self.cfg
        if self.state not in ARMED_STATES or self.visitor:
            return []  # disarmed, or pending/triggered: the main logic handles it; visitor mode: no watch
        now = self.clock()
        if self.garden_first is None:
            # It may well be an occupant or a visitor coming home: a warning, light, no siren yet.
            self.garden_first = self.garden_last = now
            self.garden_level = 1
            what = [cfg.t("engine.garden_floodlight")] + (
                [cfg.t("engine.garden_message")] if cfg.garden.speakers else []) + (
                [cfg.garden.spots_name or cfg.t("engine.garden_spots")] if cfg.garden.spots and self._away() else [])
            out: list[Command] = [RecordEvent({"kind": "garden", "milestone": "started", "level": 1, "room": cfg.garden.zone}),
                                  Notify(cfg.t("engine.garden_title"),
                                         cfg.t("engine.garden_body", what=", ".join(what).capitalize(),
                                               siren_min=cfg.garden.level2_after // 60,
                                               alarm_min=cfg.garden.alarm_after // 60),
                                         {"tag": "vigie_garden", "level": "important"})]
            if cfg.garden.light:
                out.append(LightOn(cfg.garden.light))
            if cfg.garden.spots and self._away():
                self.garden_spots = True
                out.append(LightOn(cfg.garden.spots))
            out += self._garden_warning()
            if cfg.garden.siren_short:
                out.append(GardenSiren(cfg.garden.siren_short))
            out.append(StartTimer(T_GARDEN, cfg.garden.check_every))
            return out
        self.garden_last = now
        return self._garden_escalate(now)

    def _garden_escalate(self, now: float) -> list[Command]:
        """Next level once its time is reached, only while the person is still there (seen at the last
        check or so): a visitor who walked in and left never gets the siren."""
        cfg = self.cfg
        if now - self.garden_last > cfg.garden.check_every + GARDEN_SEEN_MARGIN:
            return []  # not seen recently: the next sighting escalates, or the watch ends
        elapsed = now - (self.garden_first or now)
        if self.garden_level < 3 and elapsed >= cfg.garden.alarm_after:
            self.garden_level = 3
            return [*self._end_garden(), TriggerAlarm(cfg.t("engine.trigger_garden", minutes=int(elapsed // 60)))]
        if self.garden_level < 2 and elapsed >= cfg.garden.level2_after:
            self.garden_level = 2
            out: list[Command] = [RecordEvent({"kind": "garden", "milestone": "level2", "level": 2, "room": cfg.garden.zone}),
                                  GardenSiren(cfg.garden.siren_long),
                                  Notify(cfg.t("engine.garden_still_title"),
                                         cfg.t("engine.garden_still_body", minutes=int(elapsed // 60),
                                               siren_s=cfg.garden.siren_long,
                                               alarm_min=cfg.garden.alarm_after // 60),
                                         {"tag": "vigie_garden", "level": "important"})]
            if self._night():
                out.append(Say(cfg.night.zone, cfg.message("garden_night")))
            return out
        return []

    def garden_result(self, seen: bool) -> list[Command]:
        """Result of a garden check."""
        if self.garden_first is None:
            return []
        if seen:
            return self.garden_human()
        now = self.clock()
        if now - self.garden_last >= self.cfg.garden.end_after:
            return [*self._end_garden(spots_off=True),
                    Notify(self.cfg.t("engine.garden_clear_title"), self.cfg.t("engine.garden_clear_body"),
                           {"tag": "vigie_garden"})]
        return []

    # ---- tampering
    def _camera_baseline(self) -> list[Command]:
        """At arming: cameras and sirens alive are monitored; the others get one alert."""
        self.monitored = {r for r, c in self.cfg.cameras.items() if c.ping and self.cam_up.get(r, True)}
        self.lost = set()
        self.sirens_monitored = {k for k in self.cfg.sirens if self.siren_up.get(k, True)}
        self.sirens_lost = set()
        out: list[Command] = []
        down = [r for r, c in self.cfg.cameras.items() if c.ping and not self.cam_up.get(r, True)]
        if down:
            msg = self.cfg.t("engine.cameras_down_body", rooms=", ".join(down))
            out += [RecordEvent({"kind": "tamper", "event": "cameras_unreachable_at_arming", "msg": msg, "rooms": down}),
                    Notify(self.cfg.t("engine.cameras_down_title"), msg, {"tag": "vigie_cameras"})]
        sdown = [k for k in self.cfg.sirens if not self.siren_up.get(k, True)]
        if sdown:
            msg = self.cfg.t("engine.sirens_down_body", sirens=", ".join(sdown))
            out += [RecordEvent({"kind": "tamper", "event": "sirens_unreachable_at_arming", "msg": msg, "sirens": sdown,
                                 "rooms": list(dict.fromkeys(self.cfg.sirens[k].zone for k in sdown))}),
                    Notify(self.cfg.t("engine.sirens_down_title"), msg, {"tag": "vigie_sirens"})]
        return out

    # Camera pings and the Zigbee sirens' availability in HA (Zigbee2MQTT's): one rule. Monitored once seen alive
    # while armed; gone for tamper.lost_after -> an alert and a strong sign; back -> told.
    def camera_ping(self, room: str, up: bool) -> list[Command]:
        return self._link("camera", room, up)

    def siren_link(self, key: str, up: bool) -> list[Command]:
        return self._link("siren", key, up)

    def _tamper(self, kind: str) -> tuple[dict[str, bool], set[str], set[str], str]:
        """(last known state, monitored, lost, timer prefix) of the cameras or the sirens."""
        if kind == "camera":
            return self.cam_up, self.monitored, self.lost, LOST_PREFIX
        return self.siren_up, self.sirens_monitored, self.sirens_lost, SIREN_LOST_PREFIX

    def _link(self, kind: str, key: str, up: bool) -> list[Command]:
        seen, monitored, lost, prefix = self._tamper(kind)
        prev = seen.get(key)
        seen[key] = up
        if prev == up or self.state not in (*ARMED_STATES, PENDING, TRIGGERED):
            return []
        if not up:
            return [StartTimer(prefix + key, self.cfg.tamper.lost_after)] if key in monitored else []
        monitored.add(key)
        out: list[Command] = [CancelTimer(prefix + key)]
        if key in lost:
            lost.discard(key)
            out.append(self._tamper_event(kind, key, "back"))
            t = self.cfg.t
            out.append(Notify(t(f"engine.{kind}_back_title", name=key), t(f"engine.{kind}_back_body"),
                              {"tag": TAMPER_TAGS[kind] + key}))
        return out

    def _gone(self, kind: str, key: str) -> list[Command]:
        """Its lost_after timer fired: still gone -> lost."""
        seen, monitored, lost, _prefix = self._tamper(kind)
        if seen.get(key, True) or key not in monitored:
            return []
        lost.add(key)
        s, t = self.cfg.tamper.lost_after, self.cfg.t
        alert = Notify(t(f"engine.{kind}_lost_title", name=key), t(f"engine.{kind}_lost_body", s=s),
                       {"tag": TAMPER_TAGS[kind] + key, "level": "important"})
        return [self._tamper_event(kind, key, "lost"), alert,
                *self.sign(t(f"engine.sign_{kind}_lost", name=key), strong=True)]

    def _tamper_event(self, kind: str, key: str, what: str) -> RecordEvent:
        """For the session's journal and the zone's timeline: camera_lost / _back (`room`: the camera's zone),
        siren_lost / _back (`siren`: its key, `room`: its zone)."""
        ev = {"kind": "tamper", "event": f"{kind}_{what}", "room": key, "alarm": self.state}
        if kind == "siren":
            siren = self.cfg.sirens.get(key)
            ev.update(siren=key, room=siren.zone if siren else None)
        return RecordEvent(ev)

    def internet(self, up: bool) -> list[Command]:
        prev = self.internet_up
        self.internet_up = up
        if prev == up:
            return []
        if up:
            out: list[Command] = [CancelTimer(T_INTERNET)]
            if self.internet_reported:
                self.internet_reported = False
                if self.state != DISARMED:
                    out.append(RecordEvent({"kind": "tamper", "event": "internet_back", "alarm": self.state}))
            return out
        if self.state in (*ARMED_STATES, PENDING, TRIGGERED):
            return [StartTimer(T_INTERNET, self.cfg.tamper.internet_lost_after)]
        return []

    def light_switched_on(self, entity: str, parent_automation: Optional[str] = None) -> list[Command]:
        """A light went off -> on. Only matters while the alarm goes off (away)."""
        cfg = self.cfg
        if self.state != TRIGGERED or self.incident is None or self.incident_night:
            return []
        if not light_watched(cfg, entity) or (parent_automation and parent_automation in cfg.lights.ignore_parents):
            return []
        out: list[Command] = [LightOff(entity)]
        now = self.clock()
        if now - self.last_lights_message >= LIGHTS_MESSAGE_EVERY:
            self.last_lights_message = now
            out += [Say(k, cfg.message("lights_off")) for k in cfg.speakers]
        return out + self.sign(cfg.t("engine.sign_light", entity=entity))

    # ---- events
    def incident_state(self) -> Optional[dict]:
        """What survives a restart of the incident in progress (saved by the HA layer)."""
        if self.incident is None:
            return None
        return {"id": self.incident, "night": self.incident_night,
                "started": self.incident_started,
                "last_sign": self.last_sign, "strong_until": self.strong_until,
                "group_started": self.group_started}

    def resume(self, state: Optional[str], attrs: dict, saved: Optional[dict] = None) -> list[Command]:
        """Take the alarm's state at a (re)start (restore_alarm), or a fake one (tests).

        While armed, the cameras answering pings are monitored again (silently: the
        "unreachable at arming" alert was given at the real arming). Triggered: the incident is
        resumed (`saved`: the one in progress before the restart, same id so the Drive folder
        continues). Pending: the countdown goes on (restore_alarm restarts its timer)."""
        if state in (None, *UNKNOWN_STATES):
            return []
        self.state = state
        self.arm_mode = attrs.get("arm_mode") or (state if state in ARMED_STATES else self.arm_mode)
        self.bypassed = _sensors(attrs.get("bypassed_sensors"))
        if state in (*ARMED_STATES, PENDING, TRIGGERED):
            self.monitored = {r for r, c in self.cfg.cameras.items() if c.ping and self.cam_up.get(r, True)}
            self.sirens_monitored = {k for k in self.cfg.sirens if self.siren_up.get(k, True)}
        out: list[Command] = []
        if state == PENDING:
            out = self._alert_on(self._new_id(self.clock()))
        if saved is None:
            saved = self.saved_incident
        self.saved_incident = None  # used (or obsolete) once the alarm's real state is known
        if state == TRIGGERED and self.incident is None:  # an incident already running: no-op
            return self._begin_incident(resumed=True, saved=saved)
        return out

    def alarm_changed(self, old: Optional[str], new: str, attrs: dict) -> list[Command]:
        cfg = self.cfg
        if new in UNKNOWN_STATES:
            return []
        if old is None:  # the first state known (a test, a restart: restore_alarm calls resume itself)
            return self.resume(new, attrs)
        self.state = new
        if attrs.get("arm_mode"):
            self.arm_mode = attrs["arm_mode"]
        elif new in ARMED_STATES:
            self.arm_mode = new
        out: list[Command] = []

        # The cameras' privacy opens when arming starts (or arming without a delay), and at the end of an
        # away exit delay.
        if cfg.privacy and ((old == DISARMED and new in (ARMING, *ARMED_STATES))
                            or (old == ARMING and new in AWAY_MODES)):
            out.append(Privacy(on=False, away=(self.arm_mode if new == ARMING else new) in AWAY_MODES))
        if new in ARMED_STATES:
            self.bypassed = _sensors(attrs.get("bypassed_sensors"))
            if old in (DISARMED, ARMING):
                out += self._camera_baseline()
            if old in (DISARMED, ARMING) and self.bypassed:
                labels = ", ".join(cfg.label(e) for e in self.bypassed)
                out.append(Notify(cfg.t("engine.bypass_title"), cfg.t("engine.bypass_body", labels=labels),
                                  {"tag": "vigie_bypass", "level": "important"}))
            if old == PENDING:
                out += self._cancel_all()
            if old == TRIGGERED and self.incident is not None:
                # The trigger time is over: back to armed, stop everything.
                out += self._end_incident()
            if old in (PENDING, TRIGGERED):
                out += self._alert_off()
            return out

        if new == PENDING and old in ARMED_STATES:
            opened = _sensors(attrs.get("open_sensors"))
            delay = float(attrs.get("delay") or cfg.alarm.entry)
            others = [e for e in opened if e in cfg.other_contacts]
            mains = [e for e in opened if e in cfg.main_doors]
            names = attrs.get("open_labels") or {}
            labels = [cfg.main_doors.get(e) or cfg.other_contacts.get(e) or names.get(e) or e for e in opened]
            # The house's countdown takes over from a garden watch (its timers only run while armed): ended
            # here as at the trigger, spots left on.
            out = [*self._end_garden(), *self._alert_on(self._new_id(self.clock()))]  # the cameras first
            if self._away():
                out.append(self._countdown_notify(labels, delay, night=False))
                # A main door or a confirmed presence (no door open): the welcome either way.
                out += self._entry_courtesy(delay)
                return out
            out.append(self._countdown_notify(labels, delay, night=self._night()))
            if self._night() and (mains or others):
                label = cfg.label((mains or others)[0])
                out.append(Say(cfg.night.zone, cfg.message("night_door", label=label)))
            return out

        if new == TRIGGERED:
            out = [ClearNotification(COUNTDOWN_TAG)] if old == PENDING else []
            out += self._cancel_all() + self._end_garden()
            if self.incident is None:
                out += self._begin_incident()
            return out

        if new == DISARMED:
            was_alert = old in (PENDING, TRIGGERED)
            mode_away = self._away()
            self.bypassed = []
            self.incident = None
            self.sirens_on = False
            self.disarmed_at = self.clock()
            self.monitored = set()
            self.lost = set()
            self.sirens_monitored = set()
            self.sirens_lost = set()
            out = [SirensOff(), *self._alert_off(), *self._visit_stop_record(), *self._cancel_all(),
                   *self._cancel_incident(), *self._end_garden(),
                   *[CancelTimer(LOST_PREFIX + r) for r in self.cfg.cameras],
                   *[CancelTimer(SIREN_LOST_PREFIX + k) for k in self.cfg.sirens], CancelTimer(T_INTERNET)]
            if cfg.privacy and old is not None:
                out.append(Privacy(on=True))
            if was_alert and mode_away:
                out.append(Say(cfg.entry.zone, cfg.message("disarmed")))
            if was_alert:
                out.append(Notify(cfg.t("engine.disarmed_title"), cfg.t("engine.disarmed_body"),
                                  {"tag": COUNTDOWN_TAG, "timeout": 60}))
            out += self._group_disarmed()
            return out

        return out

    def _welcome_light_wanted(self) -> bool:
        """After dark, and the alarm is on (any mode, countdown included) or was disarmed a moment ago.
        Not during the exit delay (leaving: the room stays dark), not while the alarm goes off."""
        el = self.cfg.entrance_light
        if not el.light or not self.dark:
            return False
        if self.state in ARMED_STATES or self.state == PENDING:
            return True
        return (self.state == DISARMED and self.disarmed_at is not None
                and self.clock() - self.disarmed_at <= el.after_disarm)

    def contact_changed(self, entity: str, old: Optional[str], new: Optional[str]) -> list[Command]:
        """A contact changed: kept for auto-bypass; closed, no longer bypassed (watched as any other from
        then on); opened, the room light for a main door after dark, a human sign while the alarm goes off,
        and an alarm sensor (`_tripped`)."""
        if new == "on":
            self.contacts_on.add(entity)
        elif new == "off":
            self.contacts_on.discard(entity)
            if entity in self.bypassed:
                self.bypassed = [e for e in self.bypassed if e != entity]
        if old != new and new in ("on", "off") and (entity in self.cfg.main_doors or entity in self.cfg.other_contacts):
            self._visit_activity()
        if not (old == "off" and new == "on"):
            return []
        out: list[Command] = []
        light = self.cfg.entrance_light.light
        if light and entity in self.cfg.main_doors and self._welcome_light_wanted():
            out.append(WelcomeLight(light))
        if self.state == TRIGGERED:
            out += self.sign(self.cfg.t("engine.sign_open", label=self.cfg.label(entity)))
        return out + self._tripped(entity)

    def timer_fired(self, name: str) -> list[Command]:
        """A timer of StartTimer ran out. The incident's own timers only act while the alarm goes off."""
        if name.startswith(LOST_PREFIX):
            return self._gone("camera", name[len(LOST_PREFIX):])
        if name.startswith(SIREN_LOST_PREFIX):
            return self._gone("siren", name[len(SIREN_LOST_PREFIX):])
        if name.startswith(T_WARNING_PREFIX):
            return self._t_entry_warning(name)
        handler = self._timers.get(name)
        if handler is not None:
            return handler(name)
        handler = self._incident_timers.get(name)
        if handler is not None and self.state == TRIGGERED and self.incident is not None:
            return handler(name)
        return []

    @property
    def _timers(self) -> dict[str, Callable[[str], list[Command]]]:
        return {T_EXIT: self._delay_over, T_ENTRY: self._delay_over, T_TRIGGER_END: self._delay_over,
                T_GARDEN: self._t_garden, T_GARDEN_WARN: self._t_garden_warn,
                T_GROUP_START: lambda _n: self._group_started(), T_SUMMARY: self._t_summary,
                T_LEAVE: lambda _n: self._left(), T_INTERNET: self._t_internet}

    @property
    def _incident_timers(self) -> dict[str, Callable[[str], list[Command]]]:
        return {T_MESSAGE: self._t_message, T_NIGHT_STOP: self._t_night_stop,
                T_CHECK: lambda _n: self._check_round(), T_TICK: self._t_tick}

    def _t_entry_warning(self, name: str) -> list[Command]:
        cfg = self.cfg
        i = int(name[len(T_WARNING_PREFIX):]) if name[len(T_WARNING_PREFIX):].isdigit() else 0
        warnings = cfg.entry.warnings or ()
        if self._counting() and self._away() and 1 <= i <= len(warnings):
            return [Say(cfg.entry.zone, warnings[i - 1].message), *[Chime(k) for k in cfg.entry_sirens()]]
        return []

    def _t_garden(self, _name: str) -> list[Command]:
        cfg = self.cfg
        if self.garden_first is None or self.state not in ARMED_STATES:
            return []
        now = self.clock()
        if not cfg.llm:  # no garden check: the camera's detections are the sightings
            if now - self.garden_last >= cfg.garden.end_after:
                return self.garden_result(False)
            return [StartTimer(T_GARDEN, cfg.garden.check_every), *self._garden_escalate(now)]
        return [CheckGarden(), StartTimer(T_GARDEN, cfg.garden.check_every), *self._garden_escalate(now)]

    def _t_garden_warn(self, _name: str) -> list[Command]:
        if (self.garden_first is not None and self.state in ARMED_STATES
                and self.clock() - self.garden_last < self.cfg.garden.end_after):
            return self._garden_warning()
        return []

    def _t_summary(self, _name: str) -> list[Command]:
        if self.state == TRIGGERED and self.incident is not None and self.capture is not None and self._summaries():
            return [Summarize(self.capture), StartTimer(T_SUMMARY, self.cfg.summary.every)]
        return []

    def _t_internet(self, _name: str) -> list[Command]:
        cfg = self.cfg
        if self.internet_up:
            return []
        self.internet_reported = True
        return [RecordEvent({"kind": "tamper", "event": "internet_lost", "alarm": self.state}),
                Notify(cfg.t("engine.internet_title"), cfg.t("engine.internet_body", s=cfg.tamper.internet_lost_after),
                       {"tag": "vigie_internet"}),
                *self.sign(cfg.t("engine.sign_internet"), strong=True)]

    def _t_message(self, _name: str) -> list[Command]:
        if self.incident_night:
            return []
        return [*self._intrusion_messages(), StartTimer(T_MESSAGE, self.cfg.triggered.message_every)]

    def _t_night_stop(self, _name: str) -> list[Command]:
        if self.incident_night and self.sirens_on:
            self.sirens_on = False
            return [SirensOff()]
        return []

    def _t_tick(self, _name: str) -> list[Command]:
        cfg, now = self.cfg, self.clock()
        out: list[Command] = [StartTimer(T_TICK, SIREN_TICK)]
        if self.incident_night:
            return out
        if self.sirens_on and not self._sustained(now):
            self.sirens_on = False
            out.insert(0, SirensOff())
            out.insert(1, Notify(cfg.t("engine.sirens_stopped_title"),
                                 cfg.t("engine.sirens_stopped_body", minutes=cfg.triggered.sustain // 60),
                                 {"tag": "vigie_sustain"}))
        elif self.sirens_on and now - self.sirens_sent_at >= cfg.triggered.siren_refresh:
            out = [*self._sirens_on(now), *out]
        return out
