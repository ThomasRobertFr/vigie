"""vigie.yaml -> Config, with every check done at startup.

Each section is a frozen dataclass whose fields say how vigie.yaml sets them: `_opt(default, reader)` (or
`field(metadata=_m(reader))` for a field without a default) declares the key, its default, how its value is
read and checked (`_n(...)`: the one way to read a number, with its bounds) and, when it differs from the
field's name, its yaml name. `_section` / `_read` read a mapping from these declarations: its keys are those
fields' (plus a parser's `extra` keys, the sub-mappings it reads itself), so any other key is an error.
Fields without a reader are built by the parsers (views of the zones, computed values). Checks across keys
or sections are in the parsers and in _validate()."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, fields, replace
from typing import Any, Callable, Optional, TypeVar, cast

from .clients import OPENAI_URL
from .const import ARMED_AWAY, ARMED_NIGHT, ARMED_VACATION, FULL_NIGHT, GARDEN_SPEAKER

# The alarm sound files shipped in the component (sounds/, served at SOUNDS_URL by panel.py): 5 min, 8 kHz mono
# (what a typical camera speaker gets).
SOUNDS_URL = "/vigie_static/sounds"
DEFAULT_CAMERA_SOUND = {"loud": f"{SOUNDS_URL}/alarm_loud.wav", "quiet": f"{SOUNDS_URL}/alarm_quiet.wav",
                        "length": 300}
from .prompts import (DEFAULT_CAMERA_CHECK_PROMPT, DEFAULT_GARDEN_NOTE, DEFAULT_PERSON_PROMPT,
                      DEFAULT_SUMMARY_PROMPT, LANGUAGES, PROMPT_FIELDS)
from .lang import DEFAULT_MESSAGES, tr
from .recordings import DEFAULT_FOLDERS, DEFAULT_TIME, FOLDER_DIRECTIVES, check_time_format
from .retention import Retention
from .vacation import Vacation, VacationError, parse_vacation


MAX_TIMELINE_HOURS = 48  # the camera history (HISTORY_SIZE events) rarely reaches further back


class ConfigError(ValueError):
    """Invalid vigie.yaml."""


# --------------------------------------------------------------------------- reading a value

_Reader = Callable[[Any, str], Any]  # (the file's value, "section.key") -> the field's value; None: its default

_DEC = "decimal"  # a _num kind: decimals allowed, a whole number stays an int (capture.every: 10 or 3.3)


def _num(value: Any, where: str, *, kind: Any = int, lo: Optional[float] = None, hi: Optional[float] = None,
         gt: Optional[float] = None) -> Any:
    """The one way to read a number. `kind`: int (a whole number), float, or _DEC. Bounds: lo <= v <= hi,
    v > gt. A boolean, a null or a non-finite value is never a number."""
    v: Any = None
    if not isinstance(value, bool):
        try:
            if kind is int:
                v = (int(value) if value.is_integer() else None) if isinstance(value, float) else int(value)
            else:
                v = float(value)
                v = v if math.isfinite(v) else None
        except (TypeError, ValueError, OverflowError):
            v = None
    if v is None:
        raise ConfigError(f"{where}: expected {'a whole number' if kind is int else 'a number'}, got {value!r}")
    if kind == _DEC and v == int(v):
        v = int(v)
    if (lo is not None and v < lo) or (hi is not None and v > hi) or (gt is not None and not v > gt):
        if lo is not None and hi is not None:
            rule = f"between {lo} and {hi}"
        else:
            rule = " and ".join(r for r in (gt is not None and f"> {gt}", lo is not None and f">= {lo}",
                                            hi is not None and f"<= {hi}") if r)
        raise ConfigError(f"{where}: must be {rule}, got {value!r}")
    return v


def _n(kind: Any = int, *, lo: Optional[float] = None, hi: Optional[float] = None,
       gt: Optional[float] = None) -> _Reader:
    """A number reader (_num), its bounds declared with the key."""
    return lambda v, where: _num(v, where, kind=kind, lo=lo, hi=hi, gt=gt)


def _m(read: _Reader, *, yaml: str = "", part: str = "", required: bool | str = False) -> dict:
    """A field's vigie.yaml metadata: its reader; `yaml` its key when not the field's name; `part` the
    sub-mapping it is in ("": the section itself); `required` a falsy or absent value is an error (a str:
    the error's text)."""
    return {"read": read, "yaml": yaml, "part": part, "required": required}


def _opt(default: Any, read: _Reader, *, yaml: str = "", part: str = "", required: bool | str = False) -> Any:
    """A field set by vigie.yaml, with its default (see _m)."""
    return field(default=default, metadata=_m(read, yaml=yaml, part=part, required=required))


def _text(v: Any, where: str) -> Optional[str]:
    return None if v is None or v == "" else str(v)


def _str(v: Any, where: str) -> str:
    """A text that may be empty but not null."""
    if v is None:
        raise ConfigError(f"{where}: expected a text, got None")
    return str(v)


def _flag(v: Any, where: str) -> bool:
    return bool(v)


def _raw(v: Any, where: str) -> Any:
    return v


def _items(v: Any, where: str) -> tuple:
    return tuple(v or ())


def _entity(value: Any, domain: str, where: str, required: bool = False) -> Optional[str]:
    if value in (None, ""):
        if required:
            raise ConfigError(f"{where}: missing")
        return None
    if not str(value).startswith(domain + "."):
        raise ConfigError(f"{where}: {value} is not a {domain}")
    return str(value)


def _ent(domain: str) -> _Reader:
    return lambda v, where: _entity(v, domain, where)


def _hhmm(v: Any, where: str) -> Optional[str]:
    if v is None:
        return None
    txt = str(v)
    parts = txt.split(":")
    if len(parts) < 2 or not all(p.isdigit() for p in parts[:2]) or not (0 <= int(parts[0]) < 24 and 0 <= int(parts[1]) < 60):
        raise ConfigError(f"{where}: expected HH:MM, got {v}")
    return f"{int(parts[0]):02d}:{int(parts[1]):02d}"


def _choice(*options: str) -> _Reader:
    def read(v: Any, where: str) -> str:
        if str(v) not in options:
            raise ConfigError(f"{where}: one of {', '.join(options)}, got {v!r}")
        return str(v)
    return read


def _maybe(read: _Reader) -> _Reader:
    """`read`, a null being no value (the default)."""
    return lambda v, where: None if v is None else read(v, where)


def _mapping(raw: Any, where: str, keys: Any) -> dict:
    """A vigie.yaml mapping (null: empty) whose keys are among `keys`: any other is a typo, an error."""
    if raw is None:
        return {}
    keys = list(keys)
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: expected a mapping of {', '.join(keys)}")
    unknown = sorted(set(map(str, raw)) - set(keys))
    if unknown:
        raise ConfigError(f"{where or 'vigie.yaml'}: unknown key(s) {', '.join(unknown)}")
    return raw


def _spec(of: Any, part: str = "") -> dict[str, tuple[str, _Reader, bool | str]]:
    """yaml key -> (field name, reader, required): a dataclass's fields with a reader in `part`, or a
    {key: reader} dict (a mapping without a dataclass, read into a dict)."""
    if isinstance(of, dict):
        return {k: (k, r, False) for k, r in of.items()}
    return {(f.metadata["yaml"] or f.name): (f.name, f.metadata["read"], f.metadata["required"])
            for f in fields(of) if "read" in f.metadata and f.metadata["part"] == part}


def _read(of: Any, raw: Any, where: str, *, part: str = "", extra: tuple = (),
          defaults: Optional[dict] = None) -> dict:
    """The values of a vigie.yaml mapping, by field name: those it sets, and `defaults` (computed ones) for
    those it doesn't; the others are left to the dataclass's defaults. `extra`: keys the caller reads."""
    spec = _spec(of, part)
    raw = _mapping(raw, where, [*spec, *extra])
    out = dict(defaults or {})
    for key, (name, read, required) in spec.items():
        if required and not raw.get(key):
            raise ConfigError(f"{where}.{key}: {required if isinstance(required, str) else 'missing'}")
        if key in raw:
            value = read(raw[key], f"{where}.{key}")
            if value is not None:
                out[name] = value
    return out


_T = TypeVar("_T")


def _section(cls: type[_T], raw: Any, where: str, *, extra: tuple = (), defaults: Optional[dict] = None,
             **given: Any) -> _T:
    """A section's dataclass from its mapping (_read); `given`: the fields the parser builds."""
    return cast(Any, cls)(**_read(cls, raw, where, extra=extra, defaults=defaults), **given)


# --------------------------------------------------------------------------- config


@dataclass(frozen=True)
class PrivacyCam:
    """A camera with a privacy mode: shutter closed while disarmed."""
    key: str
    switch: str = field(metadata=_m(_ent("switch"), required=True))
    preset_select: Optional[str] = _opt(None, _ent("select"))
    private_preset: Optional[str] = _opt(None, _raw)  # moved there when disarmed (before closing)
    normal_preset: str = _opt("Normal", _text)
    normal_when: str = _opt("armed", _choice("armed", "away"))  # "armed" (any armed mode) or "away" (away / vacation only)


@dataclass(frozen=True)
class Camera:
    """A zone's camera (`zones.<key>.camera`). Its key is the zone's; `night`, `check`, `summary` and `note`
    are the zone's settings, copied here for the code that works per camera."""
    key: str  # the zone's key in vigie.yaml (living_room, garden…)
    image: str = field(metadata=_m(_ent("camera"), required=True))  # camera entity used for still images (the fast "direct" one)
    night: str = "full"  # the zone's: at night full (alarm sound + checks), check (checks only), off (neither)
    ping: Optional[str] = _opt(None, _ent("binary_sensor"))  # binary_sensor of a ping on the camera (tampering)
    hd: Optional[str] = _opt(None, _ent("camera"))  # full-resolution camera entity (an RTSP session per frame): the HD frames
    capture: bool = _opt(True, _flag)  # snapshots to Drive from the countdown on (capture section)
    note: str = ""  # told to Gemini in the camera checks (what the camera sees, who is normal there)
    check: bool = True  # Gemini check while the alarm goes off (false: e.g. a camera that sees the street)
    summary: bool = True  # its pictures go to the incident summaries (false: e.g. a camera that sees the street)
    led: Optional[str] = _opt(None, _ent("switch"))  # switch of the camera's indicator LED: on while the alarm is pending or triggered
    privacy_switch: Optional[str] = _opt(None, _ent("switch"))  # shutter closed when on: no periodic snapshot (read only unless `privacy:`)
    recordings: Optional[str] = None  # folder of the camera's own uploads (`recordings.path`): shown as traces
    recordings_folders: str = DEFAULT_FOLDERS  # their day sub-folders (strftime; "": none)
    recordings_time: str = DEFAULT_TIME  # the start time in their file names (strftime)
    # camera.timeouts (s), tuned for cameras slow to open a stream (capture.py's docstring): a still image given up after
    # `direct` (before the camera integration's own fallback at 4 s opens a whole stream); an HD frame after `hd`, then
    # watched `hd_hold` more (its RTSP session isn't closed): no HD frame of that camera meanwhile.
    direct_timeout: float = _opt(3, _n(_DEC, gt=0), yaml="direct", part="timeouts")
    hd_timeout: float = _opt(8, _n(_DEC, gt=0), yaml="hd", part="timeouts")
    hd_hold: float = _opt(20, _n(_DEC, gt=0), part="timeouts")


@dataclass(frozen=True)
class Siren:
    """A siren with an entity of its own (a zone's `sirens`, but the speakers). Its availability is its
    liveness, like a camera's ping. `kind`:
    - "zigbee": a Zigbee siren driven through its Zigbee2MQTT entities in HA (the default names fit the NEO NAS-AB02B2): an
      on/off switch, a number for the duration, selects for the melody and the volume. By default
      `switch.<id>_alarm` and beside it `number.<id>_duration`, `select.<id>_melody`, `select.<id>_volume`;
      another siren names them (`{entity, duration, melody, volume}`). Its availability is its liveness.
    - "siren": an entity of HA's siren domain (`siren.turn_on` with tone, volume_level, duration)."""
    key: str  # the zone's key, then <zone>_2, <zone>_3… (entity names, journal, panel)
    entity: str  # switch.<id>_alarm, siren.*
    zone: str = ""  # the zone it is in
    kind: str = "zigbee"
    entities: tuple = ()  # zigbee: (duration, melody, volume) entities named in vigie.yaml; () = the default names

    def _sibling(self, domain: str, suffix: str, i: int) -> str:
        if self.entities:
            return self.entities[i]
        return f"{domain}.{self.entity.split('.', 1)[1].removesuffix('_alarm')}_{suffix}"

    @property
    def duration(self) -> str:
        return self._sibling("number", "duration", 0)

    @property
    def melody(self) -> str:
        return self._sibling("select", "melody", 1)

    @property
    def volume(self) -> str:
        return self._sibling("select", "volume", 2)


_VOLUME = _n(float, lo=0, hi=1)  # a media player's volume


@dataclass(frozen=True)
class Speaker:
    key: str  # its zone (GARDEN_SPEAKER for the garden warning)
    entity: str = field(metadata=_m(_ent("media_player"), required=True))
    volume: float = _opt(0.5, _VOLUME)  # volume set before a message


SIREN_SPEAKER_DOMAIN = "media_player"  # a siren of this domain plays the alarm sound file
SIREN_ZIGBEE_DOMAIN = "switch"  # switch.<id>_alarm: a Zigbee2MQTT siren
SIREN_HA_DOMAIN = "siren"  # HA's siren domain


@dataclass(frozen=True)
class Sound:
    """One purpose of `sounds` (alarm, chime): how each kind of siren makes it. None: that kind doesn't."""
    zigbee: Optional[dict] = None  # {melody, volume (low/medium/high), duration}
    speaker: Optional[dict] = None  # {loud, quiet: files' URLs, length: s}
    siren: Optional[dict] = None  # siren.turn_on data: {tone, volume_level 0-1, duration}, each optional


@dataclass(frozen=True)
class Sounds:
    """sounds: the alarm (every siren, while the alarm goes off) and the entry chime (the entry zone's)."""
    alarm: Sound = field(default_factory=lambda: Sound(zigbee={"melody": 11, "volume": "high", "duration": 300},
                                                       speaker=dict(DEFAULT_CAMERA_SOUND), siren={}))
    chime: Sound = field(default_factory=lambda: Sound(zigbee={"melody": 1, "volume": "low", "duration": 1}))


SENSOR_KINDS = ("person", "motion")
SENSOR_CHECKS = ("", "llm", "trust", "record")  # a zone sensor's `check` (Sensor)


def _sensor_check(v: Any, where: str) -> str:
    chk = "llm" if v is True else "" if v in (False, None) else str(v)
    if chk not in SENSOR_CHECKS:
        raise ConfigError(f"{where}: true (llm), trust, record or false, got {v!r}")
    return chk


@dataclass(frozen=True)
class Sensor:
    """A presence sensor of a zone (`zones.<key>.sensors`): a camera's own person or motion detection, a PIR…
    Every one is a trace on the zone's timeline (a key point when it turns on). With `check`, turning on
    also starts the person check of the zone's camera while armed away (the garden: at night too); while the
    alarm goes off, a person sensor is trusted (presence, human sign) and a motion sensor gets a check.
    `check` (SENSOR_CHECKS): "" none; "llm" its pictures go to the vision model, a confirmed person alarms;
    "trust" the detection itself alarms (no LLM); "record" pictures and a notification, never an alarm."""
    entity: str = field(metadata=_m(_ent("binary_sensor"), required=True))
    zone: str
    kind: str = _opt("motion", _choice(*SENSOR_KINDS))  # person or motion
    check: str = _opt("", _sensor_check)
    stuck_reload: bool = _opt(False, _flag)  # still on after person_check.stuck_reset_after: reload its integration


def _zone_night(v: Any, where: str) -> str:
    night = {False: "off", True: "full"}.get(v, v) if isinstance(v, bool) else v  # YAML: off = false
    return _choice("full", "check", "off")(night, where)


def _zone_name(v: Any, where: str) -> str:
    if not isinstance(v, str) or not v.strip():
        raise ConfigError(f"{where}: a non-empty text")
    return v.strip()


def _zone_icon(v: Any, where: str) -> str:
    icon = v or ""
    if not isinstance(icon, str) or not re.fullmatch(r"(mdi:)?[a-z0-9-]*", icon):
        raise ConfigError(f"{where}: a Material Design icon name, e.g. sofa or mdi:sofa")
    return icon.removeprefix("mdi:")


@dataclass(frozen=True)
class Zone:
    """A part of the house and what is attached to it (`zones.<key>`): at most one camera, its contacts,
    its sirens (Zigbee ones and speakers playing the alarm sound) and its speakers (spoken messages)."""
    key: str
    area: str = field(metadata=_m(_text))  # the HA area whose lights belong here (default: the key)
    name: str = _opt("", _zone_name)  # shown in the panel and the incident reports (default: the key, capitalized)
    icon: str = _opt("", _zone_icon)  # its Material Design icon in the panel, without "mdi:" ("": the panel's default)
    camera: Optional[Camera] = None
    contacts: tuple = ()  # contact entities, in file order
    sirens: tuple = ()  # keys of its sirens with an entity of their own, zigbee or siren.* (Config.sirens)
    sound_speakers: tuple = ()  # media_player entities among its sirens: the alarm sound file
    speakers: tuple = ()  # Speaker: spoken messages
    sensors: tuple = ()  # Sensor: presence sensors (traces; with check: the camera's person check)
    night: str = _opt("full", _zone_night)  # full (sound + checks), check (checks only), off (neither: someone sleeps here)
    check: bool = _opt(True, _flag)
    summary: bool = _opt(True, _flag)
    note: str = _opt("", lambda v, where: str(v or "").strip())


@dataclass(frozen=True)
class EntryWarning:
    """One of `entry.warnings`: `message` said in the entry zone (with its chime) `before` s before the end of an
    away countdown. Its key in `messages` (the Tests tab, the pre-generated TTS) is entry_warning_<n>, n from 1."""
    before: int
    message: str


ENTRY_WARNING_PREFIX = "entry_warning_"
_OLD_ENTRY_KEYS = ("warning_before", "minute_warning_before")


def _entry_warnings(v: Any, where: str) -> tuple:
    """entry.warnings: [{before: s, message: text}], each `before` once; kept latest-first (largest before)."""
    if not isinstance(v, list):
        raise ConfigError(f"{where}: a list of {{before: seconds, message: text}} ([] for none)")
    out = []
    for i, w in enumerate(v):
        ww = f"{where}[{i}]"
        w = _mapping(w, ww, ("before", "message"))
        before = _num(w.get("before"), f"{ww}.before", lo=1, hi=3600)
        message = str(w.get("message") or "").strip()
        if not message:
            raise ConfigError(f"{ww}.message: the text to say")
        out.append(EntryWarning(int(before), message))
    if len({w.before for w in out}) != len(out):
        raise ConfigError(f"{where}: two warnings with the same `before`")
    return tuple(sorted(out, key=lambda w: -w.before))


@dataclass(frozen=True)
class Entry:
    """entry: the countdown courtesy (main doors)."""
    zone: str = _opt("", _text, required=True)  # its speakers say the courtesy messages, its sirens chime (sounds.chime)
    # EntryWarning, largest `before` first; None (absent) until _parse puts the defaults (60 s and 30 s, the
    # language's last60 and last30 messages); () = no warning
    warnings: Optional[tuple] = _opt(None, _entry_warnings)


@dataclass(frozen=True)
class Tts:
    entity: str = _opt("", _ent("tts"), required=True)  # tts.* entity
    options: dict = field(default_factory=dict, metadata=_m(lambda v, where: dict(v or {})))
    timeout: float = _opt(10.0, _n(float, gt=0))  # s: a message the engine hasn't said by then is given up (journal: the log)


def _backoff(v: Any, where: str) -> Optional[tuple]:
    """triggered.check_backoff: seconds between camera check rounds after the last person seen, rising."""
    if v is None:
        return None
    if not isinstance(v, (list, tuple)) or not v:
        raise ConfigError(f"{where}: a list of seconds, e.g. [10, 15, 30, 60, 90, 120]")
    out = tuple(_num(x, f"{where}[{i}]", kind=_DEC, lo=5, hi=600) for i, x in enumerate(v))  # a check takes ~10-20 s
    if any(b < a for a, b in zip(out, out[1:])):
        raise ConfigError(f"{where}: never shorter than the one before, got {list(out)}")
    return out


@dataclass(frozen=True)
class Triggered:
    """triggered: the alarm going off (its sounds: `sounds.alarm`)."""
    sustain: int = _opt(300, _n(lo=1))  # seconds of sirens after the last human sign (away)
    strong_sustain: int = _opt(600, _n(lo=1))  # after a strong sign (tampering)
    # Gemini check of every camera: the n-th round after the last person seen waits check_backoff[n] s (the
    # last value from then on); a person seen starts it again from the first.
    check_backoff: tuple = _opt((10, 15, 30, 60, 90, 120), _backoff)
    message_every: int = _opt(45, _n(lo=1))
    # re-send "on" before the device duration ends; its default (the parser's) is the alarm's
    # sounds.alarm.zigbee.duration - 60, at least 30
    siren_refresh: int = _opt(240, _n(lo=1))


@dataclass(frozen=True)
class Night:
    """night: night mode (armed_night)."""
    at: Optional[str] = _opt(None, _hhmm)  # "HH:MM", arm night if the person is home and the alarm disarmed
    wake_at: Optional[str] = _opt(None, _hhmm)  # "HH:MM", disarm night mode
    zone: str = _opt("", _text, required=True)  # its speakers say the night messages (the sirens: zones with night: full)
    sirens_for: int = _opt(180, _n(lo=1))  # fixed duration at night (no sustain)


@dataclass(frozen=True)
class Vision:
    """The vision model, from vigie.yaml's `gemini:` or `openai:` section (one at most)."""
    provider: str = ""  # "gemini", "openai" (any OpenAI-compatible API); "": none (Config.llm false)
    api_key: str = ""  # may be empty for a local OpenAI-compatible server
    url: str = ""  # openai: the API's base URL (…/v1)
    fast: tuple = ()  # first opinion of the person check, tried in order
    strong: tuple = ()  # alarm checks, garden watch, double checks, summaries, tried in order


@dataclass(frozen=True)
class Drive:
    credentials: str = _opt("", _str)  # OAuth file (client_id, client_secret, refresh_token)
    folder: str = _opt("", _str)  # Drive folder id; one sub-folder per incident / per day
    backfill: int = _opt(1800, _n(lo=0))  # s: an incident starts -> the local images and clips of this long before go to its folder (0: off)
    cleanup: bool = _opt(False, _flag)  # daily: Vigie's old sub-folders to Drive's bin (retention.keep for incidents, thin_until for the rest)
    cleanup_at: str = _opt("04:10", _hhmm)  # "HH:MM", when


def _media_root(v: Any, where: str) -> Optional[str]:
    if not v:
        return None
    root = str(v).rstrip("/")
    parts = root.split("/")
    # /media/<something>: never /media itself (the purge would reach every other media file)
    if not root.startswith("/media/") or len(parts) < 3 or not all(parts[1:]) or ".." in parts:
        raise ConfigError(f"{where}: a folder of Vigie's own under /media (/media/<folder>), got {root!r}")
    return root


@dataclass(frozen=True)
class Storage:
    """storage: where Vigie keeps its pictures. `root` is Vigie's alone: everything under it is purged
    (retention). Under HA's /media, so the companion app shows the pictures (media-source URLs)."""
    root: str = _opt("/media/cameras", _media_root)

    @property
    def capture(self) -> str:
        return f"{self.root}/capture"  # the capture's images (core/capstore.py)

    @property
    def tmp(self) -> str:
        return f"{self.root}/tmp"  # the backfill's archives while they upload (deleted after)

    @property
    def tests(self) -> str:
        return f"{self.root}/tests"  # the daily Drive test file


@dataclass(frozen=True)
class Garden:
    zone: str = _opt("", _text, required=True)  # the garden zone; no garden section: "", no garden watch
    trigger: Optional[str] = _opt(None, _raw)  # binary_sensor on when a person is confirmed in the garden
    light: Optional[str] = _opt(None, _ent("light"))
    check_every: int = _opt(30, _n(lo=1))
    level2_after: int = _opt(120, _n(lo=1))
    alarm_after: int = _opt(240, _n(lo=1))
    end_after: int = _opt(120, _n(lo=1))  # watch ends after this long without anyone seen
    # s of alarm sound on the garden speaker at first sight; None (or 0, false): none then
    siren_short: Optional[int] = _opt(None, lambda v, where: _num(v, where, lo=1) if v else None)
    siren_long: int = _opt(120, _n(lo=1))  # s of alarm sound when still there after level2_after
    speakers: tuple = ()  # Speaker: the garden zone's speaker sirens, at garden.warning_volume: the warning message
    warn_every: int = _opt(15, _n(lo=1))  # s between two warning messages while someone is there
    spots: Optional[str] = _opt(None, _ent("light"))  # a light inside turned on at first sight when armed away (someone's home)
    spots_name: str = _opt("", _text)  # how the notification names it ("": the catalogue's "indoor spots")


@dataclass(frozen=True)
class Tamper:
    lost_after: int = _opt(60, _n(lo=1))  # seconds without ping before a camera counts as lost
    internet_ping: Optional[str] = _opt(None, _ent("binary_sensor"))
    internet_lost_after: int = _opt(60, _n(lo=1))


@dataclass(frozen=True)
class Lights:
    exclude: tuple = _opt((), _items)  # light entities / *suffixes never treated as "switched on by hand"
    ignore_parents: tuple = _opt((), _items, yaml="ignore_automations")  # automations whose light changes are legitimate


@dataclass(frozen=True)
class PersonCheck:
    frames: int = _opt(4, _n(lo=1, hi=6))
    lock: int = _opt(45, _n(lo=1))  # one LLM check per room at a time
    trusted_notify_every: int = _opt(120, _n(lo=0))
    confirm: float = _opt(0.5, _n(float, lo=0, hi=1), yaml="confirm_threshold")  # confidence needed to confirm a human
    escalate: float = _opt(0.3, _n(float, lo=0, hi=1), yaml="escalate_threshold")  # confidence from which Gemini 4 double-checks
    stuck_after: int = _opt(60, _n(lo=1), yaml="stuck_reset_after")  # reload the camera integration when detection stays on this long


def _template(key: str) -> _Reader:
    """A prompt: text whose placeholders are its own (PROMPT_FIELDS); household: any text."""
    def read(v: Any, where: str) -> Optional[str]:
        if v is None:
            return None
        if not isinstance(v, str) or (key in PROMPT_FIELDS and not v.strip()):
            raise ConfigError(f"{where}: a non-empty text")
        if key in PROMPT_FIELDS:
            names = PROMPT_FIELDS[key]
            try:
                v.format(**dict.fromkeys(names, ""))
            except (KeyError, IndexError, ValueError) as err:
                raise ConfigError(f"{where}: bad placeholder ({err!r}); available: "
                                  f"{', '.join('{' + f + '}' for f in sorted(names))} (a literal brace: {{{{ }}}})") from None
        return v
    return read


@dataclass(frozen=True)
class Prompts:
    """prompts: Gemini's prompts (templates, core/prompts.py) and what the house tells it."""
    person: str = _opt(DEFAULT_PERSON_PROMPT, _template("person"))  # the person check; {frames}, {household}
    camera_check: str = _opt(DEFAULT_CAMERA_CHECK_PROMPT, _template("camera_check"))  # a camera's check while the alarm goes off / garden watch
    summary: str = _opt(DEFAULT_SUMMARY_PROMPT, _template("summary"))  # the incident summary
    garden_note: str = _opt(DEFAULT_GARDEN_NOTE, _template("garden_note"))  # said in the garden zone camera's checks ({garden_note})
    household: str = _opt("", _template("household"))  # who lives here, who may come in, pets ({household})


@dataclass(frozen=True)
class Capture:
    """Images of every camera all the time (no video: the cheap cameras can't take it); uploaded to Drive
    only during an incident (from the countdown on)."""
    rooms: tuple = ()  # cameras with capture: true, in vigie.yaml order
    # The defaults write ~50 MB an hour per camera (~1.2 GB a day, before the purge). Faster (e.g. 3.3 / 10) gives the
    # incident more pictures; hd_every stays under 25 s so that a camera check gets a recent HD frame.
    every: float = _opt(10, _n(_DEC, gt=0))  # s between two images of one camera
    hd_every: float = _opt(20, _n(_DEC, gt=0))  # s between two HD frames of one camera: every (hd_every / every)-th image is HD


@dataclass(frozen=True)
class SummaryCfg:
    """summary: the incident summary by Gemini, from the countdown on."""
    every: int = _opt(120, _n(lo=0))  # s; 0 = off
    max_images: int = _opt(10, _n(lo=1, hi=16))
    first_after: int = _opt(30, _n(lo=1))  # s after the trigger: the first one, once the first camera checks have answered


EXIT_KEYS = {"away": ARMED_AWAY, "night": ARMED_NIGHT, "vacation": ARMED_VACATION}  # alarm.exit's keys


def _code_visitor(v: Any, where: str) -> Optional[int]:
    """A code's `visitor`: absent or false (a resident's), true (a visit while there is activity) or the s it
    lasts at least."""
    if v is None or v is False:
        return None
    if v is True:
        return 0
    return _num(v, where, lo=60, hi=86400)


@dataclass(frozen=True)
class AlarmCode:
    """An alarm code (alarm.codes). `name`: what the journal and `changed_by` show. The `google` one has no
    `code` here: it is Google Assistant's PIN (`google_assistant.pin_secret`), changed live from the panel, and it only
    works through the Google entity (visitor mode), never at the keypad. `visitor`: a visitor's code (None: a
    resident's): at the keypad it starts a visit instead of disarming (core/visit.py), for at least that many s
    (0: as long as there is activity), and ends it when arming; it never disarms."""
    name: str = field(metadata=_m(lambda v, where: str(v or "").strip()))
    code: str = _opt("", lambda v, where: "" if v is None else str(v))
    google: bool = _opt(False, _flag)
    visitor: Optional[int] = _opt(None, _code_visitor)


_CODE_RE = re.compile(r"\d{4,8}")


def _exit(v: Any, where: str) -> dict:
    """alarm.exit: {away, night, vacation} -> seconds, by armed state; each defaults to AlarmCore's."""
    ex = _mapping(v, where, EXIT_KEYS)
    d = AlarmCore().exit
    return {state: _num(ex[key], f"{where}.{key}", lo=0, hi=600) if key in ex else d[state]
            for key, state in EXIT_KEYS.items()}


def _codes(v: Any, where: str) -> tuple:
    """alarm.codes: [{name, code}] and at most one {name, google: true}."""
    if not isinstance(v, list):
        raise ConfigError(f"{where}: a list of {{name, code}} (and at most one {{name, google: true}})")
    codes, names = [], set()
    for i, c in enumerate(v):
        cw = f"{where}[{i}]"
        if not isinstance(c, dict):
            raise ConfigError(f"{cw}: a mapping {{name, code}}")
        vals = _read(AlarmCode, c, cw)
        name = vals.pop("name", "")
        if not name or name in names:
            raise ConfigError(f"{cw}: a name, different from the other codes'")
        names.add(name)
        code = AlarmCode(name=name, **vals)
        if code.google and code.code:
            raise ConfigError(f"{cw}: the google code is google_assistant.pin_secret's (set in the panel): no `code` here")
        if not code.google and not _CODE_RE.fullmatch(code.code):
            raise ConfigError(f"{cw}: `code` must be 4 to 8 digits (quote it in secrets.yaml)")
        if code.google and code.visitor is not None:
            raise ConfigError(f"{cw}: the google code always starts a visit: no `visitor` here")
        codes.append(code)
    return tuple(codes)


@dataclass(frozen=True)
class AlarmCore:
    """alarm: Vigie is the alarm (engine.arm / disarm / trigger; alarm_control_panel.vigie). Durations in s."""
    exit: dict = field(default_factory=lambda: {ARMED_AWAY: 90, ARMED_NIGHT: 0, ARMED_VACATION: 90},
                       metadata=_m(_exit))
    entry: int = _opt(120, _n(lo=0, hi=600))
    trigger_time: int = _opt(1800, _n(lo=60, hi=3600))  # then back to the armed mode
    codes: tuple = _opt((), _codes)  # AlarmCode

    def keypad_codes(self) -> tuple:
        return tuple(c for c in self.codes if not c.google)

    def google_code(self) -> Optional[AlarmCode]:
        return next((c for c in self.codes if c.google), None)


PRESENCE_DOMAINS = ("person", "device_tracker", "binary_sensor")


def _presence_entity(value: Any, where: str) -> str:
    ent = str(value or "")
    if ent.split(".", 1)[0] not in PRESENCE_DOMAINS or "." not in ent:
        raise ConfigError(f"{where}: {value!r} is not a person, device_tracker or binary_sensor")
    return ent


def _residents(v: Any, where: str) -> tuple:
    if not isinstance(v, list):
        raise ConfigError(f"{where}: expected a list of entities")
    out = tuple(_presence_entity(e, where) for e in v)
    if len(set(out)) != len(out):
        raise ConfigError(f"{where}: listed twice")
    return out


@dataclass(frozen=True)
class Arming:
    """arming: who lives here. The house is home while any resident is home; when the last one leaves, armed
    away after `leave_after` s; the first one back disarms."""
    residents: tuple[str, ...] = _opt((), _residents)  # person.* / device_tracker.* (home) or binary_sensor.* (on)
    leave_after: int = _opt(60, _n(lo=1))


def _devices(v: Any, where: str) -> dict:
    devices = v or {}
    if not isinstance(devices, dict):
        raise ConfigError(f"{where}: expected a mapping entity_id -> label")
    return {_presence_entity(e, where): str(label or e) for e, label in devices.items()}


@dataclass(frozen=True)
class Visitors:
    """visitors: devices (phones on the Wi-Fi) whose presence turns visitor mode on while the alarm is on."""
    devices: dict[str, str] = field(default_factory=dict, metadata=_m(_devices))  # entity -> label
    off_after: int = _opt(900, _n(lo=0))  # s with none of them present: visitor mode (if they turned it on) ends
    card: bool = _opt(False, _flag)  # the visitor card's event (vigie_nfc_visitor) starts a visit
    idle: int = _opt(1200, _n(lo=300, hi=7200))  # s: a visit ends this long after its last activity (a door, an indoor person), or later if asked
    max: int = _opt(14400, _n(lo=1800, hi=86400))  # s: the latest it ends, unless asked for longer (core/visit.py); at least idle


@dataclass(frozen=True)
class EntranceLight:
    """entrance_light: a main door opens after dark while the alarm is on (or was just disarmed)."""
    light: Optional[str] = _opt(None, _ent("light"))  # light turned on; None: the feature is off
    after_disarm: int = _opt(600, _n(lo=1))  # s after a disarm during which the door still counts
    sun: str = _opt("sun.sun", _ent("sun"))  # its elevation attribute tells when it is dark
    # sun elevation (°) under which it counts as dark (5: about 30 min before sunset in winter)
    dark_below: float = _opt(5.0, _n(float, lo=-18, hi=30))

    def is_dark(self, state: Optional[str], elevation: Any) -> Optional[bool]:
        """Dark from the sun entity: its elevation under `dark_below`, else (no elevation) below the
        horizon. None: the sun entity has no usable state (keep the last answer)."""
        try:
            return float(elevation) < self.dark_below
        except (TypeError, ValueError):
            pass
        if state in ("above_horizon", "below_horizon"):
            return state == "below_horizon"
        return None


def _targets(v: Any, where: str) -> tuple:
    targets = v if isinstance(v, list) else [v]
    for t in targets:
        if not re.fullmatch(r"(notify|script)\.[a-z0-9_]+", str(t)):
            raise ConfigError(f"{where}: {t!r} is not a notify.* or script.* action")
    if len(set(map(str, targets))) != len(targets):
        raise ConfigError(f"{where}: listed twice")
    return tuple(map(str, targets))


@dataclass(frozen=True)
class NotifyTargets:
    """notify: who gets the phone notifications. Each one is sent to every target with the Companion
    app's data for Android and iOS (core/notify.py)."""
    # notify.* actions (notify.mobile_app_<phone>) or script.* (given title, message, data)
    targets: tuple = _opt((), _targets, required="at least one notify.mobile_app_<phone> (or a script.*)")
    critical: bool = _opt(False, _flag)  # iOS: alarm-level notifications are critical alerts (ring through silent mode)


def _action(v: Any, where: str) -> str:
    action = str(v or "")
    if action and not re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", action):
        raise ConfigError(f"{where}: an action (domain.name), got {action!r}")
    return action


@dataclass(frozen=True)
class Panel:
    """The sidebar panel's display settings (nothing the engine uses)."""
    timeline_hours: float = _opt(3.0, _n(float, gt=0, hi=MAX_TIMELINE_HOURS))  # width of each camera's event timeline (also selectable in the panel)
    on_save: str = _opt("", _action)  # an action called with {message} after the panel saved vigie.yaml (e.g. a git commit); "": none


def _waha_url(v: Any, where: str) -> str:
    url = str(v).rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise ConfigError(f"{where}: http(s)://host:port of WAHA")
    return url


def _chats(suffixes: tuple, what: str) -> _Reader:
    """One chat id or a list of them -> a tuple of ids (empty entries dropped)."""
    def read(v: Any, where: str) -> tuple:
        items = v if isinstance(v, (list, tuple)) else [v]
        out = tuple(str(c).strip() for c in items if c and str(c).strip())
        for c in out:
            if not c.endswith(suffixes):
                raise ConfigError(f"{where}: {c!r} is not {what}")
        if len(set(out)) != len(out):
            raise ConfigError(f"{where}: listed twice")
        return out
    return read


def _test_chat(v: Any, where: str) -> str:
    test = str(v or "")
    if test and not test.endswith(("@g.us", "@c.us")):
        raise ConfigError(f"{where}: the owner's own chat (…@c.us or …@g.us)")
    return test


@dataclass(frozen=True)
class WhatsApp:
    """whatsapp: the alert groups and the visitor chats, through a WAHA bridge (vigie docs/whatsapp.md).
    Being in a chat is the permission: anyone there may send that chat's commands. Absent (no url): off."""
    url: str = _opt("", _waha_url, required=True)  # WAHA's base URL, e.g. http://<add-on hostname>:3000
    api_key: str = _opt("", _text, required=True)  # WAHA's X-Api-Key
    session: str = _opt("default", _text)
    webhook_id: str = _opt("", _text, required=True)  # HA webhook WAHA posts the messages to (local only)
    hmac_key: str = _opt("", _text, required=True)  # WAHA signs every webhook with it (X-Webhook-Hmac, sha512)
    # groups told of an alarm going off while away (…@g.us): family, friends, neighbours…
    alert_chats: tuple = _opt((), _chats(("@g.us",), "a group id (…@g.us)"))
    # chats that turn visitor mode on and off (…@g.us or …@c.us): pet sitter, guests…
    visitor_chats: tuple = _opt((), _chats(("@g.us", "@c.us"), "a chat id (…@g.us or …@c.us)"))
    test_chat: str = _opt("", _test_chat)  # the user's own chat with Vigie: every command, and what the alert groups
    # would have got while the sounds are off or while there is no alert group
    home: str = _opt("", _text)  # "L'alarme de <home> s'est déclenchée"; "": the catalogue's whatsapp.default_home
    start_after: int = _opt(30, _n(lo=1))  # s after the alarm goes off: the alert groups are told (a mistake can be disarmed first)
    summary_collages: int = _opt(2, _n(lo=0, hi=5))  # after the key picture: mosaics of 4 pictures (one column) with each summary (0: the key picture alone)
    visit_minutes: int = _opt(180, _n(lo=5))  # "visite" without a duration
    visit_max_minutes: int = _opt(1440, _n(lo=5))  # at least visit_minutes

    @property
    def enabled(self) -> bool:
        return bool(self.url)


def normalize_phone(value: Any) -> str:
    """'+33 6 12 34 56 78' -> '33612345678'; 'lid:123' kept as is."""
    txt = str(value).strip()
    if txt.startswith("lid:"):
        return txt
    digits = "".join(ch for ch in txt if ch.isdigit())
    return digits[2:] if digits.startswith("00") else digits  # 0033… = +33…


@dataclass(frozen=True)
class Config:
    """vigie.yaml, one sub-object per section (same names as in the file). `zones` is the house; `cameras`,
    `sirens`, `speakers`, the contacts, `privacy` and `capture.rooms` are views of it, built at parsing."""
    main_doors: dict[str, str]  # entity -> label (contacts with main: true, every zone)
    other_contacts: dict[str, str]  # entity -> label
    sirens: dict[str, Siren]  # the sirens with an entity of their own (zigbee, siren.*), every zone, by key
    speakers: dict[str, tuple]  # zone -> its Speakers (zones with speakers only)
    zones: dict[str, Zone] = field(default_factory=dict)
    notify: NotifyTargets = field(default_factory=NotifyTargets)  # phone notifications (required)
    messages: dict[str, str] = field(default_factory=dict)
    cameras: dict[str, Camera] = field(default_factory=dict)  # the zones with a camera, by zone key
    blinds: Optional[str] = None
    google_pin_secret: str = ""  # google_assistant.pin_secret: the secrets.yaml key of its PIN; "": no Google entity
    privacy: tuple = ()  # PrivacyCam
    entry: Entry = field(default_factory=Entry)
    tts: Tts = field(default_factory=Tts)
    triggered: Triggered = field(default_factory=Triggered)
    night: Night = field(default_factory=Night)
    vision: Vision = field(default_factory=Vision)
    drive: Drive = field(default_factory=Drive)
    garden: Garden = field(default_factory=Garden)
    tamper: Tamper = field(default_factory=Tamper)
    lights: Lights = field(default_factory=Lights)
    contact_rooms: dict[str, str] = field(default_factory=dict)  # contact entity -> its zone
    person_check: PersonCheck = field(default_factory=PersonCheck)
    capture: Capture = field(default_factory=Capture)
    arming: Arming = field(default_factory=Arming)
    visitors: Visitors = field(default_factory=Visitors)
    panel: Panel = field(default_factory=Panel)
    entrance_light: EntranceLight = field(default_factory=EntranceLight)
    retention: Retention = field(default_factory=Retention)
    summary: SummaryCfg = field(default_factory=SummaryCfg)
    whatsapp: WhatsApp = field(default_factory=WhatsApp)
    sounds: Sounds = field(default_factory=Sounds)
    prompts: Prompts = field(default_factory=Prompts)
    storage: Storage = field(default_factory=Storage)
    language: str = "en"  # the messages' and notifications' language (LANGUAGES), and the summary's
    vacation: Vacation = field(default_factory=Vacation)  # presence simulation while away (core/vacation.py)
    alarm: AlarmCore = field(default_factory=AlarmCore)  # Vigie as the alarm: delays and codes

    @property
    def language_name(self) -> str:
        """The language's English name, as the prompts say it (French)."""
        return LANGUAGES[self.language]

    def label(self, entity: str) -> str:
        return self.main_doors.get(entity) or self.other_contacts.get(entity) or entity

    def speakers_of(self, key: str) -> tuple:
        """The Speakers of a message target: a zone's speakers, or the garden warning's (GARDEN_SPEAKER)."""
        if key == GARDEN_SPEAKER:
            return self.garden.speakers
        return self.speakers.get(key, ())

    def entry_sirens(self) -> list[str]:
        """The sirens that chime during the entry countdown: the entry zone's whose kind has a chime."""
        zone = self.zones.get(self.entry.zone)
        return [k for k in (zone.sirens if zone else ()) if getattr(self.sounds.chime, self.sirens[k].kind) is not None]

    def check_sensors(self) -> dict[str, Sensor]:
        """entity -> Sensor, the sensors that start their zone camera's person check."""
        return {s.entity: s for z in self.zones.values() for s in z.sensors if s.check}

    @property
    def llm(self) -> bool:
        """A vision model is configured (`gemini:` with an api_key, or `openai:`): person checks by LLM,
        camera checks during the alarm, summaries. Without one, cameras still capture, and their sensors use
        `check: trust / record`."""
        return bool(self.vision.provider)

    def check_mode(self, zone: str) -> str:
        """The `check` of the zone's first sensor that has one ("llm", "trust", "record"; "" none)."""
        return next((s.check for s in self.zones[zone].sensors if s.check), "") if zone in self.zones else ""

    def checked(self, zone: str) -> bool:
        """The zone has a sensor that starts its camera's person check (its presence, an alarm sensor when away)."""
        return zone in self.zones and any(s.check for s in self.zones[zone].sensors)

    def zone_of_area(self, area: Optional[str]) -> Optional[str]:
        """The zone whose `area` is this HA area, or None."""
        return next((z.key for z in self.zones.values() if area and z.area == area), None)

    def message(self, key: str, **kw: Any) -> str:
        return self.messages.get(key, DEFAULT_MESSAGES[self.language].get(key, key)).format(**kw)

    def t(self, key: str, /, **kw: Any) -> str:
        """A text of the string catalogue (core/lang/) in this house's language."""
        return tr(self.language, key, **kw)

    def sirens_for(self, group: str) -> tuple[list[str], list[str]]:
        """(siren keys, speaker siren entities) of a full-siren group: every zone's away, the zones
        with `night: full` at night."""
        zones = [z for z in self.zones.values() if group != FULL_NIGHT or z.night == "full"]
        return [k for z in zones for k in z.sirens], [e for z in zones for e in z.sound_speakers]

    def sound_speakers(self) -> list[str]:
        """Every speaker siren (the alarm sound), every zone."""
        return [e for z in self.zones.values() for e in z.sound_speakers]

    def leds_for(self) -> list[tuple[str, str]]:
        """(camera, LED switch) lit while the alarm is pending or triggered: every camera with a `led`."""
        return [(c.key, c.led) for c in self.cameras.values() if c.led]


# --------------------------------------------------------------------------- parsing

# vigie.yaml's sections (the parsers read each; any other key is a typo, an error)
_TOP_KEYS = ("alarm", "zones", "sounds", "entry", "night", "tts", "notify", "blinds", "triggered", "garden", "tamper",
             "lights", "person_check", "capture", "arming", "gemini", "openai", "drive", "messages", "panel",
             "entrance_light", "retention", "summary", "whatsapp", "visitors", "prompts", "language", "storage",
             "google_assistant", "vacation")


def _req(d: dict, key: str, where: str) -> Any:
    if key not in d or d[key] in (None, ""):
        raise ConfigError(f"{where}: missing '{key}'")
    return d[key]


def parse_config(raw: Any) -> Config:
    """Validate the content of vigie.yaml."""
    try:
        return _validate(_parse(raw))
    except ConfigError:
        raise
    except (TypeError, ValueError, AttributeError, IndexError, KeyError) as err:
        # a list where a mapping is expected...: still a clear startup error
        raise ConfigError(f"vigie.yaml: bad value ({type(err).__name__}: {err})") from None


def _alarm(raw: Any) -> AlarmCore:
    """alarm: {exit, entry, trigger_time, codes}."""
    if not isinstance(raw, dict):
        raise ConfigError("alarm: a mapping {exit, entry, trigger_time, codes} (codes required)")
    alarm = _section(AlarmCore, raw, "alarm")
    codes = alarm.codes
    if sum(c.google for c in codes) > 1:
        raise ConfigError("alarm.codes: at most one code with google: true")
    keypad = [c.code for c in codes if not c.google]
    if len(set(keypad)) != len(keypad):
        raise ConfigError("alarm.codes: two names with the same code (the journal couldn't tell who it was)")
    if not any(not c.google and c.visitor is None for c in codes):
        raise ConfigError("alarm.codes: at least one resident's keypad code (not google, not visitor)")
    return alarm


def _notify_targets(raw: Any) -> NotifyTargets:
    """notify: {targets: [notify.* | script.*], critical}. A bare list is the targets."""
    return _section(NotifyTargets, {"targets": raw} if isinstance(raw, list) else raw, "notify")


def _visitors(raw: Any) -> Visitors:
    visitors = _section(Visitors, raw, "visitors")
    if visitors.max < visitors.idle:
        raise ConfigError("visitors.max: at least visitors.idle")
    return visitors


def _recordings(value: Any, where: str) -> tuple[Optional[str], str, str]:
    """A camera's `recordings`: a folder, or {path, folders, time} -> (folder, folders, time)."""
    if not isinstance(value, dict):
        return _folder(value, where), DEFAULT_FOLDERS, DEFAULT_TIME
    _mapping(value, where, ("path", "folders", "time"))
    folders = str(value.get("folders", DEFAULT_FOLDERS) or "").strip("/")
    time = str(value.get("time") or DEFAULT_TIME)
    if err := check_time_format(folders, FOLDER_DIRECTIVES):
        raise ConfigError(f"{where}.folders: {err}")
    if ".." in folders.split("/"):
        raise ConfigError(f"{where}.folders: no '..'")
    if err := check_time_format(time):
        raise ConfigError(f"{where}.time: {err}")
    if not all(f"%{d}" in time for d in ("m", "d", "H", "M", "S")) or not ("%Y" in time or "%y" in time):
        raise ConfigError(f"{where}.time: needs the year, month, day, hour, minute and second")
    if value.get("path") in (None, ""):
        raise ConfigError(f"{where}.path: missing")
    return _folder(value["path"], f"{where}.path"), folders, time


def _folder(value: Any, where: str) -> Optional[str]:
    if value in (None, ""):
        return None
    path = str(value).rstrip("/")
    if not path.startswith("/media/") or ".." in path.split("/"):
        raise ConfigError(f"{where}: expected a folder under /media, got {value!r}")
    return path


def _sound_url(v: Any, where: str) -> str:
    url = str(v)
    if not url.startswith(("/", "http://", "https://")):
        raise ConfigError(f"{where}: a URL (/local/… or http…), got {url!r}")
    return url


# The sounds' settings, a dict each (Sound): key -> reader.
_ZIGBEE_SOUND = {"melody": _n(), "volume": _choice("low", "medium", "high"), "duration": _n()}  # a Zigbee siren's
_ZIGBEE_ALARM = {**_ZIGBEE_SOUND, "duration": _n(lo=30, hi=600)}  # the siren stops by itself after it
_SPEAKER_SOUND = {"loud": _sound_url, "quiet": _sound_url, "length": _n()}  # the files' URLs, their seconds
_SIREN_SOUND = {"tone": _raw, "volume_level": _maybe(_n(float, lo=0, hi=1)), "duration": _maybe(_n())}  # siren.turn_on's


def _sounds(raw: Any) -> Sounds:
    """sounds: {alarm: {zigbee, speaker, siren}, chime: {zigbee, siren}}: each kind's way, defaults for the rest.
    A kind set to null in the chime: that kind doesn't chime."""
    raw = _mapping(raw, "sounds", ("alarm", "chime"))
    d = Sounds()
    a = _mapping(raw.get("alarm"), "sounds.alarm", ("zigbee", "speaker", "siren"))
    c = _mapping(raw.get("chime"), "sounds.chime", ("zigbee", "siren"))
    alarm = Sound(zigbee={**(d.alarm.zigbee or {}), **_read(_ZIGBEE_ALARM, a.get("zigbee"), "sounds.alarm.zigbee")},
                  speaker={**DEFAULT_CAMERA_SOUND, **_read(_SPEAKER_SOUND, a.get("speaker"), "sounds.alarm.speaker")},
                  siren=_read(_SIREN_SOUND, a.get("siren"), "sounds.alarm.siren"))
    chime = Sound(zigbee=(None if "zigbee" in c and c["zigbee"] is None
                          else {**(d.chime.zigbee or {}), **_read(_ZIGBEE_SOUND, c.get("zigbee"), "sounds.chime.zigbee")}),
                  siren=_read(_SIREN_SOUND, c["siren"], "sounds.chime.siren") if c.get("siren") is not None else None)
    return Sounds(alarm=alarm, chime=chime)


def _vision(raw: dict) -> Vision:
    """`gemini:` (with an api_key) or `openai:`, one at most."""
    gm = _mapping(raw.get("gemini"), "gemini", ("api_key", "fast", "strong"))
    oa = _mapping(raw.get("openai"), "openai", ("url", "api_key", "fast", "strong"))
    if gm and oa:
        raise ConfigError("gemini and openai: one vision model provider, not both")
    if oa:
        url = str(oa.get("url") or OPENAI_URL).rstrip("/")
        if not re.fullmatch(r"https?://\S+", url):
            raise ConfigError(f"openai.url: an http(s) URL, got {url!r}")
        return Vision(provider="openai", api_key=str(oa.get("api_key") or ""), url=url,
                      fast=_models(oa.get("fast"), "openai.fast"), strong=_models(oa.get("strong"), "openai.strong"))
    key = str(gm.get("api_key") or "")
    return Vision(provider="gemini" if key else "", api_key=key, fast=_models(gm.get("fast"), "gemini.fast"),
                  strong=_models(gm.get("strong"), "gemini.strong"))


def _models(v: Any, where: str) -> tuple:
    if v is None:
        return ()
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not all(isinstance(m, str) and m for m in v):
        raise ConfigError(f"{where}: a list of model names")
    return tuple(v)


def _contact(value: Any, where: str) -> tuple[str, str, bool]:
    """A zone's contact, {entity, name, main (default false)} -> (entity, name, main)."""
    if not isinstance(value, dict):
        raise ConfigError(f"{where}: expected {{entity: binary_sensor.…, name: …, main: true/false}}")
    _mapping(value, where, ("entity", "name", "main"))
    ent = str(value.get("entity") or "")
    if not ent.startswith("binary_sensor."):
        raise ConfigError(f"{where}.entity: a binary_sensor, got {ent or None!r}")
    if not value.get("name"):
        raise ConfigError(f"{where}.name: missing (said in the messages: « {{label}} ouverte »)")
    return ent, str(value["name"]), bool(value.get("main", False))


def _siren(value: Any, where: str) -> tuple[str, str, tuple]:
    """A zone's siren (an entity, or {entity, duration, melody, volume}) -> (entity, kind, zigbee entities).
    Its domain says its kind: switch.* a Zigbee2MQTT siren ("zigbee"), siren.* HA's siren domain ("siren"),
    media_player.* a speaker playing the alarm sound ("speaker")."""
    if isinstance(value, dict):
        _mapping(value, where, ("entity", "duration", "melody", "volume"))
    ent = str((value.get("entity") if isinstance(value, dict) else value) or "")
    domain = ent.split(".", 1)[0] if "." in ent else ""
    named = [k for k in ("duration", "melody", "volume") if isinstance(value, dict) and k in value]
    if named and domain != SIREN_ZIGBEE_DOMAIN:
        raise ConfigError(f"{where}: duration, melody and volume are for a Zigbee siren (switch.*)")
    if domain in (SIREN_SPEAKER_DOMAIN, SIREN_HA_DOMAIN):
        return ent, "speaker" if domain == SIREN_SPEAKER_DOMAIN else "siren", ()
    if domain == SIREN_ZIGBEE_DOMAIN:
        if named:
            if len(named) != 3:
                raise ConfigError(f"{where}: name all of duration (number.*), melody and volume (select.*), or none")
            return ent, "zigbee", (str(_entity(value["duration"], "number", f"{where}.duration", required=True)),
                                   str(_entity(value["melody"], "select", f"{where}.melody", required=True)),
                                   str(_entity(value["volume"], "select", f"{where}.volume", required=True)))
        if not ent.endswith("_alarm"):
            raise ConfigError(f"{where}: switch.<id>_alarm (a NEO), or name its duration, melody and volume "
                              f"entities: {{entity: {ent}, duration: number.…, melody: select.…, volume: select.…}}")
        return ent, "zigbee", ()
    raise ConfigError(f"{where}: a Zigbee siren (switch.<id>_alarm), a siren.* or a speaker (media_player.*), "
                      f"got {ent or value!r}")


def _camera(zone: Zone, c: Any, where: str) -> tuple[Camera, Optional[PrivacyCam]]:
    """A zone's camera -> (its Camera, with the zone's settings, its PrivacyCam if it has `privacy:`)."""
    if not isinstance(c, dict):
        raise ConfigError(f"{where}: expected a mapping (image, hd, person…)")
    vals = _read(Camera, c, where, extra=("privacy", "recordings", "timeouts"))
    priv = None
    if c.get("privacy") is not None:
        priv = _section(PrivacyCam, c["privacy"], f"{where}.privacy", key=zone.key)
        vals["privacy_switch"] = vals.get("privacy_switch") or priv.switch
    rec_path, rec_folders, rec_time = _recordings(c.get("recordings"), f"{where}.recordings")
    vals.update(_read(Camera, c.get("timeouts"), f"{where}.timeouts", part="timeouts"))
    return Camera(key=zone.key, **vals, recordings=rec_path, recordings_folders=rec_folders,
                  recordings_time=rec_time, night=zone.night, check=zone.check, summary=zone.summary,
                  note=zone.note), priv


def _zones(raw: Any) -> tuple[dict, dict, list, dict]:
    """zones: -> ({key: Zone}, {key: Siren}, [PrivacyCam], {contact: (zone, label, main)})."""
    if not isinstance(raw, dict) or not raw:
        raise ConfigError("zones: expected a mapping zone -> {camera, contacts, sirens, speakers…}")
    zones, sirens, priv, contacts, owner = {}, {}, [], {}, {}  # owner: entity -> where it is (once only)

    def once(ent: str, where: str) -> None:
        if ent in owner:
            raise ConfigError(f"{where}: {ent} is already in {owner[ent]} (one place, one role)")
        owner[ent] = where

    for key, z in raw.items():
        key, where = str(key), f"zones.{key}"
        if not key.replace("_", "").isalnum() or key != key.lower():
            raise ConfigError(f"{where}: a zone key is lowercase letters, digits and _ (it names entities and folders)")
        vals = _read(Zone, z, where, extra=("camera", "contacts", "sirens", "speakers", "sensors"),
                     defaults={"area": key, "name": key.replace("_", " ").capitalize().strip()})
        z = z or {}
        mine = []
        cs = z.get("contacts") or []
        if not isinstance(cs, list):
            raise ConfigError(f"{where}.contacts: a list of {{entity, name, main}}")
        for i, value in enumerate(cs):
            ent, label, is_main = _contact(value, f"{where}.contacts[{i}]")
            once(ent, f"{where}.contacts")
            contacts[ent] = (key, label, is_main)
            mine.append(ent)
        zig, sound = [], []
        srs = z.get("sirens") or []
        if not isinstance(srs, list):
            raise ConfigError(f"{where}.sirens: a list (switch.<id>_alarm, siren.*, media_player.*)")
        for i, sr in enumerate(srs):
            ent, kind, zent = _siren(sr, f"{where}.sirens[{i}]")
            once(ent, f"{where}.sirens")
            if kind == "speaker":
                sound.append(ent)
            else:
                skey = key if not zig else f"{key}_{len(zig) + 1}"
                sirens[skey] = Siren(key=skey, entity=ent, zone=key, kind=kind, entities=zent)
                zig.append(skey)
        spk = []
        sps = z.get("speakers") or []
        if not isinstance(sps, list):
            raise ConfigError(f"{where}.speakers: a list of {{entity, volume}}")
        for i, sp in enumerate(sps):
            speaker = _section(Speaker, sp if isinstance(sp, dict) else {"entity": sp}, f"{where}.speakers[{i}]", key=key)
            once(speaker.entity, f"{where}.speakers")
            spk.append(speaker)
        sens = []
        ss = z.get("sensors") or []
        if not isinstance(ss, list):
            raise ConfigError(f"{where}.sensors: a list of {{entity, kind, check}}")
        for i, se in enumerate(ss):
            sensor = _section(Sensor, se if isinstance(se, dict) else {"entity": se}, f"{where}.sensors[{i}]", zone=key)
            once(sensor.entity, f"{where}.sensors")
            sens.append(sensor)
        if any(x.check for x in sens) and z.get("camera") is None:
            raise ConfigError(f"{where}.sensors: check needs the zone's camera (it checks its pictures)")
        zone = Zone(key=key, **vals, contacts=tuple(mine), sirens=tuple(zig), sound_speakers=tuple(sound),
                    speakers=tuple(spk), sensors=tuple(sens))
        if z.get("camera") is not None:
            camera, pc = _camera(zone, z["camera"], f"{where}.camera")
            zone = replace(zone, camera=camera)
            if pc is not None:
                priv.append(pc)
        zones[key] = zone
    areas = [z.area for z in zones.values()]
    dup = sorted({a for a in areas if areas.count(a) > 1})
    if dup:
        raise ConfigError(f"zones: area {', '.join(dup)} in more than one zone")
    return zones, sirens, priv, contacts


def _garden(raw: Any, zones: dict) -> Garden:
    """garden: the garden watch (absent or empty: none)."""
    if not raw:
        return Garden()
    vals = _read(Garden, raw, "garden", extra=("warning_volume",))
    if vals["zone"] not in zones:
        raise ConfigError(f"garden.zone: unknown zone '{vals['zone']}'")
    volume = _num(raw.get("warning_volume", 1.0), "garden.warning_volume", kind=float, lo=0, hi=1)
    return Garden(**vals, speakers=tuple(Speaker(key=GARDEN_SPEAKER, entity=e, volume=volume)
                                         for e in zones[vals["zone"]].sound_speakers))


def _parse(raw: Any) -> Config:
    """One pass over vigie.yaml; cross-section checks are in _validate()."""
    if not isinstance(raw, dict):
        raise ConfigError("vigie.yaml: expected a mapping")
    _mapping(raw, "", _TOP_KEYS)
    alarm = _alarm(_req(raw, "alarm", "vigie.yaml"))
    zones, sirens, priv, contacts = _zones(_req(raw, "zones", "vigie.yaml"))
    cams = {k: z.camera for k, z in zones.items() if z.camera is not None}
    main, other, rooms = {}, {}, {}
    for ent, (zone, label, is_main) in contacts.items():
        (main if is_main else other)[ent] = label
        rooms[ent] = zone
    if not main:
        raise ConfigError("zones: at least one contact with main: true (the main doors)")
    speakers = {k: z.speakers for k, z in zones.items() if z.speakers}

    raw_entry = raw.get("entry")
    old = [k for k in _OLD_ENTRY_KEYS if isinstance(raw_entry, dict) and k in raw_entry]
    if old:
        raise ConfigError(f"entry.{old[0]}: replaced by entry.warnings, a list of {{before: seconds, message: text}} "
                          "(docs/configuration.md)")
    entry = _section(Entry, raw_entry, "entry")
    language = _language(raw.get("language"))
    messages = {**DEFAULT_MESSAGES[language], **{str(k): str(v) for k, v in (raw.get("messages") or {}).items()}}
    if entry.warnings is None:  # the defaults, in this house's language (`messages:` may reword them)
        entry = replace(entry, warnings=(EntryWarning(60, messages["last60"]), EntryWarning(30, messages["last30"])))
    for k in ("last60", "last30"):  # only the defaults' texts: what is said is entry.warnings
        messages.pop(k, None)
    messages.update({f"{ENTRY_WARNING_PREFIX}{i}": w.message for i, w in enumerate(entry.warnings or (), 1)})
    night = _section(Night, raw.get("night"), "night")
    tts = _section(Tts, raw.get("tts"), "tts")
    sounds = _sounds(raw.get("sounds"))
    siren = sounds.alarm.zigbee or {}
    triggered = _section(Triggered, raw.get("triggered"), "triggered",
                         defaults={"siren_refresh": max(30, siren["duration"] - 60)})
    garden = _garden(raw.get("garden"), zones)
    panel = _section(Panel, raw.get("panel"), "panel")
    ga = raw.get("google_assistant")
    if ga is not None and not isinstance(ga, dict):
        raise ConfigError("google_assistant: expected {pin_secret}")
    ga = _mapping(ga, "google_assistant", ("pin_secret",))
    capture = _section(Capture, raw.get("capture"), "capture", rooms=tuple(k for k, c in cams.items() if c.capture))

    return Config(
        alarm=alarm, main_doors=main, other_contacts=other, contact_rooms=rooms, sirens=sirens, speakers=speakers,
        zones=zones,
        notify=_notify_targets(raw.get("notify")),
        messages=messages,
        cameras=cams, blinds=_entity(raw.get("blinds"), "cover", "blinds"),
        privacy=tuple(priv),
        google_pin_secret=_secret_key(ga.get("pin_secret", "google_alarm_pin")) if "google_assistant" in raw else "",
        entry=entry, tts=tts, triggered=triggered, night=night,
        vision=_vision(raw),
        drive=_section(Drive, raw.get("drive"), "drive"),
        storage=_section(Storage, raw.get("storage"), "storage"),
        garden=garden,
        tamper=_section(Tamper, raw.get("tamper"), "tamper"),
        lights=_section(Lights, raw.get("lights"), "lights"),
        person_check=_section(PersonCheck, raw.get("person_check"), "person_check"),
        capture=capture,
        arming=_section(Arming, raw.get("arming"), "arming"), visitors=_visitors(raw.get("visitors")),
        panel=panel,
        entrance_light=_section(EntranceLight, raw.get("entrance_light"), "entrance_light"),
        retention=_retention(raw.get("retention")),
        summary=_section(SummaryCfg, raw.get("summary"), "summary"),
        whatsapp=_whatsapp(raw.get("whatsapp")), sounds=sounds, prompts=_prompts(raw.get("prompts")),
        language=language,
        vacation=_vacation(raw.get("vacation")),
    )


def _vacation(raw: Any) -> Vacation:
    try:
        return parse_vacation(raw)  # its keys are checked there
    except VacationError as err:
        raise ConfigError(str(err)) from None


def _secret_key(raw: Any) -> str:
    key = str(raw or "")
    if not re.fullmatch(r"[A-Za-z0-9_]+", key):
        raise ConfigError(f"google_assistant.pin_secret: a secrets.yaml key (letters, digits, _), got {raw!r}")
    return key


def _language(raw: Any) -> str:
    lang = str(raw or "en")
    if lang not in LANGUAGES:
        raise ConfigError(f"language: one of {', '.join(LANGUAGES)}, got {lang!r}")
    return lang


def _prompts(raw: Any) -> Prompts:
    """prompts: each template must be text whose placeholders are its own (PROMPT_FIELDS)."""
    prompts = _section(Prompts, raw, "prompts")
    if "{frames}" not in prompts.person:
        raise ConfigError("prompts.person: must say {frames} (how the images are described)")
    return prompts


def _retention(raw: Any) -> Retention:
    """retention: core/retention.py's durations (s, each > 0)."""
    raw = _mapping(raw, "retention", [f.name for f in fields(Retention)])
    r = Retention(**{f.name: _num(raw[f.name], f"retention.{f.name}", lo=1) for f in fields(Retention) if f.name in raw})
    if not r.full <= r.thin_until <= r.keep:
        raise ConfigError("retention: full <= thin_until <= keep")
    if r.recordings > r.keep:
        raise ConfigError("retention.recordings: at most retention.keep")
    if not r.full <= r.visit <= r.keep:
        raise ConfigError("retention.visit: between retention.full and retention.keep")
    return r


def _whatsapp(raw: Any) -> WhatsApp:
    if not raw:
        return WhatsApp()
    wa = _section(WhatsApp, raw, "whatsapp")
    chats = [*wa.alert_chats, *wa.visitor_chats, *([wa.test_chat] if wa.test_chat else [])]
    if not chats:
        raise ConfigError("whatsapp: at least one of alert_chats, visitor_chats, test_chat")
    if len(set(chats)) != len(chats):
        raise ConfigError("whatsapp: alert_chats, visitor_chats and test_chat must all be different chats")
    if wa.visit_minutes > wa.visit_max_minutes:
        raise ConfigError("whatsapp.visit_max_minutes: at least whatsapp.visit_minutes")
    return wa


def _validate(cfg: Config) -> Config:
    """Checks across sections, once the whole Config is built."""
    for key, what in ((cfg.entry.zone, "entry.zone"), (cfg.night.zone, "night.zone")):
        if key not in cfg.zones:
            raise ConfigError(f"{what}: unknown zone '{key}'")
        if not cfg.speakers.get(key):
            raise ConfigError(f"{what}: zone '{key}' has no speakers (its messages)")
    known = DEFAULT_MESSAGES["en"]
    warnings = [k for k in cfg.messages if k.startswith(ENTRY_WARNING_PREFIX)]  # entry.warnings, set by _parse
    unknown = sorted(set(cfg.messages) - set(known) - set(warnings))
    if unknown:
        raise ConfigError(f"messages: unknown key(s) {', '.join(unknown)} (known: {', '.join(known)})")
    tr, snd = cfg.triggered, cfg.sounds.alarm
    siren, speaker = snd.zigbee or {}, snd.speaker or {}
    # How long each kind of siren in use plays the alarm by itself: vigie.yaml name -> (seconds, refresh margin).
    # Each must outlast a refresh (a speaker's file is played again then, plus the session's setup) and, at
    # night (no refresh), the night's sirens_for.
    kinds = {s.kind for s in cfg.sirens.values()}
    plays: dict[str, tuple[float, float]] = {}
    if "zigbee" in kinds:
        plays["sounds.alarm.zigbee.duration"] = (siren["duration"], 0)
    if "siren" in kinds and (snd.siren or {}).get("duration") is not None:
        plays["sounds.alarm.siren.duration"] = ((snd.siren or {})["duration"], 0)
    if cfg.sound_speakers():
        plays["sounds.alarm.speaker.length"] = (speaker["length"], 10)
    for where, (length, margin) in plays.items():
        if tr.siren_refresh + margin >= length:
            raise ConfigError(f"{where} must be > triggered.siren_refresh + {margin} s" if margin
                              else f"triggered.siren_refresh must be shorter than {where}")
    vs = cfg.vision.provider
    if vs and not cfg.vision.strong:
        raise ConfigError(f"{vs}.strong: at least one model")
    llm_sensors = [e for e, s in cfg.check_sensors().items() if s.check == "llm"]
    if llm_sensors and not vs:
        raise ConfigError(f"{llm_sensors[0]}: check: true needs a vision model (gemini.api_key or openai); "
                          "without one, use check: trust (the detection alarms) or check: record (pictures only)")
    if bool(cfg.drive.credentials) != bool(cfg.drive.folder):
        raise ConfigError("drive: credentials and folder go together")
    if cfg.alarm.google_code() and not cfg.google_pin_secret:
        raise ConfigError("alarm.codes: a google code needs a google_assistant section (its PIN's secret)")
    if llm_sensors and not cfg.vision.fast:
        raise ConfigError(f"{vs}.fast: at least one model (the person check's first opinion)")
    if not cfg.garden.level2_after < cfg.garden.alarm_after:
        raise ConfigError("garden: level2_after must be shorter than alarm_after")
    if cfg.capture.hd_every < cfg.capture.every:
        raise ConfigError("capture.hd_every: at least capture.every (every image is then HD)")
    for where, (length, _margin) in plays.items():
        if cfg.cameras and cfg.night.sirens_for > length:
            # At night the sirens are never refreshed: the device would stop before Vigie does.
            raise ConfigError(f"night.sirens_for must be <= {where} (no refresh at night)")
    if not cfg.person_check.escalate <= cfg.person_check.confirm:
        raise ConfigError("person_check: need escalate_threshold <= confirm_threshold")
    for key in [*known, *warnings]:
        try:
            cfg.message(key, label="Door")  # the only placeholder Vigie passes
        except (KeyError, IndexError, ValueError) as err:
            where = f"entry.warnings[{int(key[len(ENTRY_WARNING_PREFIX):]) - 1}]" if key in warnings else f"messages.{key}"
            raise ConfigError(f"{where}: bad placeholder ({err!r}); only {{label}} is available") from None
    return cfg


def light_watched(cfg: Config, entity: str) -> bool:
    """Lights whose switching on during an alarm counts as a human sign."""
    if not entity.startswith("light."):
        return False
    return not any(entity == x or (x.startswith("*") and entity.endswith(x[1:])) for x in cfg.lights.exclude)
