"""Commands: what the engine asks the HA layer to do, and the mute rule."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Union

# --------------------------------------------------------------------------- commands


@dataclass(frozen=True)
class Say:
    speaker: str  # speaker key
    text: str  # never muted (only sirens are)


@dataclass(frozen=True)
class Chime:
    siren: str  # siren key; polite, never muted


@dataclass(frozen=True)
class SirensOff:
    pass


@dataclass(frozen=True)
class SirensOn:
    """Full alarm sirens. `group`: FULL_AWAY (everything) or FULL_NIGHT (not the bedroom)."""
    group: str


@dataclass(frozen=True)
class CloseBlinds:
    pass


@dataclass(frozen=True)
class GardenSiren:
    """The alarm sound on the garden camera's speaker for `seconds` (a siren: muted, held in silent alarm)."""
    seconds: int


@dataclass(frozen=True)
class LightOn:
    entity: str


@dataclass(frozen=True)
class LightOff:
    entity: str
    tamper: bool = True  # a light switched on during the alarm (journalled as such); False: Vigie's own light


@dataclass(frozen=True)
class AllLightsOff:
    """Every watched light that is on (lights.exclude applies): the alarm went off while away."""


@dataclass(frozen=True)
class WelcomeLight:
    """A main door opened after dark with the alarm on (or just off): the room light, if it is off."""
    entity: str


@dataclass(frozen=True)
class CameraLeds:
    """The cameras' indicator LEDs on (alert: pending or triggered) or off (it is over)."""
    on: bool


@dataclass(frozen=True)
class CheckGarden:
    """One garden check; the HA layer reports back with garden_result()."""
    pass


@dataclass(frozen=True)
class CheckCameras:
    """Snapshot these rooms, upload, ask Gemini; the HA layer reports back with human_seen()."""
    rooms: tuple
    incident: str  # folder / file prefix for this incident
    why: str = field(default="alarm_check", compare=False)
    next_in: float = field(default=0, compare=False)  # s until the next round (the capture times its HD frames)


@dataclass(frozen=True)
class TriggerAlarm:
    reason: str


@dataclass(frozen=True)
class Notify:
    title: str
    message: str
    data: dict = field(default_factory=dict, hash=False, compare=False)


@dataclass(frozen=True)
class ClearNotification:
    tag: str


@dataclass(frozen=True)
class Disarm:
    pass


@dataclass(frozen=True)
class ArmAway:
    """Disarm first if needed, then arm away (the "Je pars" button, or leaving home)."""
    notify: bool = True


@dataclass(frozen=True)
class ArmNight:
    pass


@dataclass(frozen=True)
class StartCapture:
    """Snapshots of every captured camera (and an HD frame every hd_every s) into this folder,
    from the countdown on, until StopCapture. A capture already running for it goes on."""
    folder: str


@dataclass(frozen=True)
class StopCapture:
    pass


@dataclass(frozen=True)
class Privacy:
    """on: shutters closed (disarmed). off: shutters open; `away` also moves away-only cameras."""
    on: bool
    away: bool = False


@dataclass(frozen=True)
class PersonCheck:
    """Run the person-check pipeline for a room. mode: "trusted" (the alarm runs: the capture's image),
    "evidence" (pictures only), "visit" (visitor mode while armed: pictures, then trusted), "detect" (check:
    trust: pictures, then trusted), "record" (check: record: pictures and a notification) or "llm"."""
    room: str
    mode: str
    sensor: str = ""  # the zone sensor (entity) whose detection started it; empty when no sensor did


@dataclass(frozen=True)
class Presence:
    """Pulse binary_sensor.vigie_presence_<room> (the history; the engine already counted it)."""
    room: str
    reason: str = field(default="", compare=False)  # why: shown in the journal


@dataclass(frozen=True)
class Summarize:
    """Key pictures of the incident since the last summary -> Gemini: what is happening, how likely a
    burglary is; notified to the owner. While the capture runs (countdown or alarm)."""
    incident: str


@dataclass(frozen=True)
class UploadRecent:
    """An incident starts (countdown or alarm): every local image and clip of the last `seconds`
    (periodic snapshots, person checks, the cameras' own recordings) to the incident's Drive folder."""
    folder: str
    seconds: int


@dataclass(frozen=True)
class RecordEvent:
    """An event for the arm session's journal (tampering...), recorded as is by the HA layer."""
    event: dict = field(hash=False, compare=False)


@dataclass(frozen=True)
class GroupPost:
    """A message (and pictures) to the WhatsApp alert groups. Only sent while the sounds are on and
    the silent alarm is off (GroupGate); `kind` lets the HA layer complete it ("disarmed": who disarmed)."""
    text: str
    images: tuple = ()  # local paths; the first one carries the text as its caption
    kind: str = ""  # start, summary, disarmed
    incident: str = ""  # the incident it belongs to (GroupGate holds a whole incident or none of it)


@dataclass(frozen=True)
class AlarmChanged:
    """The engine (the alarm) changed state by itself: the HA layer updates the session journal, visitors,
    vacation, the Store and the panel entity.
    Emitted before the engine's reactions to it."""
    old: str
    new: str
    attrs: dict = field(default_factory=dict, hash=False, compare=False)  # Engine.alarm_attributes()
    reason: str = field(default="", compare=False)  # why it went off (new: triggered)


@dataclass(frozen=True)
class StartTimer:
    name: str
    seconds: float


@dataclass(frozen=True)
class CancelTimer:
    name: str


Command = Union[Say, Chime, SirensOff, SirensOn, CloseBlinds, CheckCameras, TriggerAlarm,
                Notify, StartTimer, CancelTimer, GardenSiren, LightOn, LightOff, AllLightsOff, CheckGarden,
                ClearNotification, Disarm, ArmAway, PersonCheck, Presence, ArmNight, StartCapture, StopCapture,
                Privacy, WelcomeLight, CameraLeds, Summarize, UploadRecent, RecordEvent, GroupPost, AlarmChanged]


def is_annoying(cmd: Command) -> bool:
    """Commands muted while sounds are off: the sirens only (spoken messages always play)."""
    return isinstance(cmd, (SirensOn, GardenSiren))


def split_muted(commands: list[Command], sounds_on: bool) -> tuple[list[Command], list[Command]]:
    """(to execute, muted) given the mute switch."""
    if sounds_on:
        return list(commands), []
    run = [c for c in commands if not is_annoying(c)]
    muted = [c for c in commands if is_annoying(c)]
    return run, muted


def is_deterrent(cmd: Command) -> bool:
    """Commands skipped while the silent alarm is on: everything an intruder (or a visitor) would see or
    hear. Captures, uploads, checks, summaries and the owner's notifications go on."""
    if isinstance(cmd, CameraLeds):
        return cmd.on  # switching them off at the end is harmless
    if isinstance(cmd, LightOff):
        return cmd.tamper  # the lights stay as they are; Vigie's own spots may go off
    return isinstance(cmd, (Say, Chime, SirensOn, GardenSiren, AllLightsOff, CloseBlinds, LightOn))


def split_silent(commands: list[Command], silent: bool) -> tuple[list[Command], list[Command]]:
    """(to execute, skipped) given the silent alarm."""
    if not silent:
        return list(commands), []
    return [c for c in commands if not is_deterrent(c)], [c for c in commands if is_deterrent(c)]


# An alarm rehearsal (drill) runs the live engine, the real alarm staying disarmed: only these commands are carried out.
# An allow-list, so a command type added later is held back by default. GroupPost goes to the owner's
# test chat instead (split_drill returns it apart); Privacy opens the shutters, so the pictures aren't black.
DRILL_ALLOWED = (StartCapture, StopCapture, CheckCameras, Summarize, UploadRecent, StartTimer, CancelTimer,
                 Notify, RecordEvent, Privacy, PersonCheck)


def split_drill(commands: list[Command]) -> tuple[list[Command], list[GroupPost], list[Command]]:
    """(to execute, posts for the test chat, held back) during a drill."""
    run: list[Command] = []
    posts: list[GroupPost] = []
    held: list[Command] = []
    for c in commands:
        if isinstance(c, GroupPost):
            posts.append(c)
        elif isinstance(c, Notify):
            run.append(drill_notify(c))
        elif isinstance(c, DRILL_ALLOWED):
            run.append(c)
        else:
            held.append(c)
    return run, posts, held


def drill_notify(n: Notify) -> Notify:
    """A notification of the drill: marked 🧪, its own tag (a real one is never replaced or cleared), no buttons.
    Done when the command is filtered, so it holds even if it runs after the drill ended."""
    if n.title.startswith("🧪"):
        return n
    data = {k: v for k, v in n.data.items() if k != "actions"}
    if data.get("tag"):
        data["tag"] = f"vigie_drill_{data['tag']}"
    return Notify("🧪 " + n.title, n.message, data)


class GroupGate:
    """The WhatsApp alert groups' rule. A post is held while the sirens are muted (phase 1: a false
    alarm must not reach the groups) or while the silent alarm is on (a visitor is in). Once a post of an
    incident is held, the rest of that incident is held too, for the same reason: unmuting, or the visitor
    leaving, mid-alarm never starts a feed of pictures without its start message. Neither split_muted
    nor split_silent touches GroupPost: this is its only rule."""

    KEEP = 20  # incidents remembered

    def __init__(self) -> None:
        self.held: dict[str, str] = {}  # incident -> why its posts are held ("sounds off" / "silent alarm")

    def split(self, commands: list[Command], why_not: Optional[str]) -> tuple[list[Command], list[tuple[GroupPost, str]]]:
        """`why_not`: why the group can't be posted to now (None: it can). -> (to execute, [(held, why)])."""
        run: list[Command] = []
        held: list[tuple[GroupPost, str]] = []
        for c in commands:
            if not isinstance(c, GroupPost):
                run.append(c)
                continue
            why = self.held.get(c.incident) or (None if c.kind == "disarmed" else why_not)
            if why is None:  # « désarmée » for an incident the groups were told of: always (a visit stopped it)
                run.append(c)
                continue
            if c.incident and c.incident not in self.held:
                self.held[c.incident] = why
                while len(self.held) > self.KEEP:
                    self.held.pop(next(iter(self.held)))
            held.append((c, why))
        return run, held
