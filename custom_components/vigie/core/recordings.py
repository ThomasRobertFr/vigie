"""A camera's own recordings (its FTP uploads), grouped into events.

A camera uploads clips (.mp4) and pictures (.jpg) into a folder, with its local time in each file name.
The layout is configurable (`recordings: {path, folders, time}`); the defaults are a Reolink camera's:
`Front door_00_YYYYMMDDHHMMSS.mp4` (the clip, named after its start) and `Front door_00_YYYYMMDDHHMMSS.jpg`
(a picture a few seconds later) in `<path>/YYYY/MM/DD/`. Vigie shows each clip + picture as one trace on the
timeline. The pairing windows below were tuned on a Reolink camera.

Such a camera isn't regular about it: a clip that follows another closely comes without a picture
(the HA layer then takes a frame from the clip), and a second detection during a clip adds a picture
of its own, a minute later. Such a lone picture joins the clip it belongs to (see `group_recordings`)."""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

DEFAULT_FOLDERS = "%Y/%m/%d"  # the day sub-folder under `recordings.path` ("": the files are in `path` itself)
DEFAULT_TIME = "%Y%m%d%H%M%S"  # the start time in a file name
# The directives `folders` and `time` may use, and what each matches in a name.
TIME_DIRECTIVES = {"Y": r"\d{4}", "y": r"\d{2}", "m": r"\d{2}", "d": r"\d{2}", "H": r"\d{2}", "M": r"\d{2}",
                   "S": r"\d{2}"}
FOLDER_DIRECTIVES = ("Y", "y", "m", "d")
EXTENSIONS = {"jpg": "jpg", "jpeg": "jpg", "mp4": "mp4"}
PAIR_WITHIN = 30.0  # s: a picture and a clip this close are the same event
DURING_WITHIN = 120.0  # s: a lone picture this soon after a clip's start was taken during it
BEFORE_WITHIN = 60.0  # s: a lone picture this soon before a clip without its own picture is that clip's
SETTLED_AFTER = 30.0  # s without any change to its files before an event is recorded (uploads finished)


@dataclass
class Recording:
    """One event: a clip, a picture, or both."""
    start: datetime  # naive, the camera's local time (the first file's name)
    jpg: Optional[str] = None
    mp4: Optional[str] = None
    mtime: float = 0.0  # epoch of the latest change to its files
    extra: list[str] = field(default_factory=list)  # more pictures taken during the clip

    @property
    def names(self) -> list[str]:
        return [n for n in (self.jpg, *self.extra, self.mp4) if n]


def check_time_format(fmt: str, allowed: tuple = tuple(TIME_DIRECTIVES)) -> Optional[str]:
    """What is wrong with a strftime format made of `allowed` directives and plain text (None: fine)."""
    for m in re.finditer(r"%(.?)", fmt):
        if m.group(1) not in allowed:
            return f"%{m.group(1)} is not supported (only {', '.join('%' + d for d in allowed)})"
    return None


@functools.lru_cache(maxsize=8)
def _time_re(fmt: str) -> re.Pattern:
    """The regex of a `time` format: its digits not preceded by another digit, anywhere in the name."""
    parts = re.split(r"(%.)", fmt)
    body = "".join(TIME_DIRECTIVES[p[1]] if p.startswith("%") else re.escape(p) for p in parts if p)
    return re.compile(rf"(?<!\d)({body})")


def parse_recording_name(name: str, time: str = DEFAULT_TIME) -> Optional[tuple[datetime, str]]:
    """(local time, "jpg" | "mp4") of a recording's file name, None for any other file. The time is the
    last match of the `time` format in the name (its extension removed)."""
    stem, dot, ext = name.rpartition(".")
    kind = EXTENSIONS.get(ext.lower()) if dot else None
    if kind is None:
        return None
    for m in reversed(list(_time_re(time).finditer(stem))):
        try:
            return datetime.strptime(m.group(1), time), kind
        except ValueError:
            continue
    return None


def recording_subs(days: list[datetime], folders: str = DEFAULT_FOLDERS) -> list[str]:
    """The sub-folders to list for these days, without repeats ([""]: the folder itself)."""
    return list(dict.fromkeys(d.strftime(folders).strip("/") for d in days)) if folders else [""]


def recording_path(base: str, sub: str, name: str) -> str:
    return f"{base}/{sub}/{name}" if sub else f"{base}/{name}"


def group_recordings(files: list[tuple[str, float]], time: str = DEFAULT_TIME) -> list[Recording]:
    """Events from (file name, mtime) pairs of one folder, oldest first.

    A file joins the latest event when that one has no file of its kind yet and starts at most
    PAIR_WITHIN s earlier; else it starts a new one (two clips in a row are two events)."""
    parsed = sorted(((p[0], p[1], name, mtime) for name, mtime in files if (p := parse_recording_name(name, time))),
                    key=lambda x: (x[0], x[2]))
    out: list[Recording] = []
    for stamp, kind, name, mtime in parsed:
        last = out[-1] if out else None
        if last is not None and getattr(last, kind) is None and (stamp - last.start).total_seconds() <= PAIR_WITHIN:
            setattr(last, kind, name)
            last.mtime = max(last.mtime, mtime)
        else:
            rec = Recording(start=stamp, mtime=mtime)
            setattr(rec, kind, name)
            out.append(rec)
    return _attach_lone_pictures(out)


def _attach_lone_pictures(recs: list[Recording]) -> list[Recording]:
    """A picture without a clip goes to the next clip if that one has no picture and starts within
    BEFORE_WITHIN, else to the previous clip if it started within DURING_WITHIN (a second detection
    during it). Otherwise it stays an event of its own."""
    out: list[Recording] = []
    for i, rec in enumerate(recs):
        if rec.mp4 is not None or rec.jpg is None or rec.extra:
            out.append(rec)
            continue
        nxt = recs[i + 1] if i + 1 < len(recs) else None
        prev = out[-1] if out else None
        if nxt is not None and nxt.mp4 and nxt.jpg is None and (nxt.start - rec.start).total_seconds() <= BEFORE_WITHIN:
            nxt.jpg, nxt.start, nxt.mtime = rec.jpg, rec.start, max(nxt.mtime, rec.mtime)
        elif prev is not None and prev.mp4 and (rec.start - prev.start).total_seconds() <= DURING_WITHIN:
            if prev.jpg is None:
                prev.jpg = rec.jpg
            else:
                prev.extra.append(rec.jpg)
            prev.mtime = max(prev.mtime, rec.mtime)
        else:
            out.append(rec)
    return out


def settled(rec: Recording, now: float) -> bool:
    """Its files stopped changing: the upload is over."""
    return now - rec.mtime >= SETTLED_AFTER
