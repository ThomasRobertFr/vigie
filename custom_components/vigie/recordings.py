"""Vigie runtime: a camera's own recordings (its FTP uploads) become camera events.

`cameras.<name>.recordings` is a folder the camera uploads into (by default `YYYY/MM/DD/*.jpg|mp4`). Every
`RECORDINGS_POLL` s today's and yesterday's folders are listed; a clip and its picture, once their
upload has settled, become one event of that camera: in its history (the events database, so in the Store,
the panel's timelines and ◀ ▶), not in the arm session's journal (like the periodic snapshots). A `trace`:
no LLM, no copy (the files are already on HA's disk; purge.py deletes them after retention.recordings).
A picture that comes after its event was recorded is added to it; a clip without any picture gets a
frame taken from it with ffmpeg (`<day folder>/frames/`)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from datetime import timedelta
from typing import Any, Optional

from homeassistant.core import callback
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import dt as dt_util

from .base import VigieBase
from .const import RECORDINGS_BACKFILL, RECORDINGS_LIVE, RECORDINGS_POLL
from .core import STATUS_TRACE, Recording, group_recordings, recording_path, recording_subs, settled
from .util import _list_recordings

_LOGGER = logging.getLogger(__package__)


class RecordingsMixin(VigieBase):
    """Recordings folders -> camera events. Mixed into Vigie (vigie.py)."""

    def _start_recordings(self) -> None:
        if not any(c.recordings for c in self.cfg.cameras.values()):
            return
        for room, hist in self.history.items():  # what a previous run already recorded
            for ev in hist:
                if ev.get("why") == "recording":
                    self._rec_seen.setdefault(room, set()).update(ev.get("files") or ())

        @callback
        def _tick(_now: Any = None) -> None:
            self._spawn(self._scan_recordings(), "recordings scan")

        self._unsubs.append(async_track_time_interval(self.hass, _tick, timedelta(seconds=RECORDINGS_POLL)))
        self._unsubs.append(async_call_later(self.hass, 20, _tick))  # and soon after start

    async def _scan_recordings(self) -> None:
        if self._scanning_recordings:
            return
        self._scanning_recordings = True
        try:
            today = dt_util.now()
            for room, cam in self.cfg.cameras.items():
                if cam.recordings:
                    subs = recording_subs([today - timedelta(days=1), today], cam.recordings_folders)
                    await self._scan_room(room, cam.recordings, subs, cam.recordings_time)
            # clips still in a history (the others can't come back: no unbounded growth)
            self._frame_tried &= {ev.get("video") for h in self.history.values() for ev in h if ev.get("video")}
        finally:
            self._scanning_recordings = False

    async def _scan_room(self, room: str, base: str, subs: list[str], time_format: str) -> None:
        listing = await self.hass.async_add_executor_job(_list_recordings, base, subs)
        seen = self._rec_seen.setdefault(room, set())
        now = time.time()
        for sub in subs:
            # every file of the day, seen or not: a late picture joins the event its clip already made
            files = [(name, mtime) for d, name, mtime in listing if d == sub]
            for rec in group_recordings(files, time_format):
                paths = [recording_path(base, sub, n) for n in rec.names]
                if all(p in seen for p in paths) or not settled(rec, now):
                    continue  # nothing new, or still being uploaded: next time
                t = dt_util.as_timestamp(rec.start.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE))
                old = self._recording_event(room, paths) if any(p in seen for p in paths) else None
                seen.update(paths)
                if old is not None:
                    self._extend_recording(old, base, sub, rec, now)
                elif now - t <= RECORDINGS_BACKFILL:
                    self._record_recording(room, base, sub, rec, t, now)
        # Only the listed files (today's and yesterday's sub-folders) can come again: forget the others.
        listed = {recording_path(base, d, name) for d, name, _ in listing}
        self._rec_seen[room] = seen & listed
        await self._clip_frames(room)

    def _recording_event(self, room: str, paths: list[str]) -> Optional[dict]:
        """The recording event already holding one of these files."""
        for ev in reversed(self.history.get(room, ())):
            if ev.get("why") == "recording" and any(p in (ev.get("files") or ()) for p in paths):
                return ev
        return None

    def _extend_recording(self, ev: dict, base: str, sub: str, rec: Recording, now: float) -> None:
        """A file arrived after its event was recorded: a picture taken later in the clip, or the clip
        of a picture that came first."""
        files = ev.setdefault("files", [])
        new = [p for n in rec.names if (p := recording_path(base, sub, n)) not in files]
        files += new
        jpgs = [p for p in new if not p.lower().endswith(".mp4")]
        frames = [f for f in ev.get("frames") or () if not ev.get("frame_from_clip")] + jpgs
        if frames:
            ev["frames"], ev["frame_from_clip"] = frames, False
        if rec.mp4 and not ev.get("video"):
            ev["video"] = recording_path(base, sub, rec.mp4)
        ev["done"] = max(float(ev.get("done") or 0), rec.mtime)
        self._save()
        self.refresh()
        if now - float(ev.get("t", 0)) <= RECORDINGS_LIVE and self.engine.capture:
            self._spawn(self._ensure_in_folder(new, self.engine.capture), "Drive upload")

    def _record_recording(self, room: str, base: str, sub: str, rec: Recording, t: float, now: float) -> None:
        live = now - t <= RECORDINGS_LIVE  # an older one (after a restart) isn't part of what is happening now
        jpgs = [recording_path(base, sub, n) for n in (rec.jpg, *rec.extra) if n]
        mp4 = recording_path(base, sub, rec.mp4) if rec.mp4 else None
        files = [*jpgs, *([mp4] if mp4 else [])]
        self._history_add(room, {
            "t": t, "done": rec.mtime, "mode": "recording", "why": "recording", "status": STATUS_TRACE,
            "frames": jpgs, "video": mp4, "files": files,
            "alarm": self.engine.state if live else None,
        }, record_session=live and self.sessions.active is not None)  # an arm session's event (journal, band,
        # incident report); disarmed (about 200 a day), only on the camera's timeline
        if live and self.engine.capture:  # an incident runs: its evidence goes to the incident's folder
            self._spawn(self._ensure_in_folder(files, self.engine.capture), "Drive upload")

    async def _clip_frames(self, room: str) -> None:
        """A clip the camera sent no picture with: a frame from it (`<day folder>/frames/<clip>.jpg`), once."""
        for ev in list(self.history.get(room, ())):
            video = ev.get("video")
            if ev.get("why") != "recording" or ev.get("frames") or not video or video in self._frame_tried:
                continue
            self._frame_tried.add(video)
            d, name = os.path.split(video)
            out = f"{d}/frames/{os.path.splitext(name)[0]}.jpg"
            if await self.hass.async_add_executor_job(_nonempty, video) and await self._grab_frame(video, out):
                ev["frames"], ev["frame_from_clip"] = [out], True
                self._save()
                self.refresh()

    async def _grab_frame(self, video: str, out: str) -> bool:
        """One frame from a clip with HA's ffmpeg: 4 s in (where the camera's own picture usually is),
        else the first one (a shorter clip)."""
        if not await self.hass.async_add_executor_job(_prepare_frame, out):
            return True  # already there (a previous run)
        from homeassistant.components.ffmpeg import get_ffmpeg_manager
        binary = get_ffmpeg_manager(self.hass).binary
        for seek in ("4", "0"):
            try:
                proc = await asyncio.create_subprocess_exec(
                    binary, "-hide_banner", "-loglevel", "error", "-y", "-ss", seek, "-i", video,
                    "-frames:v", "1", "-q:v", "3", out,
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            except OSError as e:
                _LOGGER.warning("recording frame of %s: %s", video, e)
                return False
            try:
                _, err = await asyncio.wait_for(proc.communicate(), 30)
            except TimeoutError:  # never left running in the background
                _LOGGER.warning("recording frame of %s: ffmpeg still running after 30 s, killed", video)
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
                return False
            if proc.returncode == 0 and await self.hass.async_add_executor_job(_nonempty, out):
                return True
            _LOGGER.debug("recording frame of %s at %s s: %s", video, seek, err.decode(errors="replace")[-300:])
        _LOGGER.warning("recording frame of %s: ffmpeg gave no image", video)
        return False

def _prepare_frame(out: str) -> bool:
    """Make its folder; False if the frame already exists."""
    if _nonempty(out):
        return False
    os.makedirs(os.path.dirname(out), exist_ok=True)
    return True


def _nonempty(path: str) -> bool:
    try:
        return os.path.getsize(path) > 0
    except OSError:
        return False
