"""Vigie runtime: the hourly purge of camera pictures and of the journal, and the daily Drive cleanup.

The rules are core/retention.py's (vigie.yaml `retention:`). Every PURGE_EVERY s:
1. the journal drops what is older than retention.keep (the cameras' own recordings: retention.recordings);
2. the pictures it still points to are protected, as is everything of an incident (from drive.backfill
   before its countdown to its end: what went to its Drive folder);
3. the capture's day folders older than retention.full are thinned (one HD frame per camera per
   thin_every), then emptied after retention.keep; the other files under /media/cameras (person checks,
   door pictures, the cameras' own recordings) go by their age. Empty folders go too.
The deleted capture images leave the index (the panel's bands). `vigie.purge` without `apply` is a dry run:
it journals what would go.

Drive (drive.cleanup: true, daily at drive.cleanup_at): Vigie's dated sub-folders past their time go to
Drive's bin (core.retention.drive_folder_expired). `vigie.drive_cleanup` lists them, or bins them with
`apply: true`.

`vigie.delete_session` removes one finished session from the journal (a test alarm, say); with `pictures`,
also the capture images of its alarms (countdown to end) and its incidents' Drive folders (to Drive's bin)."""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import re
import time
from datetime import timedelta
from typing import Any

from homeassistant.core import callback
from homeassistant.helpers.event import async_call_later, async_track_time_change, async_track_time_interval
from homeassistant.util import dt as dt_util

from .base import VigieBase
from .const import PURGE_EVERY, STORAGE_KEY
from .core.capstore import image_path
from .core.retention import drive_folder_expired, media_paths, purge_files, storage_usage
from .core.sessions import incident_spans

_LOGGER = logging.getLogger(__package__)


class PurgeMixin(VigieBase):
    """Pictures and journal by age; Drive's old folders. Mixed into Vigie (vigie.py)."""

    def _start_purge(self) -> None:
        @callback
        def _tick(_now: Any = None) -> None:
            self._spawn(self.purge(), "purge")

        self._unsubs.append(async_track_time_interval(self.hass, _tick, timedelta(seconds=PURGE_EVERY)))
        self._unsubs.append(async_call_later(self.hass, 300, _tick))  # once the capture is indexed

        @callback
        def _measure(_now: Any = None) -> None:  # the panel shows what is stored
            self._spawn(self.measure_storage(), "storage usage")

        self._unsubs.append(async_track_time_interval(self.hass, _measure, timedelta(seconds=PURGE_EVERY)))
        self._unsubs.append(async_call_later(self.hass, 90, _measure))  # once the capture has started

        if not (self.cfg.drive.folder and self.cfg.drive.cleanup):
            return

        @callback
        def _drive(_now: Any = None) -> None:
            if self.cfg.drive.cleanup:
                self._spawn(self.drive_cleanup(apply=True), "Drive cleanup")

        h, m = (int(x) for x in self.cfg.drive.cleanup_at.split(":"))
        self._unsubs.append(async_track_time_change(self.hass, _drive, hour=h, minute=m, second=0))

    def _incident_spans(self, now: float) -> list[tuple]:
        """When incidents ran, with the backfill before each (what went to their Drive folders), kept to
        retention.keep; and visits, the same way, kept to retention.visit (core.retention.in_spans)."""
        b = self.cfg.drive.backfill
        out: list[tuple] = [(float(v["t0"]) - b, (float(v["t1"]) if v.get("t1") is not None else now) + 60,
                             self.cfg.retention.visit) for v in self.sessions.visits]
        for s in self.sessions.sessions:
            for sp in incident_spans(s, self.sessions.visits):
                if sp["kind"] == "alarm":
                    out.append((sp["t0"] - b, (sp["t1"] if sp["t1"] is not None else now) + 60))
        inc = self.incident_capture()
        if inc is not None:
            out.append((inc["started"] - b, now + 3600))
        return out

    async def measure_storage(self) -> None:
        """What each retention category takes on disk (core.retention.storage_usage) plus the journal's file:
        hourly, and after each purge that deleted something (a walk of the whole tree: a few seconds on the
        executor, so not at every panel refresh). The result is `storage_stats`, sent with vigie/state."""
        if self._measuring:
            return
        self._measuring = True
        try:
            recs = [c.recordings for c in self.cfg.cameras.values() if c.recordings]
            journal = self.hass.config.path(".storage", STORAGE_KEY)
            now = time.time()
            res = await self.hass.async_add_executor_job(
                storage_usage, self.cfg.storage.root, self.cfg.storage.capture, recs, self.cfg.storage.tmp, now, self.cfg.retention)
            try:
                res["journal"] = (await self.hass.async_add_executor_job(os.stat, journal)).st_size
            except OSError:
                res["journal"] = None
            r = self.cfg.retention
            res["at"] = now
            res["rules"] = dataclasses.asdict(r)  # the labels' durations
            self.storage_stats = res
            self.refresh()
        except Exception:  # noqa: BLE001 - tried again at the next round
            _LOGGER.exception("vigie: storage measurement failed")
        finally:
            self._measuring = False

    async def purge(self, apply: bool = True) -> None:
        """One purge. Not applied (a dry run): what would go is counted and journalled, nothing is deleted
        (the journal isn't pruned either)."""
        if self._purging:
            return
        self._purging = True
        try:
            now = time.time()
            dropped = self.prune_journal(now) if apply else 0
            protected = media_paths([self.history, self.door_events, list(self.sessions.sessions),
                                     list(self.sessions.system_events), list(self.llm_calls), self.last_summary])
            recs = [c.recordings for c in self.cfg.cameras.values() if c.recordings]
            res = await self.hass.async_add_executor_job(
                purge_files, self.cfg.storage.root, self.cfg.storage.capture, recs, dt_util.get_default_time_zone(), now,
                self.cfg.retention, protected, self._incident_spans(now), not apply)
            if apply:
                for room, gone in res["capture"].items():
                    self.capture_index.remove(room, gone)
            by = ", ".join(f"{k} {n} ({b / 1e6:.0f} MB)" for k, (n, b) in sorted(res["by"].items()))
            if not apply:
                await self._log(f"🧹 purge (dry run): {res['files']} files "
                                f"({res['bytes'] / 1e6:.0f} MB) would be deleted" + (f": {by}" if by else ""))  # routine: low level
            elif res["files"] or dropped or res["errors"]:
                await self._log(f"🧹 purge: {res['files']} files ({res['bytes'] / 1e6:.0f} MB) deleted"
                                + (f": {by}" if by else "")
                                + (f"; {dropped} journal entries dropped" if dropped else "")
                                + (f"; {res['errors']} not deleted (see the log)" if res["errors"] else ""),
                                detail=not res["errors"])  # routine: low level, unless some failed
            self.refresh()
            if apply and res["files"]:
                self._spawn(self.measure_storage(), "storage usage")
        except Exception as err:  # noqa: BLE001 - tried again at the next round
            _LOGGER.exception("vigie: purge failed")
            await self._log(f"⚠️ purge failed: {err}", detail=False)
        finally:
            self._purging = False

    async def delete_session(self, session_id: str, pictures: bool = False) -> None:
        """One finished session out of the journal (and its events). `pictures`: also the capture images of
        its alarms (from the countdown to the end; the 30 min before were only protected by it: they now go
        by the usual retention) and its incidents' Drive folders, to Drive's bin (30 days to restore)."""
        s = self.sessions.get_session(session_id)
        if s is None or s.get("ended") is None:
            why = "no such session" if s is None else "it is still running"
            await self._log(f"🗑️ session {session_id} not deleted: {why}", detail=False)
            return
        incidents = sorted(set(re.findall(r"\b(?:incident|drill|visit)_\d{8}_\d{6}\b",
                                          json.dumps(s.get("events") or []))))
        spans = [(sp["t0"], sp["t1"] or s["ended"]) for sp in incident_spans(s, self.sessions.visits)
                 if sp["kind"] == "alarm"]
        if s.get("kind") == "visit":  # its record: the whole session
            spans.append((s["started"], s["ended"]))
        n_events = len(s.get("events") or ())
        self.sessions.sessions.remove(s)
        self._save(1)
        what = [f"{n_events} events"]
        if pictures:
            tz = dt_util.get_default_time_zone()
            paths: list[str] = []
            for room in self.capture_index.rooms():
                gone: set[int] = set()
                for t0, t1 in spans:
                    for ms, hd in self.capture_index.window(room, int(t0 * 1000), int(t1 * 1000)):
                        gone.add(ms)
                        paths.append(image_path(self.cfg.storage.capture, room, ms, hd, tz))
                if gone:
                    self.capture_index.remove(room, gone)
            deleted = await self.hass.async_add_executor_job(_remove_files, paths)
            what.append(f"{deleted} capture images")
            if self.drive and incidents:
                try:
                    folders = {f["name"]: f["id"] for f in await self.drive.list_folders(self.drive.folder)}
                    binned = []
                    for name in incidents:
                        if name in folders:
                            await self.drive.trash(folders[name])
                            self.drive.forget(name)
                            binned.append(name)
                    what.append(f"Drive folders to the bin: {', '.join(binned) or 'none found'}")
                except Exception as err:  # noqa: BLE001 - the journal part is done
                    what.append(f"Drive folders not binned ({err})")
        await self._log(f"🗑️ session {session_id} deleted: " + "; ".join(what), detail=False)
        self.refresh()

    async def drive_cleanup(self, apply: bool) -> list[str]:
        """Vigie's Drive sub-folders past their time (core.retention.drive_folder_expired): listed in the
        journal, or moved to Drive's bin with `apply`. Their names."""
        if not self.drive:
            await self._log("☁️ Drive cleanup: Drive is not configured")
            return []
        try:
            folders = await self.drive.list_folders(self.drive.folder)
        except Exception as err:  # noqa: BLE001
            await self._log(f"⚠️ Drive cleanup: listing failed: {err}", detail=False)
            return []
        now, tz = time.time(), dt_util.get_default_time_zone()
        inc = self.incident_capture()
        running = inc["folder"] if inc else None
        old = sorted((f for f in folders if f["name"] != running
                      and drive_folder_expired(f["name"], now, self.cfg.retention, tz)), key=lambda f: f["name"])
        names = [f["name"] for f in old]
        if not apply:
            await self._log(f"☁️ Drive cleanup (dry run): {len(old)} of {len(folders)} folders would go to the bin"
                            + (f": {', '.join(names)}" if names else ""))  # routine: low level
            return names
        done, failed = [], []
        for f in old:
            try:
                await self.drive.trash(f["id"])
                self.drive.forget(f["name"])
                done.append(f["name"])
            except Exception as err:  # noqa: BLE001 - the others go on
                failed.append(f"{f['name']} ({err})")
        if done or failed:
            await self._log(f"☁️ Drive cleanup: {len(done)} folders to the bin" + (f": {', '.join(done)}" if done else "")
                            + (f"; failed: {', '.join(failed[:5])}" if failed else ""), detail=not failed)
        return done


def _remove_files(paths: list[str]) -> int:
    n = 0
    for path in paths:
        try:
            os.remove(path)
            n += 1
        except FileNotFoundError:
            pass
        except OSError as err:
            _LOGGER.warning("vigie: %s not deleted: %s", path, err)
    return n
