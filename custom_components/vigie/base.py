"""Typing only: what Vigie's mixins use from each other, declared once for pyright.

The mixins (listeners, journal, sirens, cameras, cloud, privacy, tts, testing) are only ever
combined in `vigie.Vigie`; this base declares the attributes set in `Vigie.__init__` that a mixin
uses, and the methods one mixin calls on another. Nothing here exists at runtime. A method only its
own mixin (or `vigie.py`) calls needs no line here: declaring it would only add a copy of its
signature to keep in step.
"""

from __future__ import annotations

import asyncio
from collections import deque
from typing import TYPE_CHECKING, Any, Callable, Optional, Sequence

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.storage import Store

    from .capture import CamState
    from .core import CaptureIndex, CodeCheck, LiveHub, Command, GroupGate, Config, Engine, Quiet, RoomCheck, SessionManager, Verdict, VisitorWatch
    from .core.clients import Drive, VisionClient
    from .core.whatsapp import Waha


class VigieBase:
    hass: HomeAssistant
    cfg: Config
    engine: Engine
    sounds_on: bool
    camera_loud: bool
    house_privacy: bool
    _timers: dict[str, Callable[[], None]]
    _unsubs: list[Callable[[], None]]
    _checking_rooms: set[str]
    _save_handle: Optional[Callable[[], None]]
    _save_at: float
    _checking_garden: bool
    _automation_ctx: dict[str, str]
    sessions: SessionManager
    history: dict[str, deque]
    last_check: Optional[dict]
    llm_calls: deque
    prompts: dict[str, str]
    _cams: dict[str, CamState]
    live: LiveHub
    area_events: dict[str, deque]
    _capture: Optional[dict]
    _capture_pending: Optional[tuple]
    _capture_wait: bool
    capture_index: CaptureIndex
    _purging: bool
    _measuring: bool
    storage_stats: Optional[dict]
    _incident_files: dict[str, set[str]]
    _reports: dict[str, dict]
    _last_frame: dict[str, tuple[str, float]]
    _trusted_at: dict[str, float]
    _store: Store
    vision: Optional[VisionClient]  # the vision model (None: none configured)
    drive: Optional[Drive]
    _upload_sem: asyncio.Semaphore
    _backfill_sem: asyncio.Semaphore
    _upload_refresh: Optional[Callable[[], None]]
    _siren_lock: asyncio.Lock
    _sounding: dict[str, object]
    _sound_timers: dict[str, Callable[[], None]]
    _sound_played: dict[str, float]
    llm_stats: dict
    uploads: dict
    _stuck: dict[str, Callable[[], None]]
    _ping_rooms: dict[str, str]
    _siren_keys: dict[str, str]
    _person_rooms: dict[str, str]
    _privacy_tasks: dict[str, asyncio.Task]
    _privacy_want: dict[str, tuple]
    _last_trigger_reason: str
    _leds_task: Optional[asyncio.Task]
    _leds_want: Optional[bool]
    door_events: dict[str, deque]
    _door_busy: set[str]
    _door_last: dict[str, dict]
    _person_busy: set[str]
    _rec_seen: dict[str, set[str]]
    _scanning_recordings: bool
    _frame_tried: set[str]
    quiet: Quiet  # off, the silent alarm or a visit, and until when (core/visit.py)
    _saved_visit: Optional[dict]  # the visit in the Store, for start() (Engine.resume_visit)
    visitor_watch: VisitorWatch
    _wa_end_asked: bool
    _card_at: float
    wa_stats: dict
    waha: Optional[Waha]
    _wa_gate: GroupGate
    drill: Optional[dict]
    _drill_leftover: Optional[dict]
    last_summary: Optional[dict]
    _summarizing: bool
    _saved_alarm: Optional[dict]
    codes: CodeCheck

    if TYPE_CHECKING:
        def _cancel(self, name: str) -> None:
            ...

        async def _alarm(self, service: str) -> None:
            ...

        async def alarm_request(self, action: str, mode: Optional[str]=None, by: Optional[str]=None,
                                reason: str="") -> None:
            ...

        def _labels(self, sensors: Any) -> dict[str, str]:
            ...

        async def set_quiet(self, mode: str, until: Optional[float]=None, chat: str="", *,
                              source: str="", by_wifi: bool=False, exit_delay: bool=False) -> bool:
            ...

        def _schedule_silent_end(self) -> None:
            ...

        async def visit_not_expected(self) -> None:
            ...

        async def start_visit(self, who: str, source: str, until: Optional[float]=None) -> bool:
            ...

        def visitors_sync(self) -> None:
            ...

        def _visitors_mode_changed(self, by_wifi: bool) -> None:
            ...

        def _group_messages(self, post: Any) -> list[tuple[str, tuple]]:
            ...

        async def _wa_send_all(self, chat: str, messages: list[tuple[str, tuple]], prefix: str="") -> int:
            ...

        def _drill_abort(self, why: str) -> None:
            ...

        def drill_state(self) -> Optional[dict]:
            ...

        async def drill_stop(self, reason: str="stopped") -> None:
            ...

        async def summarize(self, incident: str, test: bool=False) -> None:
            ...

        async def _sound_on(self, entity: str, seconds: Optional[float]=None) -> None:
            ...

        def strong_models(self) -> tuple:
            ...

        def sound_url(self) -> str:
            ...

        async def _room_check(self, room: str, paths: list[str], gap: Optional[float], before_alarm: bool,
                              situation: str, ctx: Optional[dict]=None, budget: float=75) -> Optional[RoomCheck]:
            ...

        def _history_add(self, room: str, entry: dict, *, record_session: bool=True) -> dict:
            ...

        def _history_finish(self, entry: dict) -> dict:
            ...

        def _on_session_alarm(self, old: Optional[str], new: Optional[str], attrs: dict,
                              *, startup: bool=False, bypass_labels: Optional[list[str]]=None) -> None:
            ...

        async def _llm_verdict(self, models: tuple, images: list[str], n_frames: int, hd: bool,
                               ctx: Optional[dict]=None, phrase: Optional[str]=None) -> Optional[Verdict]:
            ...

        async def _log(self, message: str, *, detail: bool=True, action: Optional[str]=None,
                       rooms: Optional[Sequence[Optional[str]]]=None) -> None:
            ...

        async def _notify(self, title: str, message: str, data: Optional[dict]=None) -> None:
            ...

        def vacation_alarm_changed(self, old: Optional[str], new: str) -> None:
            ...

        def vacation_is_own(self, context: Any) -> bool:
            ...

        async def _each(self, what: str, jobs: dict[str, Any]) -> None:
            ...

        def is_capturing(self, room: str) -> bool:
            ...

        def _private(self, room: str) -> bool:
            ...

        def _contact_room(self, entity: str) -> Optional[str]:
            ...

        def incident_capture(self) -> Optional[dict]:
            ...

        def capture_paths(self, since: float, until: float, rooms: Any=None) -> list[tuple[float, str, str, bool]]:
            ...

        def _send_to_incident(self, files: list[str], folder: str, quiet: bool=False) -> None:
            ...

        def _evidence(self, files: list[str], quiet: bool=False) -> None:
            ...

        def prune_journal(self, now: Optional[float]=None) -> int:
            ...

        def _door_event(self, entity: str, state: str) -> None:
            ...


        def _save(self, delay: float=10) -> None:
            ...

        def _cam(self, room: str) -> CamState:
            ...

        def _urgent(self, rooms: Any) -> Any:
            ...

        async def _snap(self, room: str, kind: str, path: str, low: bool=False, max_age: Optional[float]=None) -> bool:
            ...

        def _leave_alone(self, st: CamState, kind: str) -> bool:
            ...

        def _latest(self, room: str, max_age: float=60) -> Optional[tuple[str, float, str]]:
            ...

        def capture_anchor(self, next_in: float=0) -> None:
            ...

        async def _say(self, speaker_key: str, text: str, volume: Optional[float]=None) -> None:
            ...

        async def _siren_sound(self, key: str, purpose: str) -> None:
            ...

        def _spawn(self, coro: Any, what: str, on_error: Optional[Callable[[], Any]]=None) -> asyncio.Task:
            ...


        def _run(self, cmds: list[Command]) -> None:
            ...

        async def _upload_one(self, path: str, folder: str, sem: Optional[asyncio.Semaphore]=None,
                              name: Optional[str]=None) -> bool:
            ...

        async def _report_loop(self, inc: dict) -> None:
            ...

        async def _ensure_in_folder(self, paths: list[str], folder: str) -> int:
            ...

        async def _chain(self, models: tuple, prompt: str, paths: list[str], schema: dict,
                         parse: Callable[[dict, str], Any], budget: float=90, per_call: float=40,
                         ctx: Optional[dict]=None) -> Any:
            ...


        async def handle(self, cmds: list[Command]) -> None:
            ...

        def refresh(self) -> None:
            ...

        def request_privacy(self, on: bool, away: bool, rooms: Optional[list]=None) -> None:
            ...
