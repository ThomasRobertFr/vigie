"""Vigie runtime: camera checks, the person check and the garden check.

Every image comes from capture.py: the capture's latest frames (it runs all the time), else, for a camera
it doesn't take, one request through `_snap` (one at a time per camera, short timeouts). Pictures go to
Drive only during an incident (`_evidence`).

Person check (rules: core/engine.py; mode table: docs/how-it-works.md):
1. While the capture takes the camera densely enough (core.capture_feeds_person_check), no request: wait
   3.5 s, then take the capture's last frames from 7 s before the detection (a Tapo's person event comes
   1 to 2 s late), SD and HD mixed; the prompt says so (core.sequence_phrase).
2. Otherwise up to `person_check.frames` direct frames ~1 s apart (stopping at the first failure), then an
   HD frame of the same scene (skipped if it fails).
3. The `fast` models with the JSON schema; if the answer is human or its confidence is at least
   `escalate_threshold`, the `strong` models double-check and their verdict replaces the first.

Camera check (while the alarm goes off; every camera in parallel, one `strong` call each):
- No new image request: the capture's HD frame if under 25 s old, else its latest direct image (marked
  "(SD)" in the journal), with the camera's previous image (its last check, else the capture's first of
  the incident, else its latest timeline image of the last 15 min) and the real gap between them. Outside
  a capture (the garden watch, `vigie.check_cameras`) it asks for one HD frame, else a direct image.
- The prompt gives each image's resolution and, when the two differ, says a difference in sharpness is
  not a change. The model answers: a human (with a confidence), a pet, signs of a burglary between the
  two (ignoring what the alarm itself changes: lights, blinds, night vision), a description.
- Up to 90 s per camera. Each camera on its own: a person it sees is acted on as soon as its answer comes,
  and a camera still checking skips the next rounds while the others go on. Burglary signs are reported
  once per round. A result only applies to the incident it was started for.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import os
import time
from typing import Any, Optional

from homeassistant.util import dt as dt_util

from .util import media_url
from .const import (CHECK_BUDGET, CHECK_FRAME_WAIT, CHECK_TOTAL, HD_MAX_AGE, PERSON_CAPTURE_BEFORE,
                    PERSON_CAPTURE_WAIT, TRUSTED_HISTORY_EVERY)
from .core import (
    capture_feeds_person_check,
    ALARM_GOING_OFF,
    GARDEN_WATCH,
    STATUS_LIKELY_HUMAN,
    STATUS_POSSIBLE_HUMAN,
    STATUS_TRACE,
    CheckCameras,
    RoomCheck,
    classify_camera_event,
    sequence_phrase,
)

from .base import VigieBase

_LOGGER = logging.getLogger(__package__)


class CamerasMixin(VigieBase):
    """Camera checks, the person check and the garden check. Mixed into Vigie (vigie.py)."""

    # ------------------------------------------------------------------ camera checks
    def _previous_frame(self, room: str, now: float) -> Optional[tuple[str, float]]:
        """The image to compare with, of the last 15 min: the last check's, else, during an incident, the
        capture's latest image before it started (the countdown), else its image of about 30 s before (a
        garden check while armed), else the latest of the timeline."""
        last = self._last_frame.get(room)
        if last and now - last[1] < 900:
            return last
        cap = self._capture
        inc = cap["incident"] if cap is not None else None
        if inc is not None and room in inc["first"]:
            return inc["first"][room]
        if cap is not None:
            older = self.capture_paths(now - 900, now - 25, [room])
            if older:
                return older[-1][1], older[-1][0]
        # events and door events, newest first
        events = sorted([*self.history.get(room, ()), *self.door_events.get(room, ())], key=lambda e: e.get("t", 0))
        for ev in reversed(events):
            if now - ev.get("t", 0) >= 900:
                break
            img = ev.get("hd") or (ev.get("frames") or [None])[-1]
            if img:
                return img, ev["t"]
        return None

    def _fresh_frame(self, room: str, exclude: Optional[str]) -> Optional[tuple[str, str, float]]:
        """The capture's image for a check: its HD frame if recent, else its latest direct image."""
        st, now = self._cam(room), time.time()
        hd, direct = st.latest.get("hd"), st.latest.get("direct")
        if hd and hd[0] != exclude and now - hd[1] <= HD_MAX_AGE:
            return hd[0], "hd", hd[1]
        if direct and direct[0] != exclude and now - direct[1] <= 3 * self.cfg.capture.every:
            return direct[0], "direct", direct[1]
        return None

    async def _check_image(self, room: str, path: str, exclude: Optional[str]) -> Optional[tuple[str, str, float]]:
        """(image, source, time) for a check. During a capture: its images, never a new request.
        Otherwise one HD frame (else a direct image) into `path`, uploaded."""
        cap = self._capture
        if cap is not None and room in cap["rooms"]:
            deadline = time.monotonic() + CHECK_FRAME_WAIT
            while (got := self._fresh_frame(room, exclude)) is None and time.monotonic() < deadline:
                await asyncio.sleep(0.5)
            return got
        cam = self.cfg.cameras[room]
        for kind in ("hd", "direct"):
            out = path.replace(".jpg", "_hd.jpg") if kind == "hd" else path  # "_hd.jpg": an HD image (prompts, panel)
            if (kind == "direct" or cam.hd) and await self._snap(room, kind, out):
                self._evidence([out])
                return out, kind, time.time()
        _LOGGER.warning("vigie: no image at all from the %s camera", room)
        return None

    async def _check_room(self, room: str, folder: str, situation: str = ALARM_GOING_OFF,
                          mode: str = "check", why: Optional[str] = None,
                          deadline: Optional[float] = None) -> tuple[str, Optional[RoomCheck], dict]:
        """One camera: latest image -> Gemini with the previous image -> its timeline.

        `deadline` (monotonic): when the whole check is given up; Gemini gets what the image left of it."""
        if deadline is None:
            deadline = time.monotonic() + CHECK_TOTAL
        now = time.time()
        stamp = dt_util.now().strftime("%H%M%S")
        path = f"{self.cfg.storage.root}/{folder}/{folder}_check_{stamp}_{room}.jpg"
        reason = why or ("garden_watch" if mode == "garden" else "alarm_check")
        entry: dict[str, Any] = {"t": now, "mode": mode, "why": reason, "incident": folder}
        prev = self._previous_frame(room, now)
        if prev is not None and not await self.hass.async_add_executor_job(os.path.exists, prev[0]):
            prev = None
        got = await self._check_image(room, path, prev[0] if prev else None)
        if got is None:
            entry["done"] = time.time()
            entry["status"] = STATUS_TRACE
            self._history_add(room, entry)
            return room, None, entry
        image, source, taken = got
        self._last_frame[room] = (image, taken)
        gap = None if prev is None else taken - prev[1]
        before = (situation == ALARM_GOING_OFF and prev is not None and self.engine.incident == folder
                  and prev[1] < self.engine.incident_started)
        entry.update({"frames": ([prev[0]] if prev else []) + [image], "source": source,
                      "gap": None if gap is None else round(gap)})
        ctx: dict[str, Any] = {"kind": mode, "room": room}
        budget = min(CHECK_BUDGET, deadline - time.monotonic() - 1)
        res = await self._room_check(room, entry["frames"], gap, before, situation, ctx, budget=budget)
        verdict_dict = None if res is None else dataclasses.asdict(res)
        entry.update({
            "verdict": verdict_dict,
            "calls": ctx.get("calls", []),
            "done": time.time(),
            "burglary": bool(res and res.burglary),
            "status": classify_camera_event(mode, res, self.cfg.person_check.confirm, has_images=True),
        })
        self._history_add(room, entry)
        return room, res, entry

    async def _check_room_capped(self, room: str, folder: str,
                                 why: Optional[str] = None) -> tuple[str, Optional[RoomCheck], dict]:
        """_check_room within CHECK_TOTAL s; a timeout or a crash is that camera's result only."""
        try:
            async with asyncio.timeout(CHECK_TOTAL):
                return await self._check_room(room, folder, why=why)
        except Exception as err:  # noqa: BLE001 - TimeoutError included
            what = "timed out" if isinstance(err, TimeoutError) else f"failed: {type(err).__name__} {err}"
            if not isinstance(err, TimeoutError):
                _LOGGER.exception("vigie: check of %s failed", room)
            entry = {"mode": "check", "why": why or "alarm_check", "status": STATUS_TRACE, "incident": folder,
                     "error": what, "done": time.time()}
            self._history_add(room, entry)
            return room, None, entry

    def _seen(self, res: Optional[RoomCheck]) -> bool:
        return res is not None and res.human and res.confidence >= self.cfg.person_check.confirm

    async def check_cameras(self, cmd: CheckCameras) -> None:
        """Every camera in parallel, each compared with its previous image (alarm going off).

        Each camera on its own: a person seen is acted on as soon as that camera's answer comes, and
        a camera whose previous check is still running (a slow Gemini answer) skips this round only."""
        busy = [r for r in cmd.rooms if r in self._checking_rooms]
        rooms = [r for r in cmd.rooms if r not in self._checking_rooms]
        if busy:
            _LOGGER.info("vigie: previous check of %s still running, skipped this round", ", ".join(busy))
        if not rooms:
            return
        self._checking_rooms.update(rooms)  # each camera leaves it when its own check is over (_check_one)
        self.capture_anchor(cmd.next_in)  # the HD frames are timed for the next round
        results = await asyncio.gather(*(self._check_one(r, cmd) for r in rooms))
        status: dict[str, str] = {}
        for room, res, entry in results:
            if entry.get("error"):
                status[room] = entry["error"]
            elif not entry["frames"]:
                status[room] = "no image"
            elif res is None:
                status[room] = "LLM unavailable"
            else:
                status[room] = (f"human {res.confidence:.0%}" if self._seen(res) else "nobody") + (
                    " + changes" if res.burglary else "") + (" (SD)" if entry.get("source") == "direct" else "")
        status.update({r: "still checking" for r in busy})
        models = sorted({res.model for _, res, _ in results if res is not None})
        await self._log("📷 check: " + " · ".join(f"{r} {s}" for r, s in status.items())
                        + (f" ({', '.join(models)})" if models else ""))
        self.last_check = {"t": time.time(), "incident": cmd.incident, "rooms": status}
        # Reported only (never a human sign): one notification for the round, after every camera.
        changes = {room: res.changes or res.description for room, res, _ in results
                   if res is not None and res.burglary}
        await self.handle(self.engine.changes_seen(changes, cmd.incident))

    async def _check_one(self, room: str, cmd: CheckCameras) -> tuple[str, Optional[RoomCheck], dict]:
        """One camera of a round; a person seen goes to the engine at once (not after the slowest camera)."""
        try:
            room, res, entry = await self._check_room_capped(room, cmd.incident, why=cmd.why)
            if res is not None and self._seen(res):
                frames = entry.get("frames") or []  # [previous image, this check's image]
                await self.handle(self.engine.human_seen([room], f"{room} : {res.description}", cmd.incident,
                                                         image=media_url(frames[-1]) if frames else ""))
        finally:
            self._checking_rooms.discard(room)  # its next round may start, even if others are still running
        return room, res, entry

    # ------------------------------------------------------------------ person check
    async def _person_capture_frames(self, room: str, n: int) -> list[tuple[str, float, bool]]:
        """While the capture runs on this camera: its last `n` images around a person detection
        (path, epoch, hd), from PERSON_CAPTURE_BEFORE s before it (the camera's own detection comes
        late) to PERSON_CAPTURE_WAIT s after it (waited for). [] if it doesn't run, has none, or is too
        sparse to hold `n` images in that window (`capture.every`)."""
        cap = self._capture
        if cap is None or room not in cap["rooms"]:
            return []
        if not capture_feeds_person_check(self.cfg.capture.every, n, PERSON_CAPTURE_BEFORE + PERSON_CAPTURE_WAIT):
            return []  # too sparse for a sequence: the check takes its own direct images
        since = time.time() - PERSON_CAPTURE_BEFORE
        await asyncio.sleep(PERSON_CAPTURE_WAIT)
        if self._capture is not cap:
            return []
        return [(path, t, hd) for t, path, _r, hd in self.capture_paths(since, time.time(), [room])][-n:]

    def _sensor_info(self, sensor: str) -> dict[str, str]:
        """The zone sensor that started a person check, as history keys: its entity, its name in HA, its kind."""
        if not sensor:
            return {}
        st = self.hass.states.get(sensor)
        cs = self.cfg.check_sensors().get(sensor)
        return {"sensor": sensor, "sensor_name": st.attributes.get("friendly_name", sensor) if st else sensor,
                **({"sensor_kind": cs.kind} if cs else {})}

    async def _person_check(self, room: str, mode: str, why: Optional[str] = None, sensor: str = "") -> None:
        cfg, cam = self.cfg, self.cfg.cameras[room]
        trig = self._sensor_info(sensor)  # what started it, for the history entry

        if mode == "trusted":
            # Pending or triggered: the capture is already taking this camera's images, no new
            # request. The engine is told at each detection; the timeline gets an entry every 15 s.
            latest = self._latest(room)
            img = latest[0] if latest else ""
            now = time.time()
            if now - self._trusted_at.get(room, 0) >= TRUSTED_HISTORY_EVERY:
                self._trusted_at[room] = now
                self._history_add(room, {"mode": mode, "why": why or "sensor_alarm_active", "status": STATUS_LIKELY_HUMAN,
                                         "frames": [img] if img else [], "done": now, **trig})
            await self.handle(self.engine.person_result(room, "trusted", None, 1 if img else 0, media_url(img)))
            return
        base = f"{self.cfg.storage.root}/{room}_{dt_util.now().strftime('%Y%m%d_%H%M%S_%f')}"
        hd_path = f"{base}_hd.jpg"
        frames: list[str] = []
        if mode == "evidence":
            reason = why or ("sensor_garden_watch" if (self.engine.garden_first is not None and room == cfg.garden.zone) else "sensor_cooldown")
        elif mode == "visit":
            reason = why or "sensor_visitor"
        elif mode in ("detect", "record"):
            reason = why or {"detect": "sensor_trusted", "record": "sensor_recorded"}[mode]
        else:
            reason = why or "sensor_llm"
        self._person_busy.add(room)  # a door burst borrows these pictures meanwhile (doors.py)
        entry = self._history_add(room, {"mode": mode, "why": reason, "status": STATUS_POSSIBLE_HUMAN, "pending": True,
                                         "frames": frames, **trig})
        try:
            n = cfg.person_check.frames
            phrase: Optional[str] = None
            hd_ok = False
            borrowed = await self._person_capture_frames(room, n)
            if borrowed:  # the capture runs: its images around the detection (on Drive during an incident)
                frames.extend(path for path, _t, _hd in borrowed)
                phrase = sequence_phrase([hd for _p, _t, hd in borrowed], cfg.capture.every)
                main_hd = next((path for path, _t, hd in reversed(borrowed) if hd), None)
            else:
                main_hd = None
                for i in range(1, n + 1):  # direct images ~1 s apart; stops at the first failure
                    path = f"{base}_{i}.jpg"
                    if not await self._snap(room, "direct", path):
                        break
                    frames.append(path)
                    if i < n:
                        await asyncio.sleep(1)
                self._evidence(frames)  # off-site copy first, before any analysis (during an incident)
                if cam.hd:  # then an HD frame of the same scene (~2.5 s)
                    hd_ok = await self._snap(room, "hd", hd_path)
                    if hd_ok:
                        entry["hd"] = hd_path
                        self._evidence([hd_path], quiet=bool(frames))
            self._person_busy.discard(room)  # pictures taken: the camera is free for a door burst
            if mode == "evidence":
                self._history_finish(entry)
                await self._log(f"📷 {room}: evidence only ({len(frames)} images" + (" + HD" if hd_ok else "") + ")")
                return
            if mode in ("visit", "detect", "record"):  # trusted (visitor mode, check: trust / record): no LLM
                if mode != "visit":
                    entry["status"] = STATUS_LIKELY_HUMAN if mode == "detect" else STATUS_POSSIBLE_HUMAN
                self._history_finish(entry)
                what = {"visit": "👋 {room}: visitor mode, recorded", "detect": "🚶 {room}: camera detection, trusted",
                        "record": "📷 {room}: camera detection, recorded"}[mode].format(room=room)
                await self._log(f"{what} ({len(frames)} images" + (" + HD" if hd_ok else "") + ")")
                main = main_hd or (frames[0] if frames else (hd_path if hd_ok else ""))
                await self.handle(self.engine.person_result(room, mode, None, len(frames) + hd_ok,
                                                            media_url(main)))
                return
            images = frames + ([hd_path] if hd_ok else [])
            first = verdict = None
            ctx: dict[str, Any] = {"kind": "person", "room": room}
            if images:
                first = verdict = await self._llm_verdict(cfg.vision.fast, images, len(frames), hd_ok, ctx, phrase)
                if first is not None and self.engine.should_escalate(first):
                    second = await self._llm_verdict(self.strong_models(), images, len(frames), hd_ok, ctx, phrase)
                    if second is not None:
                        verdict = second
            main = hd_path if hd_ok else main_hd or (frames[0] if frames else "")
            escalated = verdict is not None and first is not None and verdict is not first
            entry.update({
                "verdict": None if verdict is None else dataclasses.asdict(verdict),
                "first": dataclasses.asdict(first) if escalated and first is not None else None,
                "calls": ctx.get("calls", []),
            })
            self._history_finish(entry)
            await self._log(f"🔎 {room}: {len(frames)} images" + (" of the capture" if borrowed else
                                                                 f" + HD {'yes' if hd_ok else 'no'}") + " → "
                            + ("LLM unavailable" if verdict is None else
                               f"{'human' if verdict.human else 'nobody'} ({verdict.confidence:.2f}, "
                               f"{(first.model + ' → ') if escalated and first is not None else ''}{verdict.model})"))
            await self.handle(self.engine.person_result(room, "llm", verdict, len(images), media_url(main),
                                                        first if escalated else None))
        except Exception as err:
            entry["error"] = f"{type(err).__name__}: {err}"
            self._history_finish(entry)
            raise
        finally:
            self._person_busy.discard(room)

    async def _check_garden(self, why: str = "garden_watch") -> None:
        if self._checking_garden:
            return
        self._checking_garden = True
        try:
            room = self.cfg.garden.zone
            _, res, entry = await self._check_room(room, "garden_" + dt_util.now().strftime("%Y%m%d"),
                                                   GARDEN_WATCH, mode="garden", why=why)
            if res is None:
                # No image or Gemini down: say nothing, the watch goes on (an error is not "nobody").
                await self._log("🌳 garden check failed (" + ("Gemini" if entry["frames"] else "no image") + ")")
                return
            seen = self._seen(res)
            await self._log(f"🌳 garden check ({res.model}): " + (
                f"someone there ({res.confidence:.0%})" if seen else "nobody"))
            await self.handle(self.engine.garden_result(seen))
        finally:
            self._checking_garden = False
