"""The vigie.yaml settings the Vigie tools panel edits, and how to write them back.

Only settings that every use reads at the time it needs them: a change applies live (no restart), a timer
already running keeps its old length. Before adding one, check every reader takes it from the running Config
(`vigie.cfg` / `engine.cfg`, replaced at each save), not from a copy made at startup.
The file is edited line by line, so its comments and layout stay as they are."""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from typing import Any

__all__ = ["Setting", "EDITABLE", "set_yaml_values", "apply_settings", "settings_values", "check_settings", "available"]


@dataclass(frozen=True)
class Setting:
    section: str  # top-level vigie.yaml key (and Config attribute)
    key: str  # key inside it (and dataclass field)
    group: str  # heading on the panel
    label: str
    help: str
    lo: float
    hi: float
    unit: str = "s"
    step: float = 1  # 0.1: one decimal allowed, 0.05: two
    yaml: str = ""  # its key in vigie.yaml when it differs from the field (confirm_threshold -> confirm)
    needs: str = ""  # shown only with this feature configured: "garden", "whatsapp", "llm"

    @property
    def id(self) -> str:
        return f"{self.section}.{self.yaml or self.key}"

    @property
    def decimals(self) -> int:
        return 0 if self.step >= 1 else len(f"{self.step:g}".split(".")[1])


EDITABLE: tuple[Setting, ...] = (
    Setting("triggered", "sustain", "Alarm timing", "Sirens after the last human sign",
            "Away: the sirens go on while a person was seen, a door opened or a light was switched on in this "
            "window. Re-sent at the next sign.", 60, 3600),
    Setting("triggered", "message_every", "Alarm timing", "Intrusion message",
            "Away: the spoken intrusion message, repeated this often on every speaker.", 15, 600),
    Setting("summary", "first_after", "Summaries", "First summary",
            "After the trigger (the first camera checks have answered by then).", 5, 600),
    Setting("summary", "every", "Summaries", "Then every",
            "0: no summaries (a person is then notified again every 2 min per room).", 0, 3600),
    Setting("summary", "max_images", "Summaries", "Pictures per summary",
            "Those with a person first (up to 70 %), then the other cameras.", 1, 16, unit="pictures"),
    Setting("capture", "every", "Capture & snapshots", "Capture: an image every",
            "Per camera, all the time (one decimal). Applies at once.", 1, 60,
            step=0.1),
    Setting("capture", "hd_every", "Capture & snapshots", "Capture: an HD frame every",
            "Per camera: every (this / the image interval)-th image is an HD frame (~2.5 s), the others direct "
            "images. Applies at once.", 3, 600),
    Setting("alarm", "entry", "Alarm delays", "Entry countdown",
            "A main door while away, any contact at night: the time to disarm before the alarm goes off.", 0, 600),
    Setting("alarm", "trigger_time", "Alarm delays", "Alarm length",
            "How long the alarm stays triggered, then back to the armed mode.", 60, 3600),
    Setting("arming", "leave_after", "Alarm delays", "Auto-arm after leaving",
            "The last resident gone for this long: armed away.", 1, 3600),
    Setting("person_check", "confirm", "Person check", "Confidence to confirm a person",
            "The model's confidence from which a person is believed (0 to 1). Higher: fewer false alarms, "
            "and fewer real ones.", 0.05, 1, unit="", step=0.05, yaml="confirm_threshold", needs="llm"),
    Setting("person_check", "escalate", "Person check", "Confidence to double-check",
            "From this confidence the strong model looks again (0 to 1). Lower: more double checks.", 0, 1,
            unit="", step=0.05, yaml="escalate_threshold", needs="llm"),
    Setting("person_check", "lock", "Person check", "One check per zone every",
            "A detection sooner after the zone's last check only adds its pictures.", 1, 600, needs="llm"),
    Setting("garden", "warn_every", "Garden watch", "Warning repeated every",
            "\"Warning, the alarm is on\" on the garden speaker while someone is there.", 5, 300, needs="garden"),
    Setting("garden", "level2_after", "Garden watch", "Alarm sound after",
            "Still seen this long after the first sighting: the alarm sound in the garden. Shorter than the "
            "alarm.", 10, 1800, needs="garden"),
    Setting("garden", "alarm_after", "Garden watch", "Full alarm after",
            "Still seen this long after the first sighting: the full alarm.", 20, 3600, needs="garden"),
    Setting("garden", "end_after", "Garden watch", "Ends after nobody for",
            "The watch ends when nobody was seen for this long.", 30, 1800, needs="garden"),
    Setting("visitors", "idle", "Visits", "A visit ends after no activity for",
            "No door and no indoor person for this long: the visit ends, the house is armed again.", 300, 7200),
    Setting("visitors", "max", "Visits", "A visit lasts at most",
            "From its start, unless asked for longer. At least the line above.", 1800, 86400),
    Setting("tamper", "lost_after", "Tampering", "Camera or siren lost after",
            "Unreachable this long while armed: an alert (and a strong sign once the alarm goes off).", 10, 600),
    Setting("tamper", "internet_lost_after", "Tampering", "Internet lost after",
            "The internet ping down this long while armed: an alert.", 10, 600),
    Setting("whatsapp", "start_after", "WhatsApp", "Alert groups told after",
            "After the alarm goes off away: a mistake disarmed sooner never reaches the groups.", 1, 600,
            needs="whatsapp"),
)
_BY_ID = {s.id: s for s in EDITABLE}


def available(cfg: Any) -> tuple[Setting, ...]:
    """The editable settings of this house: those of a feature it doesn't use are left out."""
    on = {"garden": bool(cfg.garden.zone), "whatsapp": bool(cfg.whatsapp.enabled), "llm": bool(cfg.llm)}
    return tuple(s for s in EDITABLE if not s.needs or on[s.needs])


def check_settings(changes: dict[str, Any]) -> dict[str, Any]:
    """{id: value} from the panel -> validated numbers (int, or float with one decimal where the setting
    allows it). Raises ValueError (unknown id, not a number, out of range)."""
    out: dict[str, Any] = {}
    for sid, v in changes.items():
        s = _BY_ID.get(sid)
        if s is None:
            raise ValueError(f"{sid}: not an editable setting")
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"{sid}: expected a number")
        if s.step >= 1 and v != int(v):
            raise ValueError(f"{sid}: expected a whole number")
        v = round(float(v), s.decimals)
        if not s.lo <= v <= s.hi:
            raise ValueError(f"{sid}: between {s.lo} and {s.hi}")
        out[sid] = int(v) if v == int(v) else v
    return out


def settings_values(cfg: Any) -> dict[str, float]:
    """The running value of every editable setting, by id."""
    return {s.id: getattr(getattr(cfg, s.section), s.key) for s in EDITABLE}


def apply_settings(running: Any, parsed: Any) -> Any:
    """The running Config with the editable settings taken from `parsed` (the rewritten file), and
    nothing else: what else changed in the file needs a restart."""
    sections: dict[str, dict[str, Any]] = {}
    for s in EDITABLE:
        sections.setdefault(s.section, {})[s.key] = getattr(getattr(parsed, s.section), s.key)
    return dataclasses.replace(running, **{sec: dataclasses.replace(getattr(running, sec), **vals)
                                           for sec, vals in sections.items()})


_LINE = re.compile(r"^(?P<indent>[ \t]+)(?P<key>[A-Za-z_][\w-]*)(?P<colon>\s*:\s*)(?P<value>[^#\n]*?)(?P<rest>\s*(#.*)?)$")


def set_yaml_values(text: str, values: dict[str, Any]) -> str:
    """Set `section.key: value` for each {"section.key": value}, keeping comments and layout.

    The section is a top-level key (column 0); the key one of its direct children (the first child's
    indentation), matched as a whole name; its trailing comment is kept. A missing key is added at the
    top of its section; a missing section is added at the end of the file. A section written on one line
    (`arming: {…}`) raises ValueError."""
    lines = text.split("\n")
    for sid, value in values.items():
        section, key = sid.split(".", 1)
        start = next((i for i, ln in enumerate(lines) if re.match(rf"^{re.escape(section)}\s*:(\s|$)", ln)), None)
        if start is None:  # the section's defaults until now: it is added
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ["", f"{section}:", f"  {key}: {value}", ""]
            continue
        inline = re.sub(r"\s+#.*$", "", lines[start].split(":", 1)[1]).strip()
        if inline:  # `arming: {residents: [...]}`: one line, nowhere to put the key
            raise ValueError(f"`{section}:` is written on one line in vigie.yaml: write it with one key per line "
                             f"to edit {key} here")
        end, indent = len(lines), None
        for i in range(start + 1, len(lines)):
            ln = lines[i]
            if not ln.strip() or ln.lstrip().startswith("#"):
                continue
            if not ln[0].isspace():  # the next top-level key
                end = i
                break
            if indent is None:
                indent = ln[:len(ln) - len(ln.lstrip())]
        indent = indent or "  "
        for i in range(start + 1, end):
            m = _LINE.match(lines[i])
            if m and m["indent"] == indent and m["key"] == key:
                rest = m["rest"]
                if rest.strip() and len(str(value)) != len(m["value"]):  # keep the comment's column if there is room
                    pad = len(m["value"]) + (len(rest) - len(rest.lstrip())) - len(str(value))
                    rest = " " * max(1, pad) + rest.lstrip()
                lines[i] = f"{m['indent']}{m['key']}{m['colon']}{value}{rest}"
                break
        else:
            lines.insert(start + 1, f"{indent}{key}: {value}")
    return "\n".join(lines)
