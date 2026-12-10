"""Vigie runtime: vision model calls and Drive uploads, with today's stats.

Vision model calls (HTTP: core/clients.py):
- `fast` and `strong` are chains of model names, tried in order. A chain has a 90 s budget, each call up
  to 40 s (a camera check: 75 s and 30 s), so an outage never blocks the checks for minutes.
- Every call goes to the call log (the panel's "LLM calls"): prompt, images, answer or error, duration,
  tokens.

Drive uploads (HTTP: core/clients.py):
- Two sets of slots, so neither waits behind the other: UPLOAD_PARALLEL for what comes live (the
  capture, events, the report), BACKFILL_PARALLEL for the incident's backfill and the report's missing
  pictures.
- Drive takes ~2 s to create a file whatever its size, so the backfill sends its pictures as tar.gz
  archives of 5 min each (incident.py, core.capstore.backfill_chunks): an hour of pictures (~1 GB) in
  ~20 s instead of ~30 min one file per picture. An archive that fails all its tries is sent once more,
  then given up (journalled).
- A failed HD frame upload sends one notification. A test upload runs daily at 12:00 and notifies only
  on failure.

Today's stats (LLM calls, tokens and errors per model; Drive files, size and errors) are kept in the
Store and shown on the panel ("Cloud today").
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import random
import time
import uuid
from typing import Any, Callable, Optional

from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .core import (
    PERSON_SCHEMA,
    ROOM_CHECK_SCHEMA,
    RoomCheck,
    Verdict,
    frames_phrase,
    household_part,
    is_hd,
    room_check_prompt,
)
from .const import CHECK_BUDGET, CHECK_CALL_TIMEOUT
from .core.clients import MULTIPART_MAX, ApiError
from .util import _read_bytes, _remove, _write_file, day_stats

from .base import VigieBase

_LOGGER = logging.getLogger(__package__)

MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".mp4": "video/mp4", ".txt": "text/plain", ".html": "text/html",
        ".gz": "application/gzip"}


def _load(path: str) -> tuple[bytes | str, int]:
    """What an upload sends: the file's content, or its path when it is streamed (over MULTIPART_MAX); its size."""
    size = os.path.getsize(path)
    return (path if size > MULTIPART_MAX else _read_bytes(path)), size


class CloudMixin(VigieBase):
    """Vision model calls and Drive uploads, with today's stats. Mixed into Vigie (vigie.py)."""

    def _send_to_incident(self, files: list[str], folder: str, quiet: bool = False) -> None:
        """These files to the incident's Drive folder, in the background, each once (claimed in
        `_incident_files`, as the backfill and the report do; a failed one is free again)."""
        if not files or not self.drive:
            return
        sent = self._incident_files.setdefault(folder, set())
        new = [f for f in files if os.path.basename(f) not in sent]
        sent.update(os.path.basename(f) for f in new)
        if new:
            self._spawn(self._upload_batch(new, folder, quiet), "Drive upload")

    def _evidence(self, files: list[str], quiet: bool = False) -> None:
        """Pictures taken for an event (person check, door, check): to the incident's Drive folder while
        one runs (from the countdown on), else kept locally only."""
        if self.engine.capture:
            self._send_to_incident(files, self.engine.capture, quiet)

    async def _upload_batch(self, files: list[str], folder: str, quiet: bool) -> None:
        results = await asyncio.gather(*(self._upload_one(f, folder) for f in files))
        failed = [f for f, ok in zip(files, results) if not ok]
        for f in failed:
            self._incident_files.get(folder, set()).discard(os.path.basename(f))
        if failed and not quiet:
            err = (self.uploads.get("last_error") or {}).get("error", "?")
            await self._notify(self.cfg.t("journal.drive_upload_failed_title"),
                               self.cfg.t("journal.drive_upload_failed", failed=len(failed), total=len(files),
                                          file=os.path.basename(failed[0]), error=err),
                               {"tag": "gdrive_upload_error", "level": "important"})

    async def _upload_one(self, path: str, folder: str, sem: Optional[asyncio.Semaphore] = None,
                          name: Optional[str] = None) -> bool:
        """One local file -> Drive sub-folder `folder`, named `name` (default: the file's). 4 tries, longer
        pauses (with jitter) after Google's rate limit. `sem`: the upload slots (default: the live ones).
        A file over MULTIPART_MAX (clips, the incident's archives) is streamed from disk."""
        name = name or os.path.basename(path)
        if self.drive is None:
            return False
        mime = MIME.get(os.path.splitext(name)[1].lower(), "application/octet-stream")
        try:
            src, size = await self.hass.async_add_executor_job(_load, path)
        except OSError as err:
            return self._upload_done(name, None, f"not readable: {err.strerror or err}")
        last: Optional[ApiError] = None
        for attempt, pause in enumerate((0, 3, 10, 30)):
            if pause:
                if last is not None and last.rate_limited:
                    pause *= 1 + random.random()  # spread the retries: they'd all hit the limit again together
                await asyncio.sleep(pause)  # outside the semaphore: other files go on meanwhile
            try:
                async with sem or self._upload_sem:
                    await self.drive.upload(name, src, mime, await self.drive.subfolder(folder))
                return self._upload_done(name, size, None)
            except ApiError as err:
                last = err
                _LOGGER.warning("vigie: Drive upload %s (try %d): %s", name, attempt + 1, err)
                if err.status == 404:
                    self.drive.forget(folder)  # the folder was deleted in Drive: recreate it next try
                elif not err.retryable:
                    break
            except Exception as err:  # noqa: BLE001 - counted as a failed upload, never raised
                _LOGGER.exception("vigie: Drive upload %s failed", name)
                return self._upload_done(name, None, f"{type(err).__name__}: {err}")
        return self._upload_done(name, None, str(last))

    def _upload_done(self, name: str, size: Optional[int], error: Optional[str]) -> bool:
        st = day_stats(self.uploads, ok=0, failed=0, bytes=0)
        if error is None:
            st["ok"] += 1
            st["bytes"] += size or 0
            st["last_ok"] = time.time()
        else:
            st["failed"] += 1
            st["last_error"] = {"t": time.time(), "file": name, "error": error[:200]}
        self._save()
        if self._upload_refresh is None:  # the panel's counters: once every 2 s at most (an incident: ~5 files a second)
            def _go(_now: Any) -> None:
                self._upload_refresh = None
                self.refresh()
            self._upload_refresh = async_call_later(self.hass, 2, _go)
        return error is None

    async def drive_test(self, notify: bool) -> bool:
        """Upload a tiny text file to the `tests` sub-folder; notify the owner if it fails."""
        if not self.drive:
            await self._log("☁️ Drive test: Drive is not configured")
            return False
        path = f"{self.cfg.storage.tests}/drive_test_{dt_util.now().strftime('%Y%m%d_%H%M%S')}.txt"
        await self.hass.async_add_executor_job(_write_file, path, b"vigie drive test\n")
        ok = await self._upload_one(path, "tests")
        await self.hass.async_add_executor_job(_remove, path)
        err = (self.uploads.get("last_error") or {}).get("error", "?")
        await self._log("☁️ Drive test: " + ("ok" if ok else f"FAILED ({err})"))
        if not ok:
            await self._notify(self.cfg.t("journal.drive_test_failed_title"),
                               self.cfg.t("journal.drive_test_failed", error=err),
                               {"tag": "gdrive_upload_error", "level": "important"})
        elif notify:
            await self._notify(self.cfg.t("journal.drive_test_ok_title"), self.cfg.t("journal.drive_test_ok"))
        return ok

    # ------------------------------------------------------------------ the vision model
    async def _ask(self, model: str, prompt: str, paths: list[str], schema: dict, timeout: float = 40,
                   ctx: Optional[dict] = None) -> dict:
        """One vision model call; counts it in today's stats and keeps it in the call log (panel):
        prompt, images, answer or error, duration. Raises ApiError."""
        ctx = ctx if ctx is not None else {}
        key = hashlib.sha1(prompt.encode()).hexdigest()[:10]
        self.prompts[key] = prompt
        call: dict[str, Any] = {"id": uuid.uuid4().hex[:10], "t": time.time(), "kind": ctx.get("kind", "?"),
                                "room": ctx.get("room"), "model": model, "prompt": key, "images": list(paths),
                                "answer": None, "error": None, "duration": None, "usage": None}
        self.llm_calls.append(call)
        ctx.setdefault("calls", []).append(call["id"])
        st = day_stats(self.llm_stats, models={})
        m = st["models"].setdefault(model, {"calls": 0, "errors": 0, "in": 0, "out": 0})
        m["calls"] += 1
        start = time.monotonic()
        try:
            if self.vision is None:  # no vision model: nothing calls this then (Config.llm)
                raise ApiError(0, "no vision model configured (gemini or openai)", "config")
            images = await self.hass.async_add_executor_job(lambda: [_read_bytes(p) for p in paths])
            data, usage = await self.vision.ask(model, prompt, images, schema, timeout=timeout)
        except ApiError as err:
            m["errors"] += 1
            st["last_error"] = {"t": time.time(), "model": model, "kind": err.kind, "error": err.message[:200]}
            call["error"] = f"{err.kind}: {err.message[:300]}"
            raise
        except OSError as err:
            call["error"] = f"image not readable: {err}"
            raise
        finally:
            call["duration"] = round(time.monotonic() - start, 1)
            self._save()
            self.refresh()
        call["answer"], call["usage"] = data, usage
        m["in"] += usage["in"]
        m["out"] += usage["out"] + usage["thoughts"]
        return data

    async def _chain(self, models: tuple, prompt: str, paths: list[str], schema: dict,
                     parse: Callable[[dict, str], Any], budget: float = 90, per_call: float = 40,
                     ctx: Optional[dict] = None) -> Any:
        """Try the models in order until one gives a usable answer (parse() not None).

        Each call gets up to `per_call` s, the whole chain `budget` s: during an outage the checks
        aren't blocked for minutes. 2 s between calls (per-minute quota). The call ids go to ctx["calls"]."""
        deadline = time.monotonic() + budget
        for i, model in enumerate(models):
            if i:
                await asyncio.sleep(2)
            left = deadline - time.monotonic()
            if left < 8:
                _LOGGER.warning("vigie: model chain out of time before %s", model)
                return None
            try:
                result = parse(await self._ask(model, prompt, paths, schema, timeout=min(per_call, left), ctx=ctx),
                               model)
                if result is not None:
                    return result
                _LOGGER.warning("vigie: %s gave an unusable answer", model)
            except ApiError as err:  # next model
                _LOGGER.warning("vigie: %s failed (%s): %s", model, err.kind, err.message)
            except OSError as err:
                _LOGGER.warning("vigie: image not readable: %s", err)
                return None
        return None

    async def _llm_verdict(self, models: tuple, images: list[str], n_frames: int, hd: bool,
                           ctx: Optional[dict] = None, phrase: Optional[str] = None) -> Optional[Verdict]:
        """`phrase`: how the images are described, instead of `frames_phrase` (the capture's images)."""
        message = self.cfg.prompts.person.format(frames=phrase or frames_phrase(n_frames, hd),
                                                 household=household_part(self.cfg.prompts.household))
        return await self._chain(models, message, images, PERSON_SCHEMA, Verdict.from_dict, ctx=ctx)

    async def _room_check(self, room: str, paths: list[str], gap: Optional[float], before_alarm: bool,
                          situation: str, ctx: Optional[dict] = None,
                          budget: float = CHECK_BUDGET) -> Optional[RoomCheck]:
        """One camera's check (previous image + latest, or the latest alone) with the strong models (the fast ones in a cheap
        rehearsal). `budget`: what the check has left for the model calls (all models)."""
        prompt = room_check_prompt(room, gap, before_alarm, room == self.cfg.garden.zone, situation,
                                   self.cfg.cameras[room].note, hd=tuple(is_hd(p) for p in paths),
                                   template=self.cfg.prompts.camera_check, garden_note=self.cfg.prompts.garden_note,
                                   household=self.cfg.prompts.household)
        return await self._chain(self.strong_models(), prompt, paths, ROOM_CHECK_SCHEMA, RoomCheck.from_dict,
                                 budget=budget, per_call=CHECK_CALL_TIMEOUT, ctx=ctx)
