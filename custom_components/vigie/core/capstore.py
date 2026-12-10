"""The continuous capture's images on disk, and their index in memory.

Layout: `<root>/<YYYY-MM-DD>/<room>/<room>_<YYYYMMDD>_<HHMMSS>_<fff>[_hd].jpg`, local time, one folder per
day and camera (~26,000 images a day at one every 3.3 s). The name alone gives the camera, the time to the
millisecond and the kind, so the index keeps only numbers and a path is rebuilt from them (`image_path`).
The name carries the date too: an incident's Drive folder holds the files flat, and they stay unique there.

During the hour repeated when the clocks go back, a name read from disk gives a time an hour early (the
first of the two): the index is sorted after a scan, the image is found, only its time is off for that
hour once a year.

`CaptureIndex`: per camera, the images' times (ms, `array('q')`) and HD flags, by time: ~9 bytes an image
(~3 MB for a week of 7 cameras), searched by bisection. `bands` groups them into the stretches the panel
draws on a camera's timeline.
"""

from __future__ import annotations

import os
import re
import tarfile
from array import array
from bisect import bisect_left, bisect_right
from datetime import datetime, tzinfo
from typing import Iterable, Optional

__all__ = ["image_name", "image_path", "parse_image_name", "day_folder", "CaptureIndex", "scan_tree",
           "backfill_chunks", "write_archive", "BACKFILL_CHUNK"]

BACKFILL_CHUNK = 300  # s of pictures per archive of an incident's backfill

_NAME_RE = re.compile(r"^(?P<room>[a-z0-9_]+?)_(?P<date>\d{8})_(?P<hms>\d{6})_(?P<ms>\d{3})(?P<hd>_hd)?\.jpg$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _local(ms: int, tz: tzinfo) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz)


def image_name(room: str, ms: int, hd: bool, tz: tzinfo) -> str:
    d = _local(ms, tz)
    return f"{room}_{d:%Y%m%d}_{d:%H%M%S}_{ms % 1000:03d}{'_hd' if hd else ''}.jpg"


def day_folder(ms: int, tz: tzinfo) -> str:
    return f"{_local(ms, tz):%Y-%m-%d}"


def image_path(root: str, room: str, ms: int, hd: bool, tz: tzinfo) -> str:
    return f"{root}/{day_folder(ms, tz)}/{room}/{image_name(room, ms, hd, tz)}"


def parse_image_name(name: str, tz: tzinfo) -> Optional[tuple[str, int, bool]]:
    """(room, ms, hd) of a capture image's file name, or None."""
    m = _NAME_RE.match(name)
    if not m:
        return None
    try:
        d = datetime.strptime(m["date"] + m["hms"], "%Y%m%d%H%M%S").replace(tzinfo=tz)
    except ValueError:
        return None
    return m["room"], int(d.timestamp()) * 1000 + int(m["ms"]), bool(m["hd"])


class CaptureIndex:
    """The capture's images per camera, by time (see the module's docstring)."""

    def __init__(self) -> None:
        self._t: dict[str, array] = {}
        self._hd: dict[str, bytearray] = {}
        self._bands: dict[str, list[list]] = {}  # room -> [[t0_ms, t1_ms, n, hd], ...] (see bands)

    def rooms(self) -> list[str]:
        return list(self._t)

    def __len__(self) -> int:
        return sum(len(a) for a in self._t.values())

    def count(self, room: str) -> int:
        return len(self._t.get(room, ()))

    def add(self, room: str, ms: int, hd: bool, gap_ms: int) -> None:
        """A new image (the newest of its camera; an older one is inserted in place)."""
        ts = self._t.setdefault(room, array("q"))
        flags = self._hd.setdefault(room, bytearray())
        if ts and ms < ts[-1]:
            i = bisect_right(ts, ms)
            ts.insert(i, ms)
            flags.insert(i, 1 if hd else 0)
            self._bands.pop(room, None)  # rebuilt at the next bands() with the default gap
            return
        ts.append(ms)
        flags.append(1 if hd else 0)
        bands = self._bands.get(room)
        if bands is None:
            return  # not computed yet: bands() will
        if bands and ms - bands[-1][1] <= gap_ms:
            b = bands[-1]
            b[1], b[2], b[3] = ms, b[2] + (0 if hd else 1), b[3] + (1 if hd else 0)
        else:
            bands.append([ms, ms, 0 if hd else 1, 1 if hd else 0])

    def replace(self, room: str, items: Iterable[tuple[int, bool]]) -> None:
        """All of a camera's images (from a scan), any order."""
        pairs = sorted(items)
        self._t[room] = array("q", (t for t, _ in pairs))
        self._hd[room] = bytearray(1 if h else 0 for _, h in pairs)
        self._bands.pop(room, None)

    def merge(self, room: str, items: Iterable[tuple[int, bool]]) -> None:
        """A scan's images plus those already indexed (taken while the scan ran)."""
        have = set(self._t.get(room, ()))
        extra = [(t, bool(self._hd[room][i])) for i, t in enumerate(self._t.get(room, ()))]
        self.replace(room, [*extra, *((t, h) for t, h in items if t not in have)])

    def remove(self, room: str, gone: set[int]) -> None:
        if not gone or room not in self._t:
            return
        ts, flags = self._t[room], self._hd[room]
        keep = [i for i, t in enumerate(ts) if t not in gone]
        self._t[room] = array("q", (ts[i] for i in keep))
        self._hd[room] = bytearray(flags[i] for i in keep)
        self._bands.pop(room, None)

    def items(self, room: str) -> list[tuple[int, bool]]:
        ts, flags = self._t.get(room, array("q")), self._hd.get(room, bytearray())
        return [(t, bool(flags[i])) for i, t in enumerate(ts)]

    def window(self, room: str, since_ms: int, until_ms: int, limit: int = 0) -> list[tuple[int, bool]]:
        """This camera's images from `since_ms` to `until_ms` (included), by time; `limit`: at most that many,
        the nearest to the middle of the window."""
        ts = self._t.get(room)
        if not ts:
            return []
        a, b = bisect_left(ts, since_ms), bisect_right(ts, until_ms)
        if limit and b - a > limit:
            mid = bisect_left(ts, (since_ms + until_ms) // 2)
            a = max(a, min(mid - limit // 2, b - limit))
            b = a + limit
        flags = self._hd[room]
        return [(ts[i], bool(flags[i])) for i in range(a, b)]

    def latest(self, room: str) -> Optional[tuple[int, bool]]:
        ts = self._t.get(room)
        return (ts[-1], bool(self._hd[room][-1])) if ts else None

    def bands(self, room: str, gap_ms: int, old_before_ms: int = 0, old_gap_ms: int = 0) -> list[list]:
        """The stretches of this camera's images: [[t0_ms, t1_ms, n_direct, n_hd], ...], a new one after a gap
        of more than `gap_ms` (`old_gap_ms` between images older than `old_before_ms`: the thinned ones).
        Cached; new images extend the last one (`add`)."""
        cached = self._bands.get(room)
        if cached is not None:
            return cached
        out: list[list] = []
        ts, flags = self._t.get(room, array("q")), self._hd.get(room, bytearray())
        for i, t in enumerate(ts):
            hd = flags[i]
            gap = old_gap_ms if old_gap_ms and t < old_before_ms else gap_ms
            if out and t - out[-1][1] <= gap:
                b = out[-1]
                b[1] = t
                b[3 if hd else 2] += 1
            else:
                out.append([t, t, 0 if hd else 1, 1 if hd else 0])
        self._bands[room] = out
        return out


def backfill_chunks(items: Iterable[tuple[float, str]], tz: tzinfo,
                    every: int = BACKFILL_CHUNK) -> list[tuple[str, list[str]]]:
    """An incident's backfill as archives: the pictures [(t, path)] by stretch of `every` s of local time, newest
    stretch first: [("backfill_<YYYYMMDD>_<HHMM>.tar.gz", [paths, oldest first])] (the name: the stretch's
    start). Videos are left out (sent as they are). Drive creates a file in ~2 s whatever its size, and a whole
    folder of pictures uploads in seconds as one file (~1 GB in ~20 s, against ~30 min one file per picture);
    one archive per stretch keeps the minutes just before the alarm safe early."""
    buckets: dict[int, list[tuple[float, str]]] = {}
    for t, p in items:
        if not p.endswith(".mp4"):
            buckets.setdefault(int(t // every), []).append((t, p))
    out = []
    for b in sorted(buckets, reverse=True):
        d = datetime.fromtimestamp(b * every, tz)
        out.append((f"backfill_{d:%Y%m%d_%H%M}.tar.gz", [p for _, p in sorted(set(buckets[b]))]))
    return out


def write_archive(path: str, files: Iterable[str]) -> tuple[int, int]:
    """Executor: these files into a tar.gz at `path`, flat (by their names: extracted into the downloaded
    incident folder, the report's gallery finds them). JPEGs don't shrink: gzip level 1, the fastest.
    Missing files are skipped. (files, bytes of the archive)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    n = 0
    with tarfile.open(path, "w:gz", compresslevel=1) as tar:
        for p in files:
            try:
                tar.add(p, arcname=os.path.basename(p))
            except FileNotFoundError:
                continue
            n += 1
    return n, os.path.getsize(path)


def scan_tree(root: str, tz: tzinfo, rooms: Iterable[str]) -> dict[str, list[tuple[int, bool]]]:
    """Every capture image under `root` (executor): {room: [(ms, hd), ...]}, unsorted."""
    rooms = set(rooms)
    out: dict[str, list[tuple[int, bool]]] = {r: [] for r in rooms}
    try:
        days = [e.path for e in os.scandir(root) if e.is_dir() and _DAY_RE.match(e.name)]
    except OSError:
        return out
    for day in days:
        for room in rooms:
            try:
                names = os.listdir(os.path.join(day, room))
            except OSError:
                continue
            for name in names:
                p = parse_image_name(name, tz)
                if p is not None and p[0] == room:
                    out[room].append((p[1], p[2]))
    return out
