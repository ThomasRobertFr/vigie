"""Vigie runtime: session-based journal, the zone timelines (camera events, doors, area events) and Store
persistence.

- Events are grouped by arm session (disarmed -> arming / armed -> disarmed; a visit is a session of its
  own), kept `retention.keep` after their end, up to 5000 events each (traces dropped first).
  Outside-session actions (manual checks, tests, privacy) go to `system_events`.
- Vigie's actions are also fired as `vigie_event` bus events and written to the logbook under "Vigie".
- Camera events, in sessions and in each camera's `history`, get one of six statuses (core/sessions.py):
  human, likely_human, possible_human, pet, false_positive, trace (an evidence capture, where the LLM was
  skipped, is a trace). They keep the trigger (`why`), images, models, verdicts and call ids.
- Area events (core/area.py): the journal's events placed on a zone's timeline (tampering, the garden
  watch, Vigie's own actions with `rooms`), resolved when recorded and rebuilt from the journal at
  startup.
- The Store (`.storage/vigie.journal`) holds all of it, with the flags, the cloud stats and the incident
  in progress. It is written at most 10 s after a change (1 s for the incident, the mute and the silent
  alarm), however busy Vigie is: HA's own delayed save keeps postponing while changes keep coming, which
  during an alarm would mean nothing on disk until it was over. HA's final write covers a clean stop.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Optional, Sequence

from homeassistant.core import callback
from homeassistant.helpers.event import async_call_later

from .base import VigieBase
from .const import (
    EVENT_JOURNAL,
    HISTORY_SIZE,
    LLM_CALLS_SIZE,
    LOGBOOK_NAME,
)
from .core import (
    QUIET_OFF,
    QUIET_MODES,
    QUIET_VISIT,
    Quiet,
    ACTION_VISIT_ALARM,
    ARMED_STATES,
    ARMING,
    DISARMED,
    FULL_AWAY,
    FULL_NIGHT,
    CameraLeds,
    SirensOn,
    TRIGGERED,
    UNKNOWN_STATES,
    area_entry,
    area_rooms,
    classify_camera_event,
    close_interrupted,
    visit_can_start,
    visit_start_times,
)

_LOGGER = logging.getLogger(__package__)


class JournalMixin(VigieBase):
    """Sessions, the zone timelines and Store persistence. Mixed into Vigie (vigie.py)."""

    # ------------------------------------------------------------------ primitives
    async def _log(self, message: str, *, detail: bool = True, action: str | None = None,
                   rooms: Sequence[str | None] | None = None) -> None:
        """Journal (and logbook) one of Vigie's actions. `rooms`: the zones it acted on (privacy, lights, sirens,
        chimes): it goes on their timelines too, except a privacy move (`action` "privacy", core/area.py)."""
        _LOGGER.info("vigie: %s", message)
        ev: dict[str, Any] = {"kind": "action", "msg": message, "detail": detail}
        if action:
            ev["action"] = action
        if rooms:
            ev["rooms"] = [r for r in rooms if r]
        self.sessions.record_event(ev)
        self.hass.bus.async_fire(
            EVENT_JOURNAL,
            {"t": ev["t"], "msg": message, "kind": "action", "session_id": ev.get("session_id")},
        )
        self._save()
        await self.hass.services.async_call("logbook", "log", {"name": LOGBOOK_NAME, "message": message})

    async def load_journal(self) -> None:
        data = await self._store.async_load() or {}
        confirm = self.cfg.person_check.confirm
        self.sessions.load(data, confirm)
        if isinstance(data.get("llm_calls"), list):
            self.llm_calls.extend(data["llm_calls"][-LLM_CALLS_SIZE:])
        if isinstance(data.get("prompts"), dict):
            self.prompts.update(data["prompts"])
        for key in ("llm_stats", "uploads"):
            if isinstance(data.get(key), dict):
                getattr(self, key).update(data[key])
        for key in ("sounds_on", "camera_loud", "house_privacy"):
            if isinstance(data.get(key), bool):
                setattr(self, key, data[key])
        self.quiet = Quiet.load(data.get("quiet"))
        self.engine.visitor = self.quiet.visit  # before any resume: a restart mid-visit stays a visit
        raw_visit = data.get("visit")
        self._saved_visit = (raw_visit if isinstance(raw_visit, dict) else {}) if self.quiet.visit else None
        # start() resumes its record (Engine.resume_visit)
        self.sessions.set_visit(self.quiet.visit)  # the visits log agrees with the mode (ended while HA was down)
        wifi = data.get("visitor_wifi")
        wifi = wifi if isinstance(wifi, dict) else {}
        self.visitor_watch.owned = bool(wifi.get("owned")) and self.quiet.visit  # the Wi-Fi turned it on
        self.visitor_watch.blocked = bool(wifi.get("blocked"))
        if isinstance(data.get("wa_stats"), dict):
            self.wa_stats.update(data["wa_stats"])
        if isinstance(data.get("summary"), dict):
            self.last_summary = data["summary"]
        self._drill_leftover = data.get("drill") if isinstance(data.get("drill"), dict) else None
        self._saved_alarm = data["alarm"] if isinstance(data.get("alarm"), dict) else None  # start() restores it
        saved = data.get("incident")
        self.engine.saved_incident = saved if isinstance(saved, dict) else None  # resumed if still triggered
        doors = data["doors"] if isinstance(data.get("doors"), dict) else {}
        for room, entries in doors.items():
            if room in self.door_events and isinstance(entries, list):
                self.door_events[room].extend(e for e in entries[-HISTORY_SIZE:] if isinstance(e, dict))
        for room, entries in (data.get("history") or {}).items():
            if room in self.history and isinstance(entries, list):
                for e in entries[-(self.history[room].maxlen or HISTORY_SIZE):]:
                    if isinstance(e, dict):
                        e = dict(e)
                        close_interrupted(e, confirm)
                        self.history[room].append(e)
        self._area_rebuild()

    # ------------------------------------------------------------------ area timelines
    def _area_record(self, ev: dict) -> None:
        """`SessionManager.on_record`: a journal event that happened in a zone -> its timeline (the zone the
        event recorded)."""
        try:
            rooms = area_rooms(ev, self.cfg.zones)
        except Exception:  # noqa: BLE001 - the journal must record it whatever happens here
            _LOGGER.exception("vigie: area of %s", ev.get("kind"))
            return
        for room in rooms:
            self.area_events[room].append(area_entry(ev, room))

    def _area_rebuild(self) -> None:
        """The area timelines from the journal (sessions and outside-session events), oldest first."""
        for entries in self.area_events.values():
            entries.clear()
        events = [e for s in self.sessions.sessions for e in s.get("events", ()) if isinstance(e, dict)]
        events += [e for e in self.sessions.system_events if isinstance(e, dict)]
        for ev in sorted(events, key=lambda e: float(e.get("t") or 0)):
            self._area_record(ev)

    def prune_journal(self, now: Optional[float] = None) -> int:
        """Drop what is older than retention.keep (the cameras' own recordings: retention.recordings). The
        number of entries dropped."""
        r = self.cfg.retention
        now = time.time() if now is None else now
        old, old_rec = now - r.keep, now - r.recordings
        n = self.sessions.prune(old)

        def gone(e: dict) -> bool:
            t = float(e.get("t") or 0)
            return t < old or (e.get("why") == "recording" and t < old_rec)

        for store in (self.history, self.door_events, self.area_events):
            for room, entries in store.items():
                keep = [e for e in entries if not gone(e)]
                if len(keep) != len(entries):
                    n += len(entries) - len(keep)
                    entries.clear()
                    entries.extend(keep)
        calls = [c for c in self.llm_calls if float(c.get("t") or now) >= old]
        if len(calls) != len(self.llm_calls):
            n += len(self.llm_calls) - len(calls)
            self.llm_calls.clear()
            self.llm_calls.extend(calls)
        if n:
            self._save()
        return n

    def _save(self, delay: float = 10) -> None:
        """On disk within `delay` s. Throttled, not debounced: HA's async_delay_save alone pushes the
        write back at every call, so during an alarm (a call every second or so: logs, uploads,
        images) nothing would reach the disk until it is over, the incident in progress included."""
        when = time.monotonic() + delay
        if self._save_handle is not None:
            if self._save_at <= when:
                return  # a write is already due sooner
            self._save_handle()
        self._save_at = when
        self._save_handle = async_call_later(self.hass, delay, self._save_now)

    @callback
    def _save_now(self, _now: Any = None) -> None:
        self._save_handle = None
        self._store.async_delay_save(self._data_to_save, 0)

    @callback
    def save_final(self) -> None:
        """HA stopping: hand the data to the Store, whose final write runs after the stop event."""
        if self._save_handle is not None:
            self._save_handle()
        self._save_now()

    def _data_to_save(self) -> dict:
        calls = list(self.llm_calls)
        used = {c.get("prompt") for c in calls}
        for key in [k for k in self.prompts if k not in used]:  # prompts no kept call refers to
            del self.prompts[key]
        return {
            **self.sessions.dump(),
            "history": {r: list(h) for r, h in self.history.items()},
            "doors": {r: list(t) for r, t in self.door_events.items()},
            "llm_stats": self.llm_stats,
            "uploads": self.uploads,
            "llm_calls": calls,
            "prompts": dict(self.prompts),
            "sounds_on": self.sounds_on,
            "camera_loud": self.camera_loud,
            "house_privacy": self.house_privacy,
            "quiet": self.quiet.dump(),
            "visit": self.engine.visit_state(),  # its record and times (Engine.resume_visit)
            "visitor_wifi": {"owned": self.visitor_watch.owned, "blocked": self.visitor_watch.blocked},
            "wa_stats": self.wa_stats,
            "summary": self.last_summary,
            "incident": None if self.drill is not None else self.engine.incident_state(),  # a drill isn't resumed
            "drill": self.drill_state(),
            "alarm": self._alarm_to_save(),
        }

    def _alarm_to_save(self) -> dict:
        """The alarm's state for the next start. During a rehearsal the house is disarmed (the engine's state
        is the rehearsal's)."""
        if self.drill is not None:
            return {"state": DISARMED, "changed_by": self.engine.changed_by}
        return self.engine.alarm_state()

    def set_sounds(self, on: bool) -> None:
        self.sounds_on = on
        self._save(1)

    def set_camera_loud(self, loud: bool) -> None:
        """The camera speakers' alarm sound: loud or quiet, from the next play (a refresh, the next alarm)."""
        self.camera_loud = loud
        self._save(1)

    async def set_quiet(self, mode: str, until: Optional[float] = None, chat: str = "", *,
                        source: str = "", by_wifi: bool = False, exit_delay: bool = False) -> bool:
        """Off, the silent alarm or a visit (`mode`, core.visit.QUIET_*; a visit: core.Engine's visits).

        `until` (epoch s): the silent alarm ends by itself then (WhatsApp, the panel's 1/2/3 h); for a visit, the
        end asked for: it ends later while there is activity, at most at its ceiling (core/visit.py; the time
        it starts at: as long as there is activity). None: until turned off (a visit without an end: the Wi-Fi,
        the panel's « on »). A visit going on, asked again: it takes the new end (its ceiling still counts from its
        start); one without an end (the panel's « on ») keeps none. `chat`: the WhatsApp chat that asked for it, which gets its reminder and end ("":
        nobody). `source`: who turned it on, or ended a visit, for the owner's notification. `by_wifi`: the
        visitors' devices' rule itself (household.py). `exit_delay`: a visit ending because the visitor leaves
        (their code, Google, WhatsApp « fin »): the exit delay runs again before the house is armed.

        A visit only starts while the alarm is on (arming, armed, counting down or going off: core.visit_can_start):
        False when refused, else True."""
        if mode not in QUIET_MODES:
            raise ValueError(f"unknown quiet mode {mode!r}")
        on, visitor = mode != QUIET_OFF, mode == QUIET_VISIT
        now = time.time()
        if visitor and not self.quiet.visit and not visit_can_start(self.engine.state):
            await self._log(f"🤫 visit refused{f' ({source})' if source else ''}: the alarm is "
                            f"{self.engine.state or 'unknown'}, there is nothing to keep quiet", detail=False)
            return False
        asked = ceiling = None
        if visitor:
            if self.quiet.visit and self.quiet.asked is None and self.quiet.until is None and until is not None:
                until = None  # a visit without an end (the Wi-Fi, the panel) keeps none
            if self.quiet.visit:
                self.engine.visit_last = max(self.engine.visit_last, now)  # asked again: someone is there
            v = self.cfg.visitors
            asked, ceiling, until = visit_start_times(
                now, until, self.engine.visit_started if self.quiet.visit else None, v.idle, v.max)
        if (on == self.quiet.silent and visitor == self.quiet.visit and (not on or until == self.quiet.until)
                and (not visitor or (asked, ceiling) == (self.quiet.asked, self.quiet.ceiling))):
            return True
        was, was_visitor = self.quiet.silent, self.quiet.visit
        started = self.engine.visit_started
        self.quiet = Quiet(mode=mode, until=until if on else None, chat=chat if on else "", asked=asked, ceiling=ceiling)
        # A visit is a session of its own (it closes the arm session; its end opens a new one if still armed).
        self.sessions.set_visit(visitor, source=source, state=self.engine.state, arm_mode=self.engine.arm_mode)
        cmds: list = self.engine.set_visitor(visitor, exit_delay=exit_delay)
        self._save(1)
        self._schedule_silent_end()
        self._visitors_mode_changed(by_wifi)
        name = "visit" if visitor else "silent alarm"
        t = self.cfg.t
        if on and was and visitor == was_visitor:
            await self._log(f"🤫 {name} now ends {_until_txt(until)}"
                            + (f" at the earliest, at the latest {_until_txt(ceiling)}" if ceiling else ""),
                            detail=False)
        elif on:
            await self._log(f"🤫 {name} on" + (f" ({_until_txt(until)})" if until else "") + (
                f": the alarm stays armed and records it ({self.engine.visit_record or 'no capture'}), no countdown, "
                "LLM check or alert; a person is notified at most once per room per minute" if visitor else
                ": no message, siren, light, blind or LED; images, checks, summaries and notifications go on"),
                detail=False)
        else:
            await self._log(f"🤫 {'visit' if was_visitor else 'silent alarm'} off"
                            + (f" ({source})" if source else "") + (" — exit delay" if exit_delay else ""),
                            detail=False)
        if on:
            if visitor:
                end = self._visit_end_text(asked, until)
                data: dict = {"tag": "vigie_silent", "actions": [{"action": ACTION_VISIT_ALARM,
                                                                   "title": t("journal.visit_not_expected")}]}
            else:
                end = (t("journal.mode_until", time=time.strftime('%H:%M', time.localtime(until))) if until
                       else t("journal.mode_until_stopped"))
                data = {"tag": "vigie_silent"}
            what = t("journal.mode_what_visitor" if visitor else "journal.mode_what_silent")
            await self._notify(t("journal.mode_title_visitor" if visitor else "journal.mode_title_silent"),
                               t("journal.mode_body", end=end, source=f" ({source})" if source else "", what=what),
                               data)
        elif was_visitor:
            minutes = round((now - started) / 60) if started else None
            await self._notify(t("journal.visit_over_title"),
                               t("journal.visit_over", duration=_duration_txt(minutes),
                                 why=f" ({source})" if source else "",
                                 armed=t("journal.visit_over_exit" if self.engine.state == ARMING
                                         else "journal.visit_over_armed" if self.engine.state in ARMED_STATES
                                         else "journal.visit_over_disarmed")),
                               {"tag": "vigie_silent"})
        if not on:
            # What silent alarm held back while the engine says it should run (an alarm going on):
            # now, rather than at the next siren refresh. The mute switch still applies.
            e = self.engine
            if e.sirens_on:
                cmds.append(SirensOn(FULL_NIGHT if e.incident_night else FULL_AWAY))
            if e.leds:
                cmds.append(CameraLeds(True))
        self.refresh()
        if cmds:
            await self.handle(cmds)
        return True

    def _visit_end_text(self, asked: Optional[float], until: Optional[float]) -> str:
        """The owner's « until … » for a visit: no end, as long as someone moves, or a time at the earliest."""
        t = self.cfg.t
        if asked is None or until is None:
            return t("journal.mode_until_stopped")
        idle = round(self.cfg.visitors.idle / 60)
        if asked <= time.time() + 60:
            return t("journal.visit_until_activity", minutes=idle)
        return t("journal.visit_until_at_least", time=time.strftime('%H:%M', time.localtime(asked)), minutes=idle)

    def _history_add(self, room: str, entry: dict, *, record_session: bool = True) -> dict:
        """One camera event: detection (LLM/evidence/trusted) or check (alarm/garden)."""
        entry.setdefault("t", time.time())
        entry.setdefault("alarm", self.engine.state)
        entry.setdefault("room", room)
        entry.setdefault("kind", "camera")
        entry.setdefault("burglary", False)
        for key, empty in (("frames", []), ("hd", None), ("verdict", None), ("first", None)):
            entry.setdefault(key, empty)
        if not entry.get("pending") and "status" not in entry:
            entry["status"] = self._status(entry)
        if room in self.history:
            self.history[room].append(entry)
        if record_session:
            self.sessions.record_event(entry)
        self._save()
        self.refresh()
        return entry

    def _status(self, entry: dict) -> str:
        return classify_camera_event(entry.get("mode", ""), entry.get("verdict"), self.cfg.person_check.confirm,
                                     error=entry.get("error"), has_images=bool(entry.get("frames") or entry.get("hd")))

    def _history_finish(self, entry: dict) -> dict:
        """Finalize an in-flight camera event and update its session's summary counts."""
        entry["pending"] = False
        entry.setdefault("done", time.time())
        verdict = entry.get("verdict")
        entry["burglary"] = bool(verdict.get("burglary")) if isinstance(verdict, dict) else False
        entry["status"] = self._status(entry)
        self.sessions.recompute(entry.get("session_id"))
        self.hass.bus.async_fire(
            EVENT_JOURNAL,
            {
                "t": entry["done"],
                "kind": "camera",
                "room": entry.get("room"),
                "status": entry["status"],
                "session_id": entry.get("session_id"),
            },
        )
        self._save()
        self.refresh()
        return entry

    def _on_session_alarm(
        self,
        old: str | None,
        new: str | None,
        attrs: dict,
        *,
        startup: bool = False,
        bypass_labels: list[str] | None = None,
    ) -> None:
        if new in (None, *UNKNOWN_STATES):
            return
        if startup and new == DISARMED:
            if self.sessions.close_stale():
                self._save(1)
            return
        open_map = attrs.get("open_labels") or {}
        open_labels = [open_map.get(e) or self.cfg.label(e) for e in (attrs.get("open_sensors") or ())]
        reason = self._last_trigger_reason if new == TRIGGERED else ""
        if new == TRIGGERED:
            self._last_trigger_reason = ""
        touched = self.sessions.on_alarm_state(
            old,
            new,
            attrs,
            bypass_labels=bypass_labels,
            open_labels=open_labels,
            trigger_reason=reason,
        )
        if touched is not None:
            if self.quiet.visit:
                self.sessions.mark_visitor()  # armed (or resumed) during a visit
            self.hass.bus.async_fire(
                EVENT_JOURNAL,
                {"t": time.time(), "kind": "alarm", "state": new, "session_id": touched["id"]},
            )
            self._save(1)


def _duration_txt(minutes: Optional[int]) -> str:
    if minutes is None:
        return "?"
    return f"{minutes // 60} h {minutes % 60:02d}" if minutes >= 60 else f"{minutes} min"


def _until_txt(until: Optional[float]) -> str:
    if until is None:
        return "when turned off"
    return "at " + time.strftime("%H:%M", time.localtime(until))
