"""The incident summary: which pictures to send, the prompt, the answer (no I/O).

Every `summary.every` s while the capture runs (countdown or alarm), the HA layer collects the
pictures taken since the last summary (the capture's images, the camera events: person checks,
trusted detections, camera checks) and asks Gemini what is happening and how likely a burglary
is. The answer is notified to the owner and kept in the arm session."""

from __future__ import annotations

import copy
import time as _time
from dataclasses import dataclass, replace
from typing import Any, Optional

from .prompts import DEFAULT_SUMMARY_PROMPT, household_part


HUMAN_SHARE = 0.7  # at most this share of the pictures have a person (7 of 10): the rest shows every camera


@dataclass(frozen=True)
class Picture:
    """A candidate picture for the summary."""
    path: str
    t: float  # epoch
    room: str
    hd: bool = False
    human: bool = False  # a person was detected or confirmed on it
    note: str = ""  # what it is (shown to Gemini): "person check, human 92 %", "camera check"...


def pick_pictures(pictures: list[Picture], max_n: int, rooms: Optional[list[str]] = None) -> list[Picture]:
    """At most `max_n` pictures, in time order: the human ones first (spread over the window, at most
    HUMAN_SHARE of them), then the others evenly spaced in time, one camera after the other, HD preferred.

    The same file is never sent twice. It often comes twice: a camera event (person check, trusted
    detection, camera check) reuses the capture's image, so the copies are merged, keeping the image's
    own time and what the event says about it (human, its note)."""
    if max_n <= 0 or not pictures:
        return []
    by_path: dict[str, Picture] = {}
    for p in sorted(pictures, key=lambda p: p.t):
        if not p.path:
            continue
        q = by_path.get(p.path)
        by_path[p.path] = p if q is None else replace(
            q, hd=q.hd or p.hd, human=q.human or p.human, note=_merge_notes(q.note, p.note))
    pics = sorted(by_path.values(), key=lambda p: p.t)
    humans = [p for p in pics if p.human]
    chosen = _spread(humans, max(1, int(max_n * HUMAN_SHARE))) if humans else []
    left = max_n - len(chosen)
    if left > 0:
        others = [p for p in pics if p not in chosen]
        present = {p.room for p in others}
        order = [r for r in (rooms or []) if r in present] + sorted(present - set(rooms or []))
        by_room = {r: [p for p in others if p.room == r] for r in order}
        # each camera gets its share, round-robin; HD frames when it has enough (sharper)
        share = dict.fromkeys(order, 0)
        n = 0
        while n < left:
            grew = False
            for r in order:
                if n < left and share[r] < len(by_room[r]):
                    share[r] += 1
                    n += 1
                    grew = True
            if not grew:
                break
        for r in order:
            ps = by_room[r]
            hd = [p for p in ps if p.hd]
            pool = hd if len(hd) >= share[r] else ps
            chosen += _spread(pool, share[r])
    return sorted(chosen, key=lambda p: p.t)[:max_n]


def _merge_notes(a: str, b: str) -> str:
    """Two notes on the same image: the event's rather than the bare "capture", both if they differ."""
    if not a or a == "capture":
        return b or a
    if not b or b == "capture" or b in a:
        return a
    return f"{a}; {b}"


def _spread(pics: list[Picture], n: int) -> list[Picture]:
    """n pictures evenly spaced over the list (time-sorted), always the newest."""
    if n <= 0 or not pics:
        return []
    if len(pics) <= n:
        return list(pics)
    if n == 1:
        return [pics[-1]]
    step = (len(pics) - 1) / (n - 1)
    return [pics[round(i * step)] for i in range(n)]


SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string",
                    "description": "What is happening, in {language}, 2 to 4 short sentences: who is where, "
                                   "what they do, what changed since the previous summary"},
        "burglary_likelihood": {"type": "number", "minimum": 0, "maximum": 1,
                                "description": "How likely a burglary is in progress, from 0 (certainly not: "
                                               "nobody, the owner, a pet sitter, a visitor) to 1 (certainly)"},
        "humans_seen": {"type": "boolean", "description": "True if a human is visible in any image"},
        "key_image": {"type": "integer", "minimum": 1,
                      "description": "The number of the image that best shows what is happening"},
    },
    "required": ["summary", "burglary_likelihood", "humans_seen", "key_image"],
    "additionalProperties": False,
}


def _hm(t: float) -> str:
    return _time.strftime("%H:%M:%S", _time.localtime(t))


def summary_schema(language: str = "English") -> dict:
    """SUMMARY_SCHEMA, its summary asked in `language` (a language's name in English: French)."""
    schema = copy.deepcopy(SUMMARY_SCHEMA)
    desc = schema["properties"]["summary"]["description"]
    schema["properties"]["summary"]["description"] = desc.replace("{language}", language)
    return schema


def summary_prompt(pictures: list[Picture], situation: str, events: list[str], previous: str = "",
                   notes: Optional[dict[str, str]] = None, template: str = DEFAULT_SUMMARY_PROMPT,
                   household: str = "", language: str = "English") -> str:
    """The prompt (`template`: prompts.summary): the situation, a legend of the images (camera, time,
    kind), what the alarm saw meanwhile (doors, detections), and the previous summary."""
    legend = "\n".join(
        f"Image {i}: camera \"{p.room}\" at {_hm(p.t)}" + (" (high resolution)" if p.hd else "")
        + (f", {p.note}" if p.note else "") + (" — a person was detected on it" if p.human else "")
        for i, p in enumerate(pictures, 1))
    cams = "".join(f"\n- {room}: {txt}" for room, txt in (notes or {}).items() if txt)
    ev = "\n".join(f"- {e}" for e in events[-25:]) or "- (nothing)"
    return template.format(
        situation=situation, household=household_part(household),
        cameras=f"About the cameras:{cams}\n" if cams else "", images=legend, events=ev,
        previous=f"\nYour previous summary: {previous}\n" if previous else "", language=language)


@dataclass(frozen=True)
class Summary:
    text: str
    likelihood: float
    humans: bool
    key_image: int  # 1-based
    model: str = ""

    @staticmethod
    def from_dict(data: Any, model: str) -> Optional["Summary"]:
        if not isinstance(data, dict) or not str(data.get("summary") or "").strip():
            return None
        try:
            lk = min(1.0, max(0.0, float(data.get("burglary_likelihood", 0) or 0)))
        except (TypeError, ValueError):
            lk = 0.0
        try:
            key = int(data.get("key_image") or 1)
        except (TypeError, ValueError):
            key = 1
        return Summary(str(data["summary"]).strip(), lk, bool(data.get("humans_seen")), max(1, key), model)


def likelihood_label(lk: float, lang: str = "fr") -> str:
    """The notification title's label of a burglary likelihood, in `lang`."""
    from .lang import tr
    return tr(lang, "engine.likelihood_high" if lk >= 0.7 else "engine.likelihood_mid" if lk >= 0.4
              else "engine.likelihood_low")
