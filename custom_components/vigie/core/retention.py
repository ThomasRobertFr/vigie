"""How long camera pictures and journal entries are kept (vigie.yaml `retention:`).

Capture images (core/capstore.py), by age:
- up to `full` (1 h): all of them;
- up to `thin_until` (24 h): one per camera per `thin_every` (30 min): the first HD frame of each such
  stretch, else its first image (a camera without HD frames);
- up to `keep` (45 days): only those an event points to (`protected`: the journal's paths) and those of an
  incident (`spans`: from the backfill before it to its end, what went to its Drive folder); those of a visit
  (from the backfill before it to its end) only up to `visit` (15 days);
- after `keep`: none.

Other files under /media/cameras (person checks, checks, door pictures): kept while `protected` or in
a span, else up to `thin_until`; after `keep`, none. A camera's own recordings (`zones.<name>.camera.recordings`:
its FTP pictures and clips, `recording`): up to `recordings` (7 days), longer only in a span.

The journal (sessions, events outside them, camera events, Gemini calls) is kept `keep`; the cameras'
recording events `recordings`.

Drive (drive.cleanup): Vigie's sub-folders, by the date in their name: an incident's or a rehearsal's
(`incident_` / `drill_` + date) after `keep`, a visit's (`visit_`) after `visit`, the others (test captures `test_`, garden checks
`garden_`) after `thin_until`. Others (`tests`) are left alone.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any, Iterable, Optional, Sequence

from .capstore import _DAY_RE, parse_image_name

_LOGGER = logging.getLogger(__package__)

__all__ = ["Retention", "capture_deletions", "file_deletion", "in_spans", "media_paths", "drive_folder_expired",
           "purge_files", "storage_usage", "STORAGE_CATEGORIES"]

DAY = 86400


@dataclass(frozen=True)
class Retention:
    # The capture's defaults are short, for small disks: at the default capture rate a camera writes ~50 MB an
    # hour; these keep ~60 MB per camera. An event's or an incident's pictures are kept to `keep`.
    full: int = 3600
    thin_every: int = 1800
    thin_until: int = DAY
    keep: int = 45 * DAY
    recordings: int = 7 * DAY  # a camera's own recordings (camera.recordings) and their events
    visit: int = 15 * DAY  # a visit's record (its capture, from the backfill before it), and its Drive folder


Span = tuple  # (t0, t1): an incident's, kept to retention.keep; (t0, t1, max_age): a visit's, retention.visit


def in_spans(t: float, spans: Sequence[Span], now: Optional[float] = None) -> bool:
    """Whether `t` is in a span that still protects it: an incident's (t0, t1) until `keep`; a visit's
    (t0, t1, max_age) only while `t` is younger than max_age (`now` given)."""
    for sp in spans:
        if sp[0] <= t <= sp[1] and (len(sp) < 3 or now is None or now - t <= sp[2]):
            return True
    return False


def capture_deletions(images: Iterable[tuple[int, bool]], now: float, rules: Retention,
                      protected: set[int], spans: Sequence[Span]) -> list[int]:
    """One camera's capture images [(ms, hd)] -> the times (ms) of those to delete."""
    imgs = sorted(images)
    kept_in_bucket: dict[int, tuple[int, bool]] = {}  # bucket -> the image kept for it (thinned zone)
    for ms, hd in imgs:
        age = now - ms / 1000
        if not rules.full < age <= rules.thin_until:
            continue
        b = int(ms / 1000 // rules.thin_every)
        cur = kept_in_bucket.get(b)
        if cur is None or (hd and not cur[1]):
            kept_in_bucket[b] = (ms, hd)
    thin_keep = {ms for ms, _ in kept_in_bucket.values()}
    out = []
    for ms, _hd in imgs:
        t = ms / 1000
        age = now - t
        if age > rules.keep:
            out.append(ms)
        elif age <= rules.full or ms in protected or in_spans(t, spans, now):
            continue
        elif age <= rules.thin_until and ms in thin_keep:
            continue
        else:
            out.append(ms)
    return out


def file_deletion(t: float, now: float, rules: Retention, protected: bool, spans: Sequence[Span],
                  recording: bool = False) -> bool:
    """Whether a file other than a capture image goes (`t`: when it was written)."""
    age = now - t
    if age > rules.keep:
        return True
    if in_spans(t, spans, now):
        return False
    if recording:
        return age > rules.recordings
    return not protected and age > rules.thin_until


def media_paths(obj: object, out: set[str] | None = None, prefix: str = "/media/") -> set[str]:
    """Every string under `prefix` in a journal structure (dicts, lists): the pictures it points to."""
    if out is None:
        out = set()
    stack = [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, str):
            if o.startswith(prefix):
                out.add(o)
        elif isinstance(o, dict):
            stack.extend(o.values())
        elif isinstance(o, (list, tuple)):
            stack.extend(o)
        elif hasattr(o, "__iter__") and not isinstance(o, (bytes, bytearray)):
            stack.extend(list(o))  # type: ignore[call-overload]  # deques
    return out


_DRIVE_RE = re.compile(r"^(?P<kind>incident|drill|visit|test|garden)_(?P<day>\d{8})(?:_\d{6})?$")


def drive_folder_expired(name: str, now: float, rules: Retention, tz: tzinfo) -> Optional[bool]:
    """Whether Vigie's Drive sub-folder `name` is past its time (None: not one of its dated folders)."""
    m = _DRIVE_RE.match(name)
    if not m:
        return None
    try:
        day = datetime.strptime(m["day"], "%Y%m%d")
    except ValueError:
        return None
    end_of_day = day.replace(tzinfo=tz).timestamp() + DAY
    keep = (rules.keep if m["kind"] in ("incident", "drill") else rules.visit if m["kind"] == "visit"
            else rules.thin_until)
    return now - end_of_day > keep


def _rmdir_if_empty(path: str) -> None:
    try:
        os.rmdir(path)
    except OSError:
        pass  # not empty (or gone)


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root + "/")


def purge_files(media: str, capture_root: str, recordings: Sequence[str], tz: tzinfo, now: float,
                rules: Retention, protected: set[str], spans: Sequence[Span],
                dry_run: bool = False) -> dict:
    """Executor: apply the rules under `media`. {"capture": {room: {ms deleted}}, "files", "bytes", "errors",
    "by": {category: [files, bytes]}}. `dry_run`: nothing deleted, only counted."""
    stats: dict[str, Any] = {"capture": {}, "files": 0, "bytes": 0, "errors": 0, "by": {}, "dry_run": dry_run}

    def remove(path: str, category: str) -> bool:
        try:
            size = os.stat(path).st_size
            if not dry_run:
                os.remove(path)
        except OSError as err:
            if not dry_run:
                stats["errors"] += 1
                if stats["errors"] <= 3:
                    _LOGGER.warning("vigie: purge: %s not deleted: %s", path, err)
            return False
        stats["files"] += 1
        stats["bytes"] += size
        c = stats["by"].setdefault(category, [0, 0])
        c[0] += 1
        c[1] += size
        return True

    prot_ms: dict[str, set[int]] = {}
    for p in protected:
        if p.startswith(capture_root + "/"):
            parsed = parse_image_name(os.path.basename(p), tz)
            if parsed is not None:
                prot_ms.setdefault(parsed[0], set()).add(parsed[1])
    # 1. The capture: only day folders with an image older than retention.full.
    try:
        days = sorted(e for e in os.listdir(capture_root) if _DAY_RE.match(e))
    except OSError:
        days = []
    for day in days:
        try:
            start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=tz).timestamp()
        except ValueError:
            continue
        if now - start <= rules.full:  # nothing in it is older than retention.full
            continue
        day_dir = os.path.join(capture_root, day)
        try:
            rooms = os.listdir(day_dir)
        except OSError:
            continue
        for room in rooms:
            room_dir = os.path.join(day_dir, room)
            try:
                names = os.listdir(room_dir)
            except OSError:
                continue
            items: dict[int, str] = {}
            hds: list[tuple[int, bool]] = []
            for name in names:
                parsed = parse_image_name(name, tz)
                if parsed is None or parsed[0] != room:
                    continue
                items[parsed[1]] = name
                hds.append((parsed[1], parsed[2]))
            for ms in capture_deletions(hds, now, rules, prot_ms.get(room, set()), spans):
                old = now - ms / 1000 > rules.thin_until
                if remove(os.path.join(room_dir, items[ms]), "capture, events only" if old else "capture, thinned"):
                    stats["capture"].setdefault(room, set()).add(ms)
            if not dry_run:
                _rmdir_if_empty(room_dir)
        if not dry_run:
            _rmdir_if_empty(day_dir)
    # 2. Everything else under /media/cameras, by its age.
    recs = tuple(r.rstrip("/") for r in recordings)
    keep_dirs = {media.rstrip("/"), capture_root.rstrip("/"), *recs}
    visited = []
    for dirpath, dirnames, filenames in os.walk(media):
        dirnames[:] = [d for d in dirnames if os.path.join(dirpath, d) != capture_root.rstrip("/")]  # done above
        visited.append(dirpath)
        recording = any(_under(dirpath, r) for r in recs)
        for name in filenames:
            path = os.path.join(dirpath, name)
            try:
                t = os.stat(path).st_mtime
            except OSError:
                continue
            if file_deletion(t, now, rules, path in protected, spans, recording):
                remove(path, "camera recordings" if recording else "other pictures")
    if not dry_run:
        for dirpath in reversed(visited):  # the deepest first
            if dirpath.rstrip("/") not in keep_dirs:
                _rmdir_if_empty(dirpath)
    return stats


# What storage_usage() counts, in the order the panel shows them (the panel words them, with the rules' durations).
STORAGE_CATEGORIES = ("capture_full", "capture_thinned", "capture_old", "recordings", "other", "temporary")


def storage_usage(media: str, capture_root: str, recordings: Sequence[str], tmp: str, now: float,
                  rules: Retention) -> dict:
    """Executor: what each retention category takes on disk under `media`, by file age like purge_files:
    {"by": {category: [files, bytes]}, "files", "bytes", "disk": [total, used, free] | None, "took": s}.
    Every key of STORAGE_CATEGORIES is there (0 when empty); nothing is deleted."""
    t0 = time.monotonic()
    by: dict[str, list[int]] = {k: [0, 0] for k in STORAGE_CATEGORIES}
    recs = tuple(r.rstrip("/") for r in recordings)
    cap, tmp = capture_root.rstrip("/"), tmp.rstrip("/")

    for dirpath, _dirs, filenames in os.walk(media):
        if _under(dirpath, cap):
            cat = None  # by age, per file
        elif tmp and _under(dirpath, tmp):
            cat = "temporary"
        elif any(_under(dirpath, r) for r in recs):
            cat = "recordings"
        else:
            cat = "other"
        for name in filenames:
            try:
                st = os.stat(os.path.join(dirpath, name))
            except OSError:
                continue
            c = cat
            if c is None:
                age = now - st.st_mtime
                c = "capture_full" if age <= rules.full else "capture_thinned" if age <= rules.thin_until else "capture_old"
            by[c][0] += 1
            by[c][1] += st.st_size
    try:
        du = shutil.disk_usage(media)
        disk: Optional[list[int]] = [du.total, du.used, du.free]
    except OSError:
        disk = None
    return {"by": by, "files": sum(v[0] for v in by.values()), "bytes": sum(v[1] for v in by.values()),
            "disk": disk, "took": round(time.monotonic() - t0, 1)}
