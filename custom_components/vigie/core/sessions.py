"""Arm-session logging and generic event classification (no Home Assistant imports)."""

from __future__ import annotations

import time as _time
import uuid
from collections import deque
from collections.abc import Callable, Iterable
from typing import Any

from .const import (
    ARMED_STATES,
    ARMING,
    DISARMED,
    PENDING,
    TRIGGERED,
    UNKNOWN_STATES,
)

# Canonical camera event statuses (in display / severity order)
STATUS_HUMAN = "human"
STATUS_LIKELY_HUMAN = "likely_human"
STATUS_POSSIBLE_HUMAN = "possible_human"
STATUS_PET = "pet"
STATUS_FALSE_POSITIVE = "false_positive"
STATUS_TRACE = "trace"

CAMERA_STATUSES = (
    STATUS_HUMAN,
    STATUS_LIKELY_HUMAN,
    STATUS_POSSIBLE_HUMAN,
    STATUS_PET,
    STATUS_FALSE_POSITIVE,
    STATUS_TRACE,
)

IN_SESSION_STATES = (ARMING, *ARMED_STATES, PENDING, TRIGGERED)
ALARM_ALERT_MILESTONES = ("pending", "bypass_countdown", "triggered")

CLOSE_GRACE = 30.0  # s: events right after a disarm (siren-off, cleanup logs) still belong to the closed session

COUNT_KEYS = (
    *CAMERA_STATUSES,
    "contact",
    "tamper",
    "garden",
    "alarm",
)


def classify_camera_event(
    mode: str,
    verdict: Any | None,
    confirm_threshold: float,
    *,
    error: str | None = None,
    has_images: bool = True,
) -> str:
    """Map (mode, verdict, outcome) into one of the 6 generic camera event statuses.

    - human: checked by LLM and confirmed human (>= confirm_threshold)
    - likely_human: unchecked by LLM, trusted alarm context (pending / triggered) or visitor mode
    - possible_human: detected by camera, LLM check failed or no image
    - pet: checked by LLM, no confirmed human, pet detected (a cat, a dog…)
    - possible_human also covers an LLM "human" below confirm_threshold (and no pet)
    - false_positive: checked by LLM, no human and no pet
    - trace: also evidence mode (LLM skipped: a very recent check already covers the situation)
    - trace: taken as a record with no idea if there is a human (e.g. failed alarm/garden check)
    """
    if mode in ("trusted", "visit"):  # visit: the camera trusted in visitor mode
        return STATUS_LIKELY_HUMAN
    if mode == "evidence":
        return STATUS_TRACE  # LLM skipped on purpose: a recent check already concluded, this is a record
    if verdict is None or error or not has_images:
        if mode == "llm":
            return STATUS_POSSIBLE_HUMAN
        return STATUS_TRACE
    if isinstance(verdict, dict):
        human = bool(verdict.get("human"))
        conf = float(verdict.get("confidence") or 0.0)
        pet = bool(verdict.get("pet"))
    else:
        human = bool(getattr(verdict, "human", False))
        conf = float(getattr(verdict, "confidence", 0.0) or 0.0)
        pet = bool(getattr(verdict, "pet", False))
    if human and conf >= confirm_threshold:
        return STATUS_HUMAN
    if human and not pet:
        return STATUS_POSSIBLE_HUMAN  # the LLM saw a human but was not sure enough to confirm
    if pet:
        return STATUS_PET
    return STATUS_FALSE_POSITIVE


def close_interrupted(entry: dict, confirm_threshold: float = 0.5) -> None:
    """A camera event still pending when loaded from storage was cut short by a restart."""
    if entry.get("kind") == "camera" and entry.get("pending"):
        entry["pending"] = False
        entry.setdefault("error", "interrupted")
        entry["status"] = classify_camera_event(
            entry.get("mode", ""), entry.get("verdict"), confirm_threshold,
            error=entry.get("error"), has_images=bool(entry.get("frames") or entry.get("hd")))


def is_recording(ev: dict) -> bool:
    """A camera's own recording (camera.recordings): in the arm session for the incident report only, never
    in the panel's journal, its band or the session's counts."""
    return ev.get("why") == "recording"


def recompute_counts(session: dict) -> dict[str, int]:
    """Recompute summary counts from session['events'] so counts never drift."""
    counts = {k: 0 for k in COUNT_KEYS}
    for ev in session.get("events", ()):
        if is_recording(ev):
            continue
        kind = ev.get("kind")
        if kind == "camera":
            if ev.get("pending"):
                continue
            st = ev.get("status")
            if st in counts:
                counts[st] += 1
        elif kind == "contact":
            counts["contact"] += 1
        elif kind == "tamper":
            counts["tamper"] += 1
        elif kind == "garden":
            if ev.get("milestone") != "ended":
                counts["garden"] += 1
        elif kind == "alarm":
            if ev.get("milestone") in ALARM_ALERT_MILESTONES:
                counts["alarm"] += 1
    session["counts"] = counts
    return counts


INCIDENT_STATES = (PENDING, TRIGGERED)
CALM_MILESTONES = ("disarmed", "rearmed", "armed", "arming", "closed_on_startup")


def in_visit(t: float, visits: Iterable[dict]) -> bool:
    """Whether visitor mode was on at `t` (visits: SessionManager.visits; t1 None: still on)."""
    return any(float(v.get("t0") or 0) <= t and (v.get("t1") is None or t <= float(v["t1"])) for v in visits)


def incident_spans(session: dict, visits: Iterable[dict] = ()) -> list[dict]:
    """When something was going on in a session (the panel's period bar and timelines), by time:
    {"t0", "t1", "kind", "level"} (and "visit" for an alarm); t1 None: still running.

    - kind "alarm": from a countdown (the entry delay, Vigie's bypass countdown) or the alarm going
      off, to its end (back to armed, disarmed). Level 3 if it went off, else 1. A countdown that ends
      with the disarm (someone came home: the session's normal end) isn't one. "visit": visitor mode was
      on when it went off (a countdown that didn't: when it started; sessions recorded before visits
      stopped setting the alarm off): the visit itself, silent, not an alarm.
    - kind "garden": the garden watch, one span per level (1: warning, 2: siren), from its start to its
      end; the alarm going off ends it (its level 3 is the alarm)."""
    visits = list(visits)
    out: list[dict] = []
    alarm: dict | None = None
    garden: dict | None = None

    def close_garden(t: float) -> None:
        nonlocal garden
        if garden is not None:
            garden["t1"] = t
            out.append(garden)
            garden = None

    for ev in sorted(session.get("events") or (), key=lambda e: e.get("t", 0)):
        kind, m, t = ev.get("kind"), ev.get("milestone"), float(ev.get("t") or 0)
        if kind == "alarm":
            alert = m in ALARM_ALERT_MILESTONES or (m == "resumed" and ev.get("state") in INCIDENT_STATES)
            if alert:
                close_garden(t)
                if alarm is None:
                    alarm = {"t0": t, "t1": None, "kind": "alarm", "level": 1, "visit": in_visit(t, visits)}
                if (m == "triggered" or ev.get("state") == TRIGGERED) and alarm["level"] < 3:
                    alarm["level"] = 3
                    alarm["visit"] = in_visit(t, visits)  # what the engine decides when it goes off
            elif alarm is not None and (m in CALM_MILESTONES or m == "resumed"):
                alarm["t1"] = t
                if not (m in ("disarmed", "closed_on_startup") and alarm["level"] < 3):
                    out.append(alarm)
                alarm = None
        elif kind == "garden":
            level = int(ev.get("level") or 1)
            if m == "ended":
                close_garden(t)
            elif garden is None or level > garden["level"]:
                close_garden(t)
                if level < 3:
                    garden = {"t0": t, "t1": None, "kind": "garden", "level": max(1, level)}
    end = session.get("ended")
    if garden is not None:
        garden["t1"] = end
        out.append(garden)
    if alarm is not None:
        alarm["t1"] = end
        if end is None or alarm["level"] >= 3:
            out.append(alarm)
    return sorted(out, key=lambda x: x["t0"])


VISITS_SIZE = 200  # visitor-mode spans kept (the panel's timelines)


class SessionManager:
    """Tracks arm sessions (disarmed -> armed -> disarmed) and outside-session events."""

    def __init__(
        self,
        clock: Callable[[], float] | None = None,
        max_sessions: int = 50,
        max_events_per_session: int = 500,
        max_system_events: int = 200,
    ) -> None:
        self.clock = clock or _time.time
        self.max_sessions = max_sessions
        self.max_events_per_session = max_events_per_session
        self.sessions: deque[dict] = deque(maxlen=max_sessions)
        self.system_events: deque[dict] = deque(maxlen=max_system_events)
        self.visits: deque[dict] = deque(maxlen=VISITS_SIZE)  # visitor mode: {"t0", "t1" (None: on), "source"}
        self.on_record: Callable[[dict], None] | None = None  # called with each event recorded (the area timelines)

    @property
    def active(self) -> dict | None:
        """The currently open arm session, or None when disarmed."""
        if self.sessions and self.sessions[-1].get("ended") is None:
            return self.sessions[-1]
        return None

    def get_session(self, session_id: str | None) -> dict | None:
        if not session_id:
            return None
        for s in reversed(self.sessions):
            if s.get("id") == session_id:
                return s
        return None

    def _new_id(self, now: float) -> str:
        base = "session_" + _time.strftime("%Y%m%d_%H%M%S", _time.localtime(now))
        existing = {s.get("id") for s in self.sessions}
        if base not in existing:
            return base
        n = 2
        while f"{base}_{n}" in existing:
            n += 1
        return f"{base}_{n}"

    @staticmethod
    def _new_event_id() -> str:
        return uuid.uuid4().hex[:10]

    def _append_session_event(self, session: dict, ev: dict) -> dict:
        events = session.setdefault("events", [])
        events.append(ev)
        if len(events) > self.max_events_per_session:
            # Prefer dropping oldest detail action logs before primary events.
            idx = next((i for i, e in enumerate(events) if e.get("kind") == "action" and e.get("detail")), None)
            if idx is None:  # then the least valuable events: pictures with nothing in them
                idx = next((i for i, e in enumerate(events) if e.get("kind") == "camera" and e.get("status") == "trace"), 0)
            events.pop(idx)
        recompute_counts(session)
        return ev

    def on_alarm_state(
        self,
        old: str | None,
        new: str | None,
        attrs: dict,
        now: float | None = None,
        *,
        bypass_labels: list[str] | None = None,
        open_labels: list[str] | None = None,
        trigger_reason: str = "",
    ) -> dict | None:
        """Handle an alarm state transition (or initial startup state).

        Returns the active/closed session touched, if any.
        """
        if new in (None, *UNKNOWN_STATES):
            return None
        t = self.clock() if now is None else now
        arm_mode = attrs.get("arm_mode") or (new if new in ARMED_STATES else None)
        changed_by = attrs.get("changed_by")

        if new == DISARMED:
            s = self.active
            if s is None:
                return None
            s["ended"] = t
            s["end_reason"] = "cancelled" if old == ARMING else "disarmed"
            if changed_by:
                s["disarmed_by"] = changed_by
            self._append_session_event(s, {
                "id": self._new_event_id(),
                "t": t,
                "kind": "alarm",
                "milestone": "disarmed",
                "state": DISARMED,
                "by": changed_by,
                "end_reason": s["end_reason"],
            })
            return s

        if new not in IN_SESSION_STATES:
            return None

        resumed = old in (None, *UNKNOWN_STATES)
        s = self.active
        started_now = False
        if s is None:
            s = {
                "id": self._new_id(t),
                "started": t,
                "ended": None,
                "mode": arm_mode,
                "initial_state": new,
                "end_reason": None,
                "by": changed_by,
                "disarmed_by": None,
                "bypassed": list(bypass_labels or []),
                "peak_level": 0,
                "triggered": False,
                "resumed": resumed,
                "counts": {k: 0 for k in COUNT_KEYS},
                "events": [],
            }
            self.sessions.append(s)
            started_now = True
        else:
            if arm_mode:
                s["mode"] = arm_mode
            if bypass_labels is not None and new in ARMED_STATES and old in (DISARMED, ARMING, None, *UNKNOWN_STATES):
                s["bypassed"] = list(bypass_labels)
            if changed_by and not s.get("by") and new in (*ARMED_STATES, ARMING):
                s["by"] = changed_by

        lvl = 3 if new == TRIGGERED else 1 if new == PENDING else s.get("peak_level", 0)
        s["peak_level"] = max(s.get("peak_level", 0), lvl)
        if new == TRIGGERED:
            s["triggered"] = True

        # Avoid duplicate milestone when the alarm comes back mid-session in the same state (a restart).
        last_alarm = next((e for e in reversed(s["events"]) if e.get("kind") == "alarm"), None)
        if started_now:
            milestone = "resumed" if resumed else ("armed" if new in ARMED_STATES else new)
            ev: dict[str, Any] = {
                "id": self._new_event_id(),
                "t": t,
                "kind": "alarm",
                "milestone": milestone,
                "state": new,
                "mode": s["mode"],
                "by": changed_by,
            }
            if bypass_labels:
                ev["bypassed"] = list(bypass_labels)
            if open_labels:
                ev["sensors"] = list(open_labels)
            if new == PENDING and attrs.get("delay"):
                ev["delay"] = float(attrs["delay"])
            if trigger_reason:
                ev["reason"] = trigger_reason
            self._append_session_event(s, ev)
        elif old != new and not (resumed and last_alarm and last_alarm.get("state") == new):
            if new == PENDING:
                self._append_session_event(s, {
                    "id": self._new_event_id(),
                    "t": t,
                    "kind": "alarm",
                    "milestone": "pending",
                    "state": PENDING,
                    "mode": s["mode"],
                    "sensors": list(open_labels or []),
                    "delay": float(attrs["delay"]) if attrs.get("delay") else None,
                })
            elif new == TRIGGERED:
                self._append_session_event(s, {
                    "id": self._new_event_id(),
                    "t": t,
                    "kind": "alarm",
                    "milestone": "triggered",
                    "state": TRIGGERED,
                    "mode": s["mode"],
                    "reason": trigger_reason or None,
                })
            elif new in ARMED_STATES:
                milestone = "rearmed" if old in (PENDING, TRIGGERED) else "armed"
                ev = {
                    "id": self._new_event_id(),
                    "t": t,
                    "kind": "alarm",
                    "milestone": milestone,
                    "state": new,
                    "mode": s["mode"],
                    "by": changed_by,
                }
                if bypass_labels:
                    ev["bypassed"] = list(bypass_labels)
                self._append_session_event(s, ev)
            elif new == ARMING:
                self._append_session_event(s, {
                    "id": self._new_event_id(),
                    "t": t,
                    "kind": "alarm",
                    "milestone": "arming",
                    "state": ARMING,
                    "mode": s["mode"],
                    "by": changed_by,
                })
        return s

    def close_stale(self, now: float | None = None) -> dict | None:
        """Close an unclosed session left in storage when startup finds the alarm disarmed."""
        s = self.active
        if s is None:
            return None
        t = self.clock() if now is None else now
        s["ended"] = t
        s["end_reason"] = "closed_on_startup"
        self._append_session_event(s, {
            "id": self._new_event_id(),
            "t": t,
            "kind": "alarm",
            "milestone": "closed_on_startup",
            "state": DISARMED,
        })
        return s

    def record_event(self, event: dict, *, session_id: str | None = None, now: float | None = None) -> dict:
        """Attach an event to the specified/active session, or to system_events if disarmed."""
        event.setdefault("id", self._new_event_id())
        event.setdefault("t", self.clock() if now is None else now)
        target = self.get_session(session_id) if session_id else self.active
        if target is None and not session_id and self.sessions:
            last = self.sessions[-1]
            ended = last.get("ended")
            if ended is not None and event["t"] - ended <= CLOSE_GRACE and event.get("kind") in ("action", "camera"):
                target = last
        if target is not None:
            event["session_id"] = target["id"]
            if event.get("kind") == "garden":
                lvl = int(event.get("level") or 2)
                target["peak_level"] = max(target.get("peak_level", 0), 2 if lvl >= 1 else 0)
            elif event.get("kind") == "alarm" and event.get("milestone") == "bypass_countdown":
                target["peak_level"] = max(target.get("peak_level", 0), 1)
            self._append_session_event(target, event)
        else:
            event["session_id"] = None
            self.system_events.append(event)
        if self.on_record is not None:
            self.on_record(event)
        return event

    def set_visit(self, on: bool, now: float | None = None, source: str = "", *, state: str | None = None,
                  arm_mode: str | None = None) -> bool:
        """A visit started or ended (or was found so at startup): opens or closes its span, and its own session.

        A visit is a session of its own (`kind: "visit"`): its start closes the arm session going on
        (end_reason "visit") and opens the visit's, with a `visit_started` event (`by`: its source); its end
        closes it ("visit_over", a `visit_ended` event) and, the house still armed (`state`: armed or arming),
        opens a new arm session. A disarm during a visit closes it as any session (on_alarm_state). `state`
        None (startup, before the alarm is known): the sessions are left to on_alarm_state. True if it changed."""
        t = self.clock() if now is None else now
        open_ = self.visits[-1] if self.visits and self.visits[-1].get("t1") is None else None
        if on and open_ is None:
            self.visits.append({"t0": t, "t1": None, "source": source})
            if state is not None and state != DISARMED:
                self._visit_session_start(t, source, arm_mode)
            return True
        if not on and open_ is not None:
            open_["t1"] = t
            self._visit_session_end(t, source, state, arm_mode)
            return True
        return False

    def _visit_session_start(self, t: float, source: str, arm_mode: str | None) -> dict:
        old = self.active
        mode = arm_mode or (old or {}).get("mode")
        if old is not None and old.get("kind") != "visit":
            old["ended"] = t
            old["end_reason"] = "visit"
            self._append_session_event(old, {"id": self._new_event_id(), "t": t, "kind": "alarm",
                                             "milestone": "visit_started", "by": source or None})
        s = self._open_session(t, mode, kind="visit", by=source or None)
        self._append_session_event(s, {"id": self._new_event_id(), "t": t, "kind": "alarm",
                                       "milestone": "visit_started", "mode": mode, "by": source or None})
        return s

    def _visit_session_end(self, t: float, source: str, state: str | None, arm_mode: str | None) -> None:
        s = self.active
        if s is None or s.get("kind") != "visit":
            return  # disarmed already (closed by on_alarm_state), or found ended at startup
        s["ended"] = t
        s["end_reason"] = "visit_over"
        self._append_session_event(s, {"id": self._new_event_id(), "t": t, "kind": "alarm",
                                       "milestone": "visit_ended", "by": source or None})
        if state in (*ARMED_STATES, ARMING):
            new = self._open_session(t, arm_mode or s.get("mode"), initial_state=state)
            self._append_session_event(new, {"id": self._new_event_id(), "t": t, "kind": "alarm",
                                             "milestone": "armed", "state": state, "mode": new["mode"],
                                             "by": None, "after_visit": True})

    def _open_session(self, t: float, mode: str | None, *, kind: str | None = None, by: str | None = None,
                      initial_state: str | None = None) -> dict:
        s: dict[str, Any] = {
            "id": self._new_id(t), "started": t, "ended": None, "mode": mode,
            "initial_state": initial_state or mode, "end_reason": None, "by": by, "disarmed_by": None,
            "bypassed": [], "peak_level": 0, "triggered": False, "resumed": False,
            "counts": {k: 0 for k in COUNT_KEYS}, "events": [],
        }
        if kind:
            s["kind"] = kind
            s["visitor"] = True
        self.sessions.append(s)
        return s

    def mark_visitor(self) -> bool:
        """Visitor mode was on during the active session (the panel shows a pill). True if it changed."""
        s = self.active
        if s is None or s.get("visitor"):
            return False
        s["visitor"] = True
        return True

    def recompute(self, session_id: str | None) -> None:
        s = self.get_session(session_id)
        if s is not None:
            recompute_counts(s)

    def summaries(self) -> list[dict]:
        """Session metadata and event counts (without the full events array), oldest-last."""
        out = []
        for s in self.sessions:
            out.append({
                "id": s["id"],
                "started": s["started"],
                "ended": s.get("ended"),
                "mode": s.get("mode"),
                "initial_state": s.get("initial_state"),
                "end_reason": s.get("end_reason"),
                "by": s.get("by"),
                "disarmed_by": s.get("disarmed_by"),
                "bypassed": list(s.get("bypassed") or ()),
                "peak_level": s.get("peak_level", 0),
                "triggered": bool(s.get("triggered")),
                "resumed": bool(s.get("resumed")),
                "visitor": bool(s.get("visitor")),
                "kind": s.get("kind") or "arm",
                "counts": dict(s.get("counts") or {}),
                "incidents": incident_spans(s, self.visits),
                "event_count": sum(1 for e in (s.get("events") or ()) if not is_recording(e)),
                "primary_count": sum(
                    1 for e in (s.get("events") or ())
                    if not is_recording(e) and not (e.get("kind") == "action" and e.get("detail"))
                ),
            })
        return out

    def load(self, data: dict, confirm_threshold: float = 0.5) -> None:
        self.sessions.clear()
        self.system_events.clear()
        self.visits.clear()
        raw_sessions = data.get("sessions")
        if isinstance(raw_sessions, list):
            for s in raw_sessions[-self.max_sessions:]:
                if not isinstance(s, dict) or "id" not in s:
                    continue
                s = dict(s)
                evs = [e for e in (s.get("events") or ()) if isinstance(e, dict)]
                for e in evs:
                    close_interrupted(e, confirm_threshold)
                s["events"] = evs[-self.max_events_per_session:]
                recompute_counts(s)
                self.sessions.append(s)
        raw_sys = data.get("system_events")
        if isinstance(raw_sys, list):
            for e in raw_sys:
                if isinstance(e, dict):
                    close_interrupted(e, confirm_threshold)
                    self.system_events.append(e)
        raw_visits = data.get("visits")
        if isinstance(raw_visits, list):
            self.visits.extend(dict(v) for v in raw_visits if isinstance(v, dict) and "t0" in v)

    def prune(self, before: float) -> int:
        """Drop the sessions that ended before `before`, and the events outside sessions and the visitor-mode
        spans older than it (retention.keep). A session still open is kept whole. How many were dropped."""
        n = 0
        keep = [s for s in self.sessions if s.get("ended") is None or float(s["ended"]) >= before]
        if len(keep) != len(self.sessions):
            n += len(self.sessions) - len(keep)
            self.sessions.clear()
            self.sessions.extend(keep)
        sys_keep = [e for e in self.system_events if float(e.get("t") or 0) >= before]
        if len(sys_keep) != len(self.system_events):
            n += len(self.system_events) - len(sys_keep)
            self.system_events.clear()
            self.system_events.extend(sys_keep)
        vis = [v for v in self.visits if v.get("t1") is None or float(v["t1"]) >= before]
        if len(vis) != len(self.visits):
            n += len(self.visits) - len(vis)
            self.visits.clear()
            self.visits.extend(vis)
        return n

    def dump(self) -> dict:
        return {
            "sessions": list(self.sessions),
            "system_events": list(self.system_events),
            "visits": list(self.visits),
        }


INCIDENT_WINDOW = 300.0  # s: an incident this recent makes its camera, contact or siren glow orange on the panel


def recent_incidents(session: dict | None, now: float, window: float = INCIDENT_WINDOW) -> dict[str, dict[str, list]]:
    """What happened to each camera and contact in the last `window` s of an arm session (the panel's
    orange glow): {"cameras": {room: [{"what", "t"}...]}, "contacts": {entity: [...]}, "sirens": {key: [...]}},
    newest first; each glows on its own item (a door's dot, a siren's icon, a camera's picture).

    Counted: a contact opened (not during the exit delay: that's someone leaving), a person on a
    camera (detected and trusted, or confirmed by Gemini), a camera that stopped answering, a siren
    unreachable (alerted)."""
    out: dict[str, dict[str, list]] = {"cameras": {}, "contacts": {}, "sirens": {}}
    if not session:
        return out
    for ev in reversed(session.get("events") or ()):
        t = float(ev.get("t") or 0)
        if not 0 <= now - t <= window:
            continue  # not strictly in time order (a recording is dated from its clip's start)
        kind = ev.get("kind")
        if kind == "contact" and ev.get("entity") and ev.get("alarm") != ARMING:
            out["contacts"].setdefault(ev["entity"], []).append({"what": "opened", "t": t})
        elif kind == "camera" and ev.get("room") and ev.get("status") in (STATUS_HUMAN, STATUS_LIKELY_HUMAN):
            out["cameras"].setdefault(ev["room"], []).append({"what": "person", "t": t})
        elif kind == "tamper" and ev.get("event") == "camera_lost" and ev.get("room"):
            out["cameras"].setdefault(ev["room"], []).append({"what": "lost", "t": t})
        elif kind == "tamper" and ev.get("event") == "siren_lost" and ev.get("siren"):
            out["sirens"].setdefault(ev["siren"], []).append({"what": "lost", "t": t})
    return out
