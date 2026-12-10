"""Gemini prompts, schemas and answer parsing (no I/O)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

# The prompts are templates (vigie.yaml `prompts:` overrides them): str.format placeholders, in braces.
# What a house adds (pets, who may come in, a camera that hallucinates) goes in `prompts.household` or in a
# zone's `note`, or in a template of its own; these defaults know nothing about any house.
LANGUAGES = {"en": "English", "fr": "French"}  # vigie.yaml `language`: messages, and the summary's language

DEFAULT_PERSON_PROMPT = (
    "You're in charge of checking if a human is visible on security camera pictures. You are given "
    "{frames}. Consider all frames together and report a single verdict for the sequence. It is "
    "important to not trigger false positives — only report human_detected as true if you are "
    "absolutely sure. Do not report humans that you think you see very sparsely (just a foot, hidden "
    "behind a tree, etc.). {household}Include a confidence "
    "score for human detection on a scale from 0 to 1, where 0 means certainly no human and 1 means "
    "certainly a human. Also describe the human (and pet, if visible), including their location in "
    "the frame and whether they move between frames."
)

DEFAULT_CAMERA_CHECK_PROMPT = (
    "You check the security camera \"{camera}\" of a house {situation}.{note} {images}\n"
    "1. Is a human visible in the latest image? Pets (cats, dogs…) are not humans (report "
    "pet_detected if a pet is visible). Only report a human if you are sure; give your confidence "
    "from 0 to 1.{garden_note}\n"
    "2. Are there signs of a burglary in progress: furniture or objects moved, missing or added, "
    "drawers, cupboards or doors opened, mess, a person carrying things? Ignore the changes the alarm "
    "system makes itself: lights switched off, blinds or shutters closing, the camera switching "
    "between day and night (infrared, black and white) vision, exposure or colour changes, and small "
    "shifts of the camera's viewpoint. Say briefly what changed.\n"
    "3. Describe the latest image in one or two sentences."
)

DEFAULT_GARDEN_NOTE = ("This is the garden: only trust a full human you can clearly see, not a shape behind "
                       "a tree or a hedge (you regularly hallucinate those).")

DEFAULT_SUMMARY_PROMPT = (
    "You watch the security cameras of a house: {situation}. {household}The alarm system itself "
    "switches lights off, closes blinds and makes cameras switch to night vision: ignore those changes.\n"
    "{cameras}\nImages, in time order:\n{images}\n\nWhat the alarm saw meanwhile:\n{events}\n{previous}"
    "\nSummarise what is happening, in {language}, for the owner reading it on their phone, and say how "
    "likely a burglary is in progress (people searching rooms, carrying things, forcing doors or "
    "windows, covering cameras: likely; one person walking straight to where the alarm is disarmed, "
    "or nobody at all: unlikely). Pick the image that best shows the situation."
)

# Each template's placeholders (a template may use any of its own, each at most as often as it likes).
PROMPT_FIELDS = {
    "person": {"frames", "household"},
    "camera_check": {"camera", "situation", "note", "images", "garden_note", "household"},
    "summary": {"situation", "household", "cameras", "images", "events", "previous", "language"},
}


def household_part(text: str) -> str:
    """{household}: the household note and a space, or nothing (the templates put it before a sentence)."""
    return text.strip() + " " if text and text.strip() else ""


PERSON_SCHEMA = {
    "type": "object",
    "properties": {
        "human_detected": {"type": "boolean", "description": "True if a human is visible in any of the frames"},
        "pet_detected": {"type": "boolean", "description": "True if a pet (cat, dog…) is visible in any of the frames"},
        "human_confidence": {"type": "number", "minimum": 0, "maximum": 1,
                             "description": "Confidence score that a human is present, from 0 (certainly "
                                            "not) to 1 (certainly present)"},
        "description": {"type": "string",
                        "description": "Description of the human and/or pet across the frames, including "
                                       "their location in the frame and any movement between frames"},
    },
    "required": ["human_detected", "pet_detected", "human_confidence", "description"],
    "additionalProperties": False,
}


def is_hd(path: str) -> bool:
    """An HD image: Vigie names every HD image it saves "..._hd.jpg"."""
    return path.endswith("_hd.jpg")


def _ordinals(idx: list[int]) -> str:
    words = [str(i + 1) for i in idx]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def sequence_phrase(hd: list[bool], spacing: float) -> str:
    """How the person prompt describes the capture's images: `hd[i]`, image i is HD; about `spacing` s apart."""
    n = len(hd)
    txt = (f"{n} frame(s) from the same camera, captured about {spacing:g} seconds apart in chronological "
           "order")
    hi = [i for i, h in enumerate(hd) if h]
    if n == 1:
        return f"one {'high' if hd[0] else 'low'}-resolution frame from the camera"
    if len(hi) == n:
        return txt + ", all high-resolution"
    if not hi:
        return txt + ", all low-resolution"
    return (txt + f"; frame{'s' if len(hi) > 1 else ''} {_ordinals(hi)} "
            f"{'are' if len(hi) > 1 else 'is'} high-resolution, the others low-resolution: use the "
            "high-resolution ones to check details the low-resolution frames leave ambiguous")


def frames_phrase(n_frames: int, hd: bool) -> str:
    """How the prompt describes the images it gets."""
    if n_frames <= 0:
        return "one high-resolution frame from the camera"
    txt = (f"{n_frames} low-resolution frame(s) from the same camera, captured about one second "
           "apart in chronological order")
    if hd:
        txt += (", followed by one high-resolution frame of the same scene taken a few seconds later; "
                "use it to check details the low-resolution frames leave ambiguous")
    return txt


def _confidence(data: dict) -> float:
    """The answer's human_confidence (0 when missing or not a number)."""
    try:
        return float(data.get("human_confidence", 0) or 0)
    except (TypeError, ValueError):
        return 0.0


@dataclass(frozen=True)
class Verdict:
    """What the LLM said (None fields when it failed)."""
    human: bool = False
    confidence: float = 0.0
    pet: bool = False
    description: str = ""
    model: str = ""

    @staticmethod
    def from_dict(data: Any, model: str) -> Optional["Verdict"]:
        """Gemini's JSON answer (PERSON_SCHEMA) -> Verdict, or None if unusable."""
        if not isinstance(data, dict) or "human_detected" not in data:
            return None
        return Verdict(bool(data["human_detected"]), _confidence(data), bool(data.get("pet_detected", False)),
                       str(data.get("description", "")), model)


# --------------------------------------------------------------------------- camera check (alarm going off)

ROOM_CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "human_detected": {"type": "boolean", "description": "True if a human is visible in the latest image"},
        "human_confidence": {"type": "number", "minimum": 0, "maximum": 1,
                             "description": "Confidence that a human is visible in the latest image, from 0 "
                                            "(certainly not) to 1 (certainly)"},
        "pet_detected": {"type": "boolean", "description": "True if a pet (cat, dog…) is visible in the latest image"},
        "burglary_signs": {"type": "boolean",
                           "description": "True if the images show signs of a burglary in progress"},
        "changes": {"type": "string",
                    "description": "What changed between the two images (empty if nothing, or one image only)"},
        "description": {"type": "string", "description": "Short description of the latest image: people, what "
                                                         "they do, anything unusual"},
    },
    "required": ["human_detected", "human_confidence", "pet_detected", "burglary_signs", "changes", "description"],
    "additionalProperties": False,
}


ALARM_GOING_OFF = "whose alarm is going off"
GARDEN_WATCH = "whose alarm is armed; someone was just seen in the garden"


def _res(hd: Optional[bool]) -> str:
    return "" if hd is None else " (high resolution)" if hd else " (low resolution)"


def room_check_prompt(room: str, gap: Optional[float], before_alarm: bool = False, garden: bool = False,
                      situation: str = ALARM_GOING_OFF, note: str = "", hd: tuple = (),
                      template: str = DEFAULT_CAMERA_CHECK_PROMPT, garden_note: str = DEFAULT_GARDEN_NOTE,
                      household: str = "") -> str:
    """Prompt of one camera's check (alarm going off, or garden watch): the previous image (if any,
    taken `gap` seconds before) then the latest one. `hd`: per image, high resolution or not (each
    image's resolution is then said; when they differ, that it is not a change). `template`:
    prompts.camera_check; `garden_note` is said for the garden zone's camera."""
    if gap is None:
        latest = hd[-1] if hd else None
        images = (f"You are given one image, the latest{_res(latest)}. There is no earlier image to compare "
                  "with: report burglary_signs only if this image itself clearly shows one (mess, broken "
                  "objects, forced door).")
    else:
        first, latest = (hd[0], hd[-1]) if len(hd) >= 2 else (None, None)
        when = f"about {_duration(gap)} earlier" + (", before the alarm went off" if before_alarm else "")
        images = (f"You are given two images from this camera: image 1{_res(first)} was taken {when}, image 2"
                  f"{_res(latest)} is the latest. Compare them.")
        if first is not None and first != latest:
            images += (" They don't have the same resolution: a difference in sharpness or detail between "
                       "them is not a change.")
    return template.format(
        camera=room, situation=situation, note=f" About this camera: {note}" if note else "", images=images,
        garden_note=f" {garden_note.strip()}" if garden and garden_note.strip() else "",
        household=household_part(household))


def _duration(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s} seconds" if s < 120 else f"{round(s / 60)} minutes"


@dataclass(frozen=True)
class RoomCheck:
    """One camera's check answer."""
    human: bool = False
    confidence: float = 0.0
    burglary: bool = False
    changes: str = ""
    description: str = ""
    model: str = ""
    pet: bool = False

    @staticmethod
    def from_dict(data: Any, model: str) -> Optional["RoomCheck"]:
        """Gemini's JSON answer (ROOM_CHECK_SCHEMA) -> RoomCheck, or None if unusable."""
        if not isinstance(data, dict) or "human_detected" not in data:
            return None
        return RoomCheck(bool(data["human_detected"]), _confidence(data), bool(data.get("burglary_signs", False)),
                         str(data.get("changes") or ""), str(data.get("description") or ""), model,
                         bool(data.get("pet_detected", False)))
