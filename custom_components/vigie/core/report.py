"""The incident report: one HTML page in the incident's Drive folder, listing the arm session's events
with their pictures, rebuilt while the incident runs (incident.py, IncidentMixin._report_loop).

The page is self-contained (inline CSS, no script) and links its pictures by their file names: Drive keeps
an incident's files flat in its sub-folder, so the page opens in a browser from the downloaded folder.
Drive's own preview shows HTML as source: it only renders once downloaded.

Pictures: those of the capture (already in the incident's folder) and those of the events from
`image_since` on (the caller copies them to the folder: `Report.images`). Older events are listed with
the day folder their pictures are in. Videos are linked when they are in the folder, never copied.
"""

from __future__ import annotations

import hashlib
import html
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import quote

from .sessions import CLOSE_GRACE

CAPTURE_FOLDER_RE = re.compile(r"^(incident|test|drill|visit)_(\d{8})_(\d{6})$")  # an incident's or a visit's folder (Drive and /media)
REPORT_NAME = "incident.html"
STATUS = {"human": ("🔴", "Human"), "likely_human": ("🟠", "Likely human"), "possible_human": ("🟡", "Possible human"),
          "pet": ("🐱", "Pet"), "false_positive": ("🟢", "Nobody"), "trace": ("⚪", "Trace")}
MODES = {"llm": "person check", "evidence": "camera detection", "trusted": "camera's person detection (trusted)",
         "visit": "camera's person detection (visitor mode)", "check": "camera check", "garden": "garden check",
         "recording": "camera recording", "trace": "periodic snapshot", "contact": "door or window"}
ALARM = {"arming": "🛡️ Arming", "armed": "🛡️ Armed", "rearmed": "🛡️ Back to armed", "resumed": "🔁 Resumed after a restart",
         "pending": "⏳ Countdown", "bypass_countdown": "⏳ Countdown (bypassed sensor reopened)",
         "triggered": "🚨 Alarm triggered", "disarmed": "🔓 Disarmed", "closed_on_startup": "🔓 Closed at startup"}
_UPDATED = "\x00UPDATED\x00"  # replaced after hashing: the page counts as changed only when its content does


@dataclass
class Report:
    html: str
    key: str  # hash of the page without its "updated at": unchanged -> no new upload
    images: list[str] = field(default_factory=list)  # local files the page links that the folder may lack


def folder_start(folder: str) -> Optional[float]:
    """When an incident started, from its folder's name (incident_<date>_<time>, local time)."""
    m = CAPTURE_FOLDER_RE.match(folder)
    if not m:
        return None
    try:
        return time.mktime(time.strptime(m.group(2) + m.group(3), "%Y%m%d%H%M%S"))
    except (ValueError, OverflowError):
        return None


def pick_session(sessions: list[dict], t: float) -> Optional[dict]:
    """The arm session that was running at `t` (an incident's start), the last one if several."""
    found = None
    for s in sessions:
        end = s.get("ended")
        if s.get("started", 0) <= t and (end is None or t <= end + CLOSE_GRACE):
            found = s
    return found


def extra_camera_events(events: list[dict], history: dict[str, Any], doors: dict[str, Any],
                        since: float, until: float, session_start: Optional[float] = None) -> list[dict]:
    """Camera events the session doesn't hold, for the page: the camera recordings (session events only
    while armed) from the session's start or `since`, whichever is first, and the door
    events from `since` (the backfill before the incident: what its start sends to the folder), up to `until`."""
    have = {(e.get("room"), e.get("t")) for e in events if e.get("kind") == "camera"}
    rec_from = min(since, session_start) if session_start is not None else since
    out = []
    for room, evs in history.items():
        out += [e for e in evs if e.get("why") == "recording" and rec_from <= e.get("t", 0) <= until]
    for room, evs in doors.items():
        out += [e for e in evs if since <= e.get("t", 0) <= until]
    return [e for e in out if (e.get("room"), e.get("t")) not in have]


def _hm(t: float, seconds: bool = True) -> str:
    return time.strftime("%H:%M:%S" if seconds else "%H:%M", time.localtime(t))


def _day(t: float) -> str:
    return time.strftime("%a %d %b %Y", time.localtime(t))


def _e(s: Any) -> str:
    return html.escape(str(s), quote=True)


def _href(name: str) -> str:
    return _e(quote(name))  # relative, same folder: "Front door_00_….jpg" -> "Front%20door_00_….jpg"


class _Builder:
    def __init__(self, folder: str, image_since: float, folder_files: Optional[set[str]],
                 names: Optional[dict[str, str]] = None) -> None:
        self.names = dict(names or {})  # zones.<key>.name
        self.folder = folder
        self.image_since = image_since
        self.folder_files = folder_files  # names known to be in the Drive folder (None: unknown)
        self.images: list[str] = []

    def in_folder(self, path: str) -> bool:
        return os.path.basename(os.path.dirname(path)) == self.folder

    def pictures(self, paths: list[str], t: float) -> str:
        """Thumbnails of these local files (copied to the folder when recent enough), else where they are."""
        paths = [p for p in paths if p]
        if not paths:
            return ""
        if t < self.image_since and not all(self.in_folder(p) for p in paths):
            return f'<div class="note">{len(paths)} picture(s) in the Drive day folder {_e(time.strftime("%Y-%m-%d", time.localtime(t)))}</div>'
        out = []
        for p in paths:
            name = os.path.basename(p)
            if p.endswith(".mp4"):
                if self.folder_files is not None and name not in self.folder_files:
                    continue  # videos are never copied: linked only when already there
                out.append(f'<a class="vid" href="{_href(name)}">▶ {_e(name)}</a>')
                continue
            if not self.in_folder(p) and p not in self.images:
                self.images.append(p)
            out.append(f'<a href="{_href(name)}"><img src="{_href(name)}" loading="lazy" alt="{_e(name)}"></a>')
        return f'<div class="pics">{"".join(out)}</div>' if out else ""

    def event(self, ev: dict) -> str:
        kind, t = ev.get("kind"), float(ev.get("t") or 0)
        cls, body = kind or "other", ""
        if kind == "camera":
            room = self.names.get(ev.get("room") or "", ev.get("room") or "?")
            dot, label = STATUS.get(ev.get("status") or "", ("⚪", ev.get("status") or "?"))
            if ev.get("pending"):
                dot, label = "⏳", "Being checked"
            verdict = ev.get("verdict")
            v: dict = verdict if isinstance(verdict, dict) else {}
            conf = f" {float(v['confidence']) * 100:.0f}%" if v.get("human") and v.get("confidence") is not None else ""
            head = f'{dot} <b>{_e(room)}</b> · {_e(label)}{_e(conf)} <span class="muted">· {_e(MODES.get(ev.get("mode") or "", ev.get("mode") or ""))}</span>'
            if ev.get("burglary"):
                head += " · 🔍 burglary signs"
            text = "".join(f"<div>{_e(x)}</div>" for x in (v.get("description"), v.get("changes") and f"Changes: {v['changes']}") if x)
            files = [*(ev.get("frames") or ()), ev.get("hd"), ev.get("video")]
            body = head + text + self.pictures([f for f in files if f], t)
            cls += " " + (ev.get("status") or "")
        elif kind == "alarm":
            m = ev.get("milestone") or ""
            body = f"<b>{_e(ALARM.get(m, m))}</b>"
            extra = [f"by {ev['by']}" if ev.get("by") else "", ", ".join(ev.get("sensors") or ()),
                     f"{ev['delay']:.0f} s" if isinstance(ev.get("delay"), (int, float)) else "", ev.get("reason") or ""]
            extra = [x for x in extra if x]
            if extra:
                body += f' <span class="muted">· {_e(" · ".join(extra))}</span>'
            cls += " " + m
        elif kind == "contact":
            body = f'🚪 <b>{_e(ev.get("label") or ev.get("entity") or "?")}</b> opened' + (" (bypassed)" if ev.get("bypassed") else "")
        elif kind == "garden":
            m = ev.get("milestone") or ""
            body = {"started": "🌳 <b>Garden watch</b>: someone in the garden (level 1: warning)",
                    "ended": "🌳 <b>Garden watch</b> over"}.get(m, f"🌳 <b>Garden watch</b>: level {_e(ev.get('level'))}"
                                                           + (" (siren)" if ev.get("level") == 2 else ""))
        elif kind == "tamper":
            body = self.tamper(ev)
        elif kind == "summary":
            lk = ev.get("likelihood")
            body = ("🧠 <b>Summary</b>" + (f' <span class="muted">· burglary likelihood {float(lk) * 100:.0f}%</span>' if isinstance(lk, (int, float)) else "")
                    + f'<div>{_e(ev.get("text") or "")}</div>' + self.pictures(list(ev.get("images") or ([ev["image"]] if ev.get("image") else [])), t))
        elif kind == "action":
            body = _e(ev.get("msg") or "")
            if ev.get("detail"):
                cls += " detail"
        else:
            body = _e(kind or "?")
        return f'<li class="{_e(cls)}"><span class="t">{_hm(t)}</span><div class="b">{body}</div></li>'

    def zone(self, key: Any) -> str:
        return self.names.get(key or "", key or "?")

    def tamper(self, ev: dict) -> str:
        """A tampering event: what happened, and in which zone (the one it recorded)."""
        what = ev.get("event") or ""
        where = ev.get("room")
        if what in ("camera_lost", "camera_back", "siren_lost", "siren_back"):
            thing, state = what.split("_")
            extra = f' <span class="muted">· {_e(ev["siren"])}</span>' if thing == "siren" and ev.get("siren") else ""
            return f"📵 <b>{_e(self.zone(where))}</b> {thing} {state}{extra}"
        if what == "cameras_unreachable_at_arming":
            return "📵 Cameras unreachable at arming: " + _e(", ".join(self.zone(r) for r in ev.get("rooms") or ()))
        if what == "sirens_unreachable_at_arming":
            return "📵 Sirens unreachable at arming: " + _e(", ".join(map(str, ev.get("sirens") or ())))
        if what == "light_on":
            zone = f"<b>{_e(self.zone(ev['room']))}</b> " if ev.get("room") else ""
            return f"💡 {zone}light switched on during the alarm: {_e(ev.get('entity') or '?')}"
        if what in ("internet_lost", "internet_back"):
            return "🌐 Internet " + ("lost" if what == "internet_lost" else "back")
        return f"📵 {_e(what or '?')}"


CSS = """
:root { color-scheme: light dark; --bg: #f4f4f7; --card: #fff; --text: #222; --muted: #777; --line: #e3e3ea; --accent: #7c3aed; }
@media (prefers-color-scheme: dark) { :root { --bg: #17171c; --card: #22222a; --text: #e6e6ee; --muted: #9a9aa8; --line: #33333d; } }
body { margin: 0; font: 14px/1.45 system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--text); }
main { max-width: 1100px; margin: 0 auto; padding: 16px; }
h1 { font-size: 20px; margin: 4px 0; overflow-wrap: anywhere; } h2 { font-size: 16px; margin: 24px 0 8px; }
.muted, .note { color: var(--muted); } .note { font-size: 12px; margin-top: 4px; }
.card { background: var(--card); border-radius: 14px; padding: 12px 16px; margin: 10px 0; }
ul.ev { list-style: none; margin: 0; padding: 0; }
ul.ev li { display: flex; gap: 12px; padding: 8px 4px; border-bottom: 1px solid var(--line); }
ul.ev li .t { flex: none; width: 64px; color: var(--muted); font-variant-numeric: tabular-nums; }
ul.ev li .b { min-width: 0; flex: 1; }
ul.ev li.triggered, ul.ev li.human { background: color-mix(in srgb, #d20f39 8%, transparent); }
ul.ev li.pending, ul.ev li.bypass_countdown, ul.ev li.likely_human { background: color-mix(in srgb, #df8e1d 9%, transparent); }
ul.ev li.detail { font-size: 12px; color: var(--muted); padding: 3px 4px; }
#details:not(:checked) ~ main li.detail { display: none; }
.pics { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
.pics img { height: 110px; border-radius: 8px; display: block; background: var(--line); }
.vid { font-size: 12px; align-self: center; }
.gal img { height: 84px; }
.toggle { position: fixed; top: 10px; right: 12px; font-size: 12px; background: var(--card); padding: 4px 10px; border-radius: 99px; }
"""


def build_report(*, folder: str, t0: float, session: Optional[dict], events: list[dict], captures: Optional[dict],
                 updated: float, running: bool, image_since: float, folder_files: Optional[set[str]] = None,
                 names: Optional[dict[str, str]] = None) -> Report:
    """The page of incident `folder` (started at `t0`): `session` (the arm session it belongs to, or None)
    and its `events` (oldest first), the capture's images per camera (`captures`: the capture index's
    {"rooms": {room: [[t, name, hd], ...]}}), pictures copied for events from `image_since` on.
    `folder_files`: the names already in the Drive folder (for the videos), None if unknown.
    `names`: each zone's name ({key: name}); a key without one shows as is."""
    b = _Builder(folder, image_since, folder_files, names)
    rows = "".join(b.event(ev) for ev in sorted(events, key=lambda e: e.get("t", 0)))
    n_detail = sum(1 for ev in events if ev.get("kind") == "action" and ev.get("detail"))
    if session is not None:
        end = session.get("ended")
        mode = str(session.get("mode") or "armed").replace("armed_", "").replace("_", " ")
        what = (f'Arm session « {_e(mode)} » · {_e(_day(session.get("started", t0)))} {_hm(session.get("started", t0), False)}'
                f' → {_hm(end, False) if end else "still armed"}')
    else:
        what = "No arm session (events outside the sessions)"
    gal = ""
    for room, imgs in sorted(((captures or {}).get("rooms") or {}).items()):
        hd = [x for x in imgs if x[2]] or imgs[::6]  # the HD frames (every 30 s), else one direct image in 6
        links = "".join(f'<a href="{_href(n)}" title="{_hm(t)}"><img src="{_href(n)}" loading="lazy" alt="{_e(n)}"></a>' for t, n, _ in hd)
        gal += (f'<h3>{_e(b.names.get(room, room))} <span class="muted">· {len(imgs)} images'
                f'{f", {len(hd)} shown" if len(hd) < len(imgs) else ""}</span></h3><div class="pics gal">{links}</div>')
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vigie · {_e(folder)}</title><style>{CSS}</style></head>
<body><input type="checkbox" id="details" hidden><label class="toggle" for="details">low-level lines ({n_detail})</label>
<main>
<h1>Vigie · {_e(folder)}</h1>
<div class="muted">Incident started {_e(_day(t0))} at {_hm(t0)} · {"<b>still running</b>" if running else "over"} · page updated {_UPDATED}</div>
<div class="card">{what}<div class="note">Pictures are in this folder (download the whole folder and open this page). The minutes before the incident come as <b>backfill_&lt;time&gt;.tar.gz</b> archives: extract them into this folder for the capture gallery. Low-level log lines: the button at the top right.</div></div>
<h2>Events</h2>
<div class="card"><ul class="ev">{rows or '<li class="muted">No event.</li>'}</ul></div>
<h2>Capture</h2>
<div class="card">{gal or '<span class="muted">No capture image.</span>'}</div>
</main></body></html>
"""
    key = hashlib.sha256(page.encode()).hexdigest()
    return Report(page.replace(_UPDATED, _e(f"{_day(updated)} {_hm(updated)}")), key, b.images)
