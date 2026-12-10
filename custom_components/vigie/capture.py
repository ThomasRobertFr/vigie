"""Vigie runtime: every image request to the cameras, and the capture, all the time.

Two kinds of image: direct, the camera's own snapshot (on a Tapo: over HTTPS, ~0.2 s, 640x352); HD, a
new RTSP session for one frame (~2.5 s, 1080p or 2304x1296). Several cameras can each be asked for HD
frames at once; what a camera can't take is several requests to itself at once.

Every image Vigie asks for goes through `_get` (`_fetch`, `_snap`), the camera's queue
(core/camqueue.py). Nobody is turned away because the camera is busy:
- an image recent enough in memory is served as is (each caller says how old it accepts: the panel's
  cards 3 s; the alarm's requests always want a new one);
- a request of an accepted kind already running or waiting is joined: one camera request, the same
  image to every caller;
- otherwise a new request waits its turn: one at a time per camera, SD or HD (no limit across
  cameras). The alarm's requests (capture, checks, person check, doors) go before the background ones
  waiting (the panel: `low`); a background request waits QUEUE_WAIT s at most
  and gets nothing then. One already running still delays an alarm request (~0.5 s SD, ~2.5 s HD);
- a background request isn't made during a backoff, an urgent action or an HD frame still running
  (below): it gets nothing (the panel then shows its newest image);
- fail fast: one try per request, no fallback chain. A direct image is given up after
  `timeouts.direct` s (zones.<key>.camera, default 3), before tapo_control's own fallback (at 4 s) opens a whole stream. An HD frame
  is given up after `timeouts.hd` s, but tapo_control doesn't close its RTSP session: that camera gets
  no other HD request until it ends;
- after BACKOFF_AFTER failures in a row the capture asks that camera less often (and says so in
  the journal), until it answers again;
- privacy, presets, LEDs and the garden's spoken warning mark their camera `urgent`: the capture skips it
  meanwhile (the alarm sound on a speaker doesn't: measured harmless, sirens.py);
- every request is timed and kept (`CamState.log`): the panel shows success rates and durations;
- the latest image of each kind is kept in memory (`CamState.mem`): shared images and the panel's
  live images (`panel_image`) come from there.

The capture (`_capture`): every camera with `capture` (default) whose privacy switch is off, an image every
`capture.every` s and every k-th of them an HD frame (k = hd_every / every), day and night, each written
to disk as it comes (core/capstore.py's layout). From a countdown on (StartCapture: the incident's folder;
also a rehearsal, a test capture) each one is also uploaded to the incident's Drive folder, until StopCapture. The images on disk
are indexed in memory (`capture_index`, core.CaptureIndex): the panel's bands, the incident's upload and
report. Old ones are thinned and deleted by retention.py.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import deque
from typing import Any, AsyncIterator, Iterable, Optional

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState
from homeassistant.util import dt as dt_util

from .base import VigieBase
from .const import (
    BACKOFF_AFTER,
    BACKOFF_BASE,
    BACKOFF_MAX,
    CAMERA_LOG_SIZE,
    CAPTURE_GAP,
    CAPTURE_WINDOW,
    HD_LEAD,
    HD_STAGGER,
    LIVE_FRESH,
    LIVE_MAX_AGE,
    QUEUE_WAIT,
)
from .core.capstore import image_path, scan_tree
from .core.capture_plan import hd_slot_every, retime
from .core.camqueue import CamQueue, QueueTimeout, Req, pick_image
from .util import _write_file

_LOGGER = logging.getLogger(__package__)

KINDS = ("direct", "hd")
CAPTURE_LOOP_RESET = 300  # s: a camera capture that failed after running this long counts as a new problem
FIRST_MAX_AGE = 900  # s: an incident's "before" picture of a camera is its newest capture image of the last 15 min


def _new_stats(rooms: Iterable[str]) -> dict:
    """The capture's counts per camera: images [ok, failed] of each kind, slots skipped, slots private."""
    return {r: {"direct": [0, 0], "hd": [0, 0], "skipped": 0, "private": 0} for r in rooms}


class CamState:
    """What Vigie knows about one camera's image requests."""

    def __init__(self) -> None:
        self.queue = CamQueue()  # one request at a time, SD or HD; the alarm's first
        self.urgent = 0  # sirens / privacy / presets in progress: the capture leaves it alone
        self.fails = {k: 0 for k in KINDS}  # failures in a row
        self.backoff_until = {k: 0.0 for k in KINDS}  # epoch: the capture skips it until then
        self.log: deque = deque(maxlen=CAMERA_LOG_SIZE)  # {"t", "kind", "s", "bytes", "error"}
        self.latest: dict[str, tuple[str, float]] = {}  # kind -> (path, epoch) of the last good image on disk
        self.mem: dict[str, tuple[bytes, float]] = {}  # kind -> (jpeg, epoch) of the last good image (panel)
        self.inflight: dict[str, Req] = {}  # kind -> the request running or waiting (others join it)
        self.hd_task: Optional[asyncio.Task] = None  # an HD frame given up on, still running


class CaptureMixin(VigieBase):
    """Camera image requests and the capture. Mixed into Vigie (vigie.py)."""

    def _cam(self, room: str) -> CamState:
        st = self._cams.get(room)
        if st is None:
            st = self._cams[room] = CamState()
        return st

    @contextlib.asynccontextmanager
    async def _urgent(self, rooms: Iterable[Optional[str]]) -> AsyncIterator[None]:
        """Privacy, presets, LEDs, the garden warning: the capture skips these cameras meanwhile (not waited for)."""
        states = [self._cam(r) for r in rooms if r]
        for st in states:
            st.urgent += 1
        try:
            yield
        finally:
            for st in states:
                st.urgent -= 1

    # ------------------------------------------------------------------ one image
    def _camera_entity(self, entity: str) -> Any:
        from homeassistant.components.camera import get_camera_from_entity_id

        return get_camera_from_entity_id(self.hass, entity)

    def _hd_busy(self, st: CamState) -> bool:
        """An HD frame given up on is still running: its RTSP session is still open."""
        return st.hd_task is not None and not st.hd_task.done()

    def _leave_alone(self, st: CamState, kind: str) -> bool:
        """A background request (the capture, the panel) isn't made now: an urgent action, an HD frame given
        up on still running (its RTSP session is open: direct images too), or a backoff (an HD frame: the
        direct images' too)."""
        now = time.time()
        return bool(st.urgent or self._hd_busy(st) or now < st.backoff_until[kind]
                    or (kind == "hd" and now < st.backoff_until["direct"]))

    async def _get(self, room: str, kinds: Iterable[str], low: bool = False,
                   max_age: Optional[float] = None) -> Optional[tuple[bytes, str]]:
        """An image of this camera of one of `kinds` (the first preferred), through its queue:
        (jpeg, kind), None on failure. `max_age`: an image this recent in memory will do (None: a new
        one, or one being taken). `low` (the panel, the periodic snapshots): a background request.
        An alarm request (not `low`) only joins a request whose camera was asked after it was made:
        its image is taken after the event."""
        cam, st = self.cfg.cameras[room], self._cam(room)
        kinds = tuple(k for k in kinds if (cam.hd if k == "hd" else cam.image))
        if not kinds:
            return None
        inflight = {k: r for k, r in st.inflight.items() if not r.task.done()}
        now = time.time()
        choice = pick_image(st.mem, inflight, kinds, max_age, now, since=None if low else now)
        if choice is not None and choice[0] == "mem":
            return st.mem[choice[1]][0], choice[1]
        if choice is not None:
            req = inflight[choice[1]]
            if not low:
                req.high = True  # an alarm request joined it: no longer a background one
        else:
            kind = kinds[0]
            if kind == "hd" and self._hd_busy(st):
                if len(kinds) == 1:
                    return None  # HD can't be asked now (not a camera failure: no backoff)
                kind = kinds[1]  # the other kind
            if low and self._leave_alone(st, kind):
                return None
            entity = (cam.hd if kind == "hd" else cam.image) or ""  # kinds kept above have one
            req = Req(kind, high=not low)
            req.task = self.hass.async_create_task(self._fetch_now(room, req, entity, st), eager_start=False)
            st.inflight[kind] = req
        img = await asyncio.shield(req.task)  # a caller giving up doesn't cancel the others' request
        return (img, req.kind) if img else None

    async def _fetch(self, room: str, kind: str, low: bool = False,
                     max_age: Optional[float] = None) -> Optional[bytes]:
        """An image of this kind (`_get`): the jpeg, None on failure."""
        got = await self._get(room, (kind,), low, max_age)
        return got[0] if got else None

    async def _fetch_now(self, room: str, req: Req, entity: str, st: CamState) -> Optional[bytes]:
        kind = req.kind
        img: Optional[bytes] = None
        err: Optional[str] = None
        sent = time.monotonic()
        try:
            try:
                async with st.queue.turn(req, QUEUE_WAIT):
                    sent = time.monotonic()  # the stats time the camera, not the wait
                    if kind == "hd":
                        img = await self._hd_image(st, entity, room)
                    else:
                        async with asyncio.timeout(self.cfg.cameras[room].direct_timeout):
                            img = await self._camera_entity(entity).async_camera_image()
            except QueueTimeout:  # not the camera's fault: not counted
                _LOGGER.debug("vigie: %s %s image: no turn within %d s", room, kind, QUEUE_WAIT)
                return None
            if not img:
                raise ValueError("empty image")
        except Exception as e:  # noqa: BLE001 - every failure is counted, never raised
            err = "timeout" if isinstance(e, TimeoutError) else f"{type(e).__name__}: {e}"[:160]
        finally:
            if st.inflight.get(kind) is req:
                del st.inflight[kind]
        if err is None and img:
            st.mem[kind] = (img, time.time())
            self.live.notify(room, kind, st.mem[kind][1])  # the panels show it at once
        await self._fetch_done(room, kind, time.monotonic() - sent, len(img or b"") if err is None else 0, err)
        return img if err is None else None

    async def _snap(self, room: str, kind: str, path: str, low: bool = False,
                    max_age: Optional[float] = None) -> bool:
        """One image of this camera -> path (through `_fetch`). False on failure."""
        img = await self._fetch(room, kind, low, max_age)
        if not img:
            return False
        try:
            await self.hass.async_add_executor_job(_write_file, path, img)
        except OSError as e:
            _LOGGER.warning("vigie: %s image of %s not saved to %s: %s", kind, room, path, e)
            return False
        self._cam(room).latest[kind] = (path, time.time())
        return True

    async def _hd_image(self, st: CamState, entity: str, room: str) -> Optional[bytes]:
        """An HD frame (a new RTSP session).

        tapo_control shields its ffmpeg grab: giving up doesn't close the RTSP session. So a grab
        given up on blocks this camera's next HD frames until it ends (`hd_task`)."""
        if self._hd_busy(st):
            raise RuntimeError("previous HD frame still running")
        cam = self.cfg.cameras[room]
        task = self.hass.async_create_task(self._camera_entity(entity).async_camera_image())
        try:
            done, _ = await asyncio.wait({task}, timeout=cam.hd_timeout)
        finally:
            if not task.done():  # timed out, or the capture stopped meanwhile
                st.hd_task = task
                self._spawn(self._hd_watch(task, entity, cam.hd_timeout, cam.hd_hold), "HD frame")
        if task in done:
            return task.result()
        raise TimeoutError

    async def _hd_watch(self, task: asyncio.Task, entity: str, hd_timeout: float, hold: float) -> None:
        await asyncio.wait({task}, timeout=hold)
        if not task.done():
            _LOGGER.warning("vigie: HD frame of %s still running after %d s", entity, hd_timeout + hold)
        elif not task.cancelled():
            task.exception()  # retrieved: no "exception never retrieved"

    async def _fetch_done(self, room: str, kind: str, secs: float, size: int, err: Optional[str]) -> None:
        st, now = self._cam(room), time.time()
        st.log.append({"t": now, "kind": kind, "s": round(secs, 2), "bytes": size, "error": err})
        self._count(room, kind, 0 if err is None else 1)
        fails = st.fails[kind]
        if err is None:
            if fails >= BACKOFF_AFTER:
                await self._log(f"📷 {room}: {kind} images again (after {fails} failures)")
            st.fails[kind] = 0
            st.backoff_until[kind] = 0.0
            _LOGGER.debug("vigie: %s %s image %.2f s, %d bytes", room, kind, secs, size)
            return
        st.fails[kind] = fails = fails + 1
        _LOGGER.info("vigie: %s %s image failed after %.1f s (%d in a row): %s", room, kind, secs, fails, err)
        if fails >= BACKOFF_AFTER:
            st.backoff_until[kind] = now + min(BACKOFF_MAX, BACKOFF_BASE * 2 ** (fails - BACKOFF_AFTER))
            if fails == BACKOFF_AFTER:
                await self._log(f"📷 {room}: {fails} {kind} images failed in a row ({err}): "
                                "fewer requests until it answers")

    def _latest(self, room: str, max_age: float = LIVE_MAX_AGE) -> Optional[tuple[str, float, str]]:
        """The newest good image of this camera on disk (path, epoch, kind), if recent enough."""
        st = self._cam(room)
        best = max(((p, t, k) for k, (p, t) in st.latest.items()), key=lambda x: x[1], default=None)
        if best is None or time.time() - best[1] > max_age:
            return None
        return best

    # ------------------------------------------------------------------ the panel's live images
    def _mem_newest(self, room: str, kinds: Iterable[str], max_age: float) -> Optional[tuple[str, float]]:
        """(kind, epoch) of the newest image in memory of these kinds, if at most `max_age` s old."""
        st, now = self._cam(room), time.time()
        best = max(((k, st.mem[k][1]) for k in kinds if k in st.mem), key=lambda x: x[1], default=None)
        return best if best is not None and now - best[1] <= max_age else None

    async def panel_image(self, room: str, want: str) -> Optional[tuple[str, float]]:
        """The panel's live image of a camera the capture doesn't take: (kind, epoch) of an image in
        `CamState.mem`.

        want "sd" (a card): any image under LIVE_FRESH s (a request of either kind being taken is
        joined), else a new direct image. want "hd" (the camera opened in the viewer): a new HD frame
        (joining one already being taken), so they follow each other. A background request (`_get`): none
        while Vigie leaves the camera alone, nor for a camera the capture takes (the panel doesn't ask
        for those, their images are pushed; a panel a poll behind gets the newest one)."""
        cam = self.cfg.cameras[room]
        kinds = ("hd",) if want == "hd" and cam.hd else KINDS
        if self.is_capturing(room):
            return self._mem_newest(room, KINDS, LIVE_MAX_AGE)
        await self._get(room, kinds, low=True, max_age=None if kinds == ("hd",) else LIVE_FRESH)
        return self._mem_newest(room, kinds, LIVE_FRESH) or self._mem_newest(room, KINDS, LIVE_MAX_AGE)

    def live_newest(self, room: str) -> list[tuple[str, float]]:
        """(kind, epoch) of each kind's image in memory up to LIVE_MAX_AGE s old, oldest first: what a
        panel subscribing to the live images gets first (`vigie/live/subscribe`)."""
        st, now = self._cam(room), time.time()
        return sorted(((k, st.mem[k][1]) for k in KINDS if k in st.mem and now - st.mem[k][1] <= LIVE_MAX_AGE),
                      key=lambda x: x[1])

    def panel_image_bytes(self, room: str, kind: str) -> Optional[bytes]:
        got = self._cam(room).mem.get(kind) if room in self.cfg.cameras else None
        return got[0] if got else None

    # ------------------------------------------------------------------ the capture
    def is_capturing(self, room: str) -> bool:
        """The running capture takes this camera (its images keep coming, every `capture.every` s)."""
        cap = self._capture
        return cap is not None and room in cap["rooms"] and not self._private(room)

    def _private(self, room: str) -> bool:
        """The camera's privacy switch is on (or doesn't answer): nothing to see, nothing asked."""
        sw = self.cfg.cameras[room].privacy_switch
        if not sw:
            return False
        st = self.hass.states.get(sw)
        return st is None or st.state != "off"

    async def capture_sync(self) -> None:
        """Start the capture once HA runs (the camera entities exist then), with an incident that was
        asked for before (a countdown found at start-up)."""
        if self.hass.state is not CoreState.running:
            if not self._capture_wait:
                self._capture_wait = True

                async def _started(_event: Any) -> None:
                    self._capture_wait = False
                    await self.capture_sync()

                self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _started)
            return
        if self._capture is None and self.cfg.capture.rooms:
            self._start_continuous()
        pending, self._capture_pending = self._capture_pending, None
        if pending is not None:
            await self.start_capture(*pending)

    def _count(self, room: str, key: str, i: Optional[int] = None) -> None:
        """One more `key` for this camera in the capture's counts, and in its incident's: an image (`i`: 0 ok,
        1 failed) or a skipped slot ("skipped", "private")."""
        cap = self._capture
        inc = cap["incident"] if cap is not None else None
        for stats in (cap["stats"] if cap is not None else {}, inc["stats"] if inc is not None else {}):
            if room in stats:
                if i is None:
                    stats[room][key] += 1
                else:
                    stats[room][key][i] += 1

    def _start_continuous(self) -> None:
        rooms, c = list(self.cfg.capture.rooms), self.cfg.capture
        cap: dict[str, Any] = {
            "rooms": rooms, "started": time.time(), "anchor": (0, 0.0), "tasks": {}, "incident": None,
            "stats": _new_stats(rooms)}
        self._capture = cap
        hd_rooms = [r for r in rooms if self.cfg.cameras[r].hd]
        for i, room in enumerate(rooms):
            cap["tasks"][room] = self._spawn(self._capture_loop(cap, room, i, hd_rooms), f"capture {room}")
        cap["tasks"]["_watch"] = self._spawn(self._watch_loop(cap), "capture watch")
        self._spawn(self._log(f"🎞️ capture of {len(rooms)} cameras: an image every {c.every:g} s, HD every "
                              f"{c.hd_every:g} s, kept locally"), "capture log")
        self.refresh()

    def incident_capture(self) -> Optional[dict]:
        """The incident (or rehearsal, or test) whose images are uploaded now, or None."""
        cap = self._capture
        return cap["incident"] if cap is not None else None

    async def start_capture(self, folder: str, rooms: Optional[list] = None, seconds: Optional[float] = None) -> None:
        """From now on, the capture's images of these cameras (default: all) are written at once and
        uploaded to Drive folder `folder`: an incident from its countdown (StartCapture), a rehearsal, or
        a test for `seconds`. Its latest image of each camera before now is the checks' "before" picture."""
        cap = self._capture
        if cap is None:
            if self.hass.state is not CoreState.running:
                self._capture_pending = (folder, rooms, seconds)  # started with the capture (capture_sync)
                return
            if not self.cfg.capture.rooms:
                return
            self._start_continuous()
            cap = self._capture
            assert cap is not None
        old = cap["incident"]
        if old is not None:
            if old["folder"] == folder:
                return
            await self.stop_capture()
        rooms = [r for r in (rooms or cap["rooms"]) if r in cap["rooms"]]
        now = time.time()
        first: dict[str, tuple[str, float]] = {}
        for t, path, room, _hd in self.capture_paths(now - FIRST_MAX_AGE, now, rooms):
            first[room] = (path, t)  # the newest of each camera
        inc = {"folder": folder, "started": time.time(), "test": seconds is not None, "rooms": set(rooms),
               "first": {r: first[r] for r in rooms if r in first},
               "stats": _new_stats(rooms)}
        cap["incident"] = inc
        await self._log(f"🎞️ capture → {folder}: {len(rooms)} cameras, every image to Drive"
                        + (f", test for {int(seconds)} s" if seconds else ""))
        if seconds:
            self._spawn(self._capture_end(inc, seconds), "test capture")
        if self.drive:  # the incident report in its Drive folder, rebuilt while it runs
            self._spawn(self._report_loop(inc), "incident report")
        self.refresh()

    async def _capture_end(self, inc: dict, seconds: float) -> None:
        await asyncio.sleep(seconds + 1)
        if self.incident_capture() is inc:
            await self.stop_capture()

    async def stop_capture(self) -> None:
        """The incident is over (StopCapture, the end of a test): the capture goes on, kept locally."""
        cap = self._capture
        inc = cap["incident"] if cap is not None else None
        if cap is None or inc is None:
            return
        cap["incident"] = None
        parts = []
        for room, s in inc["stats"].items():
            (d_ok, d_ko), (h_ok, h_ko) = s["direct"], s["hd"]
            txt = f"{room} {d_ok}" + (f"+{h_ok} HD" if h_ok or h_ko else "")
            extra = ([f"{d_ko + h_ko} failed"] if d_ko + h_ko else []) + ([f"{s['skipped']} skipped"] if s["skipped"] else [])
            parts.append(txt + (f" ({', '.join(extra)})" if extra else ""))
        mins = (time.time() - inc["started"]) / 60
        await self._log(f"🎞️ capture → {inc['folder']} ended after {mins:.1f} min: " + " · ".join(parts))
        self.refresh()

    # ------------------------------------------------------------------ writes
    async def _watch_loop(self, cap: dict) -> None:
        """Every minute: an incident the engine no longer has (a missed StopCapture) ends."""
        while self._capture is cap:
            await asyncio.sleep(60)
            inc = cap["incident"]
            if inc is not None and not inc["test"] and self.engine.capture != inc["folder"]:
                await self.stop_capture()

    def capture_anchor(self, next_in: float = 0) -> None:
        """A camera check round starts, the next one in `next_in` s (triggered.check_backoff; 0: unknown, a
        manual check): the HD frames are scheduled to be fresh for it."""
        cap = self._capture
        if cap is not None and next_in > 0:
            cap["anchor"] = (cap["anchor"][0] + 1, time.monotonic() + next_in)

    async def _capture_loop(self, cap: dict, room: str, i: int, hd_rooms: list) -> None:
        """One camera's capture (`_capture_run`), started again after an error (it runs for weeks)."""
        fails = 0
        while self._capture is cap:
            started = time.monotonic()
            try:
                await self._capture_run(cap, room, i, hd_rooms)
                return
            except Exception:  # noqa: BLE001 - the camera's capture goes on
                if time.monotonic() - started > CAPTURE_LOOP_RESET:  # it ran a while: a new problem
                    fails = 0
                fails += 1
                if fails <= 3:
                    _LOGGER.exception("vigie: capture of %s failed (%d), started again", room, fails)
                await asyncio.sleep(5)

    async def _capture_run(self, cap: dict, room: str, i: int, hd_rooms: list) -> None:
        """One camera: an image every `every` s, every k-th of them an HD frame (k = hd_every / every).

        Cameras are staggered over `every`. Once the camera checks run, each camera's slots are
        re-timed so that an HD frame starts HD_LEAD s (plus HD_STAGGER s per camera before it) before
        the next check: it is done by then. The first slot is always a direct image (at once). A
        change of the intervals (Vigie tools) applies at the next slot."""
        cam, st = self.cfg.cameras[room], self._cam(room)
        n = len(cap["rooms"])
        j = hd_rooms.index(room) if room in hd_rooms else 0
        c = self.cfg.capture
        k = hd_slot_every(c.every, c.hd_every) if cam.hd else 0
        slot = time.monotonic() + i * c.every / n  # the next slot
        count = 0  # its number: an HD frame when k and count % k == k - 1
        anchor = cap["anchor"][0]
        tz = dt_util.get_default_time_zone()
        write_fails = 0
        while self._capture is cap:
            if self.cfg.capture is not c:  # the Vigie tools panel changed the intervals
                c = self.cfg.capture
                k = hd_slot_every(c.every, c.hd_every) if cam.hd else 0
                count = 0
            now = time.monotonic()
            seq, at = cap["anchor"]
            if seq != anchor:
                anchor = seq
                if k:  # the next check (`at`): an HD frame done by then, on a slot of the re-timed grid
                    slot, count = retime(now, at - HD_LEAD - j * HD_STAGGER, c.every, k)
            if slot > now:
                await asyncio.sleep(min(slot - now, c.every))  # wakes up for a new anchor too
                continue
            kind = "hd" if k and count % k == k - 1 else "direct"
            while slot <= time.monotonic():  # a slow request skips slots, never bursts
                slot += c.every
                count += 1
            if self._private(room):
                self._count(room, "private")
                continue
            if self._leave_alone(st, kind):
                self._count(room, "skipped")
                continue
            img = await self._fetch(room, kind)
            if not img or self._capture is not cap:
                continue
            now_s = time.time()
            ms = int(now_s * 1000)
            hd = kind == "hd"
            path = image_path(self.cfg.storage.capture, room, ms, hd, tz)
            try:  # on disk at once: its path is only shared once it is there
                await self.hass.async_add_executor_job(_write_file, path, img)
            except OSError as err:
                write_fails += 1
                if write_fails <= 3:  # logged once per outage, not every few seconds
                    _LOGGER.warning("vigie: capture image %s not written: %s", path, err)
                continue
            if write_fails:
                _LOGGER.warning("vigie: capture images of %s written again (%d failed)", room, write_fails)
                write_fails = 0
            st.latest[kind] = (path, now_s)
            self.capture_index.add(room, ms, hd, CAPTURE_GAP * 1000)
            inc = cap["incident"]
            if inc is not None and room in inc["rooms"]:
                inc["first"].setdefault(room, (path, now_s))
                # Direct images quietly (a Drive outage would notify every few seconds); HD ones notify.
                self._send_to_incident([path], inc["folder"], quiet=not hd)

    # ------------------------------------------------------------------ the index (the panel's timelines)
    def _start_capture_index(self) -> None:
        """Index the capture's images on disk."""
        async def _go() -> None:
            tz = dt_util.get_default_time_zone()
            found = await self.hass.async_add_executor_job(scan_tree, self.cfg.storage.capture, tz, list(self.cfg.cameras))
            for room, items in found.items():
                self.capture_index.merge(room, items)
            self.refresh()

        self._spawn(_go(), "capture index")

    def captures_of(self, room: str) -> list[dict]:
        """This camera's stretches of capture images on disk (the panel's bands): start, end (None: still
        going on), image counts."""
        r = self.cfg.retention
        now = time.time()
        bands = self.capture_index.bands(room, CAPTURE_GAP * 1000, int((now - r.full) * 1000), 2 * r.thin_every * 1000)
        cap = self._capture
        live = cap is not None and room in cap["rooms"]
        out = []
        for t0, t1, n, hd in bands:
            running = live and now - t1 / 1000 <= CAPTURE_GAP + self.cfg.capture.every + 60  # + the flush
            out.append({"t0": t0 / 1000, "t1": None if running else t1 / 1000, "n": n, "hd": hd})
        return out

    def capture_images(self, room: str, at: float, span: float = CAPTURE_WINDOW) -> dict:
        """One camera's images on disk around `at` (`span` s each side, at most 1000), by time:
        {"images": [{"t", "path", "hd"}], "since", "until"}."""
        tz = dt_util.get_default_time_zone()
        since, until = at - span, at + span
        imgs = self.capture_index.window(room, int(since * 1000), int(until * 1000), limit=1000)
        if imgs:
            since, until = min(since, imgs[0][0] / 1000), max(until, imgs[-1][0] / 1000)
            if len(imgs) == 1000:
                since, until = imgs[0][0] / 1000, imgs[-1][0] / 1000
        return {"images": [{"t": ms / 1000, "path": image_path(self.cfg.storage.capture, room, ms, hd, tz), "hd": hd}
                           for ms, hd in imgs], "since": since, "until": until}

    def capture_paths(self, since: float, until: float, rooms: Optional[Iterable[str]] = None) -> list[tuple[float, str, str, bool]]:
        """Every camera's images on disk from `since` to `until`: [(t, path, room, hd)], by time."""
        tz = dt_util.get_default_time_zone()
        out = []
        for room in (rooms if rooms is not None else self.capture_index.rooms()):
            for ms, hd in self.capture_index.window(room, int(since * 1000), int(until * 1000)):
                out.append((ms / 1000, image_path(self.cfg.storage.capture, room, ms, hd, tz), room, hd))
        return sorted(out)

    # ------------------------------------------------------------------ panel
    def camera_summary(self, room: str) -> dict:
        """Recent requests of this camera: per kind, count, successes, median/p95 duration, last error."""
        st, now = self._cam(room), time.time()
        out: dict[str, Any] = {"fails": dict(st.fails),
                               "backoff_until": {k: t for k, t in st.backoff_until.items() if t > now}}
        for kind in KINDS:
            recs = [r for r in st.log if r["kind"] == kind]
            if not recs:
                continue
            ok = sorted(r["s"] for r in recs if r["error"] is None)
            err = next((r for r in reversed(recs) if r["error"]), None)
            out[kind] = {"n": len(recs), "ok": len(ok),
                         "p50": ok[len(ok) // 2] if ok else None,
                         "p95": ok[min(len(ok) - 1, int(len(ok) * 0.95))] if ok else None,
                         "last_error": None if err is None else {"t": err["t"], "error": err["error"]}}
        latest = self._latest(room)
        out["live"] = None if latest is None else {"path": latest[0], "t": latest[1], "kind": latest[2]}
        cap = self._capture
        out["captured"] = bool(cap and room in cap["rooms"] and not self._private(room))
        return out

    def capture_state(self) -> Optional[dict]:
        """The capture (None before it starts): since when, its incident if any, its counts (the
        incident's while one runs)."""
        cap = self._capture
        if cap is None:
            return None
        inc = cap["incident"]
        return {"folder": inc["folder"] if inc else None, "incident": inc is not None,
                "started": inc["started"] if inc else cap["started"], "test": bool(inc and inc["test"]),
                "rooms": sorted(inc["rooms"]) if inc else cap["rooms"],
                "stats": inc["stats"] if inc else cap["stats"]}
