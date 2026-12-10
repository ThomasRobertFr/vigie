"""WhatsApp, without Home Assistant: commands, which chat may send them, webhook signatures, the WAHA client.

Three kinds of chats (vigie.yaml `whatsapp:`), and being in one is the permission (no list of people):
- the alert groups (whoever the owner wants told: family, friends, neighbours…, + the owner + Vigie's own
  number): the alarm going off while away is posted there (pictures, summaries) once the sirens are
  unmuted; anyone there can disarm it from there once the group was told of it;
- the visitor chats (a pet sitter, guests…): anyone there turns visitor mode on for a while, or off;
- the test chat: the owner's own chat with Vigie, every command.

Behaviour: vigie docs/whatsapp.md. The HA side is `whatsapp.py`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Optional

from .config import Config, WhatsApp, normalize_phone
from .const import AWAY_MODES, PENDING, TRIGGERED
from .lang import CATALOGUE, tr
from .lang.whatsapp import FILLER, WORDS
from .summary import likelihood_label

# The command words (accents and case ignored) and the words that may come around them, per language:
# lang/whatsapp.py WORDS and FILLER.

# The commands of each kind of chat; anyone in the chat may send them.
ALERT = "alert"
VISITOR = "visitor"
TEST = "test"
_ALLOWED = {
    # An alert group is a chat where people talk: Vigie never answers there, only « stop » acts (disarm_ok).
    ALERT: {"disarm"},
    VISITOR: {"visit", "visit_off", "status", "help"},
    TEST: {"disarm", "status", "help", "visit", "visit_off"},
}

# The help text of each chat that answers (catalogue keys).
HELP = {VISITOR: "whatsapp.help_visitor", TEST: "whatsapp.help_test"}


def home_name(cfg: Config) -> str:
    """How the house is called in the messages ("L'alarme de <home>"): whatsapp.home, else the language's default."""
    return cfg.whatsapp.home or cfg.t("whatsapp.default_home")


def help_text(cfg: Config, kind: str) -> str:
    return cfg.t(HELP[kind], home=home_name(cfg), minutes=cfg.whatsapp.visit_minutes)


def state_text(lang: str, state: str) -> str:
    """An alarm state, as the status reply says it (the state itself if the catalogue has no word for it)."""
    key = f"whatsapp.state_{state}"
    return tr(lang, key) if key in CATALOGUE["en"] else state


@dataclass(frozen=True)
class ChatCommand:
    name: str  # disarm, status, help, visit, visit_off
    minutes: Optional[int] = None  # visit: the duration asked for (None: the default)


def _norm(text: str) -> list[str]:
    txt = unicodedata.normalize("NFKD", text.lower())
    txt = "".join(ch for ch in txt if not unicodedata.combining(ch))
    return re.findall(r"[a-z0-9?]+", txt)


def _minutes(words: list[str]) -> Optional[int]:
    """'90' / '90 min' / '2h' / '2h30' / '2 h 30' / '2 hours' -> minutes; None if there is no duration."""
    m = re.fullmatch(r"(\d+)(h|heures?|hours?|hrs?|min|minutes?|mins|mn)?(\d+)?(min|mins|mn)?", "".join(words))
    if not m:
        return None
    n, unit, rest = int(m.group(1)), m.group(2) or "", m.group(3)
    if unit.startswith("h"):
        return n * 60 + int(rest or 0)
    return None if rest else n


def parse_command(text: str, lang: str) -> Optional[ChatCommand]:
    """A message -> a command, or None, with the command words of `lang` (the house's language). Only
    short messages that are just a command count, so a conversation in the group ("il faudrait
    désarmer ?") never acts."""
    commands, filler = WORDS.get(lang, WORDS["en"]), FILLER.get(lang, FILLER["en"])
    words = [w for w in _norm(text or "") if w not in filler]
    if not words or len(words) > 4 or words[0] not in commands:
        return None
    name, rest = commands[words[0]], words[1:]
    if name == "visit":
        if not rest:
            return ChatCommand(name)
        minutes = _minutes(rest)
        return ChatCommand(name, minutes) if minutes else None
    return None if rest else ChatCommand(name)


def chat_kind(cfg: WhatsApp, chat: str) -> Optional[str]:
    if not chat:
        return None
    if chat in cfg.alert_chats:
        return ALERT
    if chat in cfg.visitor_chats:
        return VISITOR
    if chat == cfg.test_chat:
        return TEST
    return None


def chats_of(cfg: WhatsApp, kind: str) -> tuple:
    """The configured chats of a kind."""
    return {ALERT: cfg.alert_chats, VISITOR: cfg.visitor_chats, TEST: (cfg.test_chat,) if cfg.test_chat else ()}[kind]


def sender_phone(jid: str) -> str:
    """'33612345678@c.us' / '…@s.whatsapp.net' -> '33612345678'; '123@lid' -> 'lid:123'."""
    user, _, server = (jid or "").partition("@")
    user = user.split(":")[0]  # a device suffix (33612345678:12@s.whatsapp.net)
    if server == "lid":
        return f"lid:{user}"
    return normalize_phone(user)


def masked(phone: str) -> str:
    """'33612345678' -> '…5678' (the journal and notifications never carry a whole number)."""
    return phone if phone.startswith("lid:") else f"…{phone[-4:]}"


def sender_label(name: str, phone: str) -> str:
    """Who sent a command, as the journal, the owner and the alert group are told: the WhatsApp profile
    name (chosen by the sender: anyone can take the owner's name) with the number's last digits."""
    name = " ".join((name or "").split())[:40]
    return f"{name} ({masked(phone)})" if name else masked(phone)


def authorize(cfg: WhatsApp, chat: str, cmd: ChatCommand) -> Optional[str]:
    """None if allowed, else why not (journalled; nothing is answered). Being in the chat is the permission."""
    kind = chat_kind(cfg, chat)
    if kind is None:
        return "unknown chat"
    if cmd.name not in _ALLOWED[kind]:
        return f"'{cmd.name}' isn't a command of this chat"
    return None


def can_disarm(state: Optional[str]) -> bool:
    """An alarm in its countdown or going off can be disarmed, nothing else (never a quiet armed house)."""
    return state in (PENDING, TRIGGERED)


def disarm_ok(kind: Optional[str], state: Optional[str], group_told: bool) -> bool:
    """Whether « stop » disarms. In an alert group (a chat where people talk), only once the groups
    was told of the alarm in progress (its start message posted): never during the countdown, the first
    start_after s, or an alarm whose posts were held. Elsewhere (test chat), any countdown or alarm."""
    if kind == ALERT:
        return group_told and state == TRIGGERED
    return can_disarm(state)


def visit_minutes(cfg: WhatsApp, asked: Optional[int]) -> int:
    return max(5, min(cfg.visit_max_minutes, asked or cfg.visit_minutes))


def verify_signature(key: str, body: bytes, signature: Optional[str], algorithm: Optional[str]) -> bool:
    """WAHA's X-Webhook-Hmac: hex HMAC of the raw body (X-Webhook-Hmac-Algorithm, sha512 by default)."""
    if not key or not signature:
        return False
    algo = (algorithm or "sha512").lower().replace("-", "")
    if algo not in ("sha512", "sha256"):
        return False
    expected = hmac.new(key.encode(), body, getattr(hashlib, algo)).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


@dataclass(frozen=True)
class Incoming:
    id: str
    chat: str  # the chat it was written in (group or private)
    sender: str  # the author's jid
    text: str
    name: str = ""  # the author's WhatsApp profile name, if the payload has one (display only)


def _push_name(p: dict) -> str:
    """The author's WhatsApp profile name: where each WAHA engine puts it (GOWS: _data.Info.PushName; NOWEB:
    _data.pushName; WEBJS: _data.notifyName), else "". Chosen by the sender: for display only."""
    raw = p.get("_data")
    data: dict = raw if isinstance(raw, dict) else {}
    raw = data.get("Info")
    info: dict = raw if isinstance(raw, dict) else {}
    for v in (info.get("PushName"), data.get("pushName"), data.get("notifyName"), p.get("notifyName")):
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def norm_jid(jid: str) -> str:
    """One spelling per chat: a phone's private chat is '<number>@c.us' whether WhatsApp writes it
    '…@c.us' or '…@s.whatsapp.net', with or without a device suffix ('336…:12@s.whatsapp.net')."""
    user, sep, server = (jid or "").partition("@")
    if server in ("s.whatsapp.net", "c.us"):
        return f"{user.split(':')[0]}@c.us"
    return jid or ""


def masked_jid(jid: str) -> str:
    """'33612345678@c.us' -> '…5678@c.us', for the journal."""
    user, sep, server = (jid or "").partition("@")
    return f"…{user[-4:]}{sep}{server}"


def parse_webhook(data: Any, session: str) -> Optional[Incoming]:
    """A WAHA webhook body -> the message, or None (another event, our own message, no text)."""
    if not isinstance(data, dict) or data.get("event") not in ("message", "message.any"):
        return None
    if data.get("session") not in (None, session):
        return None
    p = data.get("payload")
    if not isinstance(p, dict) or p.get("fromMe"):
        return None
    chat, text = norm_jid(str(p.get("from") or "")), str(p.get("body") or "")
    sender = norm_jid(str(p.get("participant") or chat))  # in a group, `from` is the group and `participant` the author
    if not chat or not text:
        return None
    return Incoming(id=str(p.get("id") or ""), chat=chat, sender=sender, text=text, name=_push_name(p))


# --------------------------------------------------------------------------- what the alert groups get

def group_start_text(cfg: Config) -> str:
    every = cfg.summary.every // 60 if cfg.summary.every and cfg.llm else 0
    kw = {"home": home_name(cfg), "seconds": cfg.whatsapp.start_after}
    return cfg.t("whatsapp.group_start_summaries", every=every, **kw) if every else cfg.t("whatsapp.group_start", **kw)


def summary_text(likelihood: float, text: str, lang: str) -> str:
    return f"🧠 {likelihood_label(likelihood, lang).capitalize()} ({likelihood:.0%}) — {text}"


def disarmed_text(cfg: Config, by: str = "") -> str:
    return cfg.t("whatsapp.disarmed_by", by=by) if by else cfg.t("whatsapp.disarmed")


COLLAGE_TILES = 4  # pictures per mosaic (one column, for a phone)


def _get(p: Any, k: str) -> Any:
    return p.get(k) if isinstance(p, dict) else getattr(p, k, None)


def summary_pictures(key: str, pictures: list, n: int) -> tuple:
    """The summary's pictures for the group, at most n, in this order: Gemini's key picture, the ones
    with a person (a new camera each first, then the rest), one per camera not shown yet, then the rest
    in time order. `pictures`: core.summary.Picture or their dicts (as kept in the session)."""
    pics = [p for p in pictures if _get(p, "path")]
    out: list[str] = [key] if key else []
    rooms = {_get(p, "room") for p in pics if _get(p, "path") == key}
    humans = [p for p in pics if _get(p, "human")]
    for pool, new_room in ((humans, True), (humans, False), (pics, True), (pics, False)):
        for p in pool:
            path, room = _get(p, "path"), _get(p, "room")
            if len(out) >= n:
                return tuple(out)
            if path in out or (new_room and room in rooms):
                continue
            out.append(path)
            rooms.add(room)
    return tuple(out[:n])


def picture_label(room: Any) -> str:
    """'Living room': written on the picture's tile."""
    return str(room or "").replace("_", " ").capitalize()


def summary_tiles(key: str, pictures: list, collages: int) -> tuple:
    """((path, label), …): Gemini's key picture (sent alone, full size, with the text), then the pictures
    of `collages` mosaics of COLLAGE_TILES, in order (summary_pictures). Without a key picture, the
    first one picked takes its place."""
    by_path = {_get(p, "path"): p for p in pictures if _get(p, "path")}
    out = []
    for path in summary_pictures(key, pictures, 1 + collages * COLLAGE_TILES):
        p = by_path.get(path)
        out.append((path, picture_label(_get(p, "room")) if p is not None else ""))
    return tuple(out)


def collage_groups(items: list, per: int = COLLAGE_TILES) -> list[list]:
    """Consecutive groups of `per` (the last one shorter): one image each."""
    return [list(items[i:i + per]) for i in range(0, len(items), per)]


@dataclass(frozen=True)
class ReplayPost:
    t: float  # when the group would have got it (epoch)
    text: str
    images: tuple = ()


def replay_session(session: dict, cfg: Config) -> tuple[list[ReplayPost], str]:
    """What the alert groups would have got from an arm session (the sounds on, silent alarm off):
    (posts, why there are none)."""
    events = [e for e in (session.get("events") or []) if isinstance(e, dict)]
    trig = next((e for e in events if e.get("kind") == "alarm" and e.get("milestone") == "triggered"), None)
    if trig is None:
        return [], "the alarm never went off in this session"
    mode = trig.get("mode") or session.get("mode")
    if mode not in AWAY_MODES:
        return [], f"{mode}: the alert groups are only told while away or on vacation"
    wa, t0 = cfg.whatsapp, float(trig["t"])
    start = t0 + wa.start_after
    end = next((e for e in events if e.get("kind") == "alarm" and e.get("milestone") in ("disarmed", "rearmed")
                and float(e.get("t") or 0) > t0), None)
    t_end = float(end["t"]) if end else None
    if end is not None and t_end is not None and t_end < start:
        return [], (f"{end['milestone']} {t_end - t0:.0f} s after the alarm went off: the alert groups would have "
                    "heard nothing")
    posts = [ReplayPost(start, group_start_text(cfg))]
    summaries = [e for e in events if e.get("kind") == "summary" and t0 <= float(e.get("t") or 0)
                 and (t_end is None or float(e["t"]) <= t_end)]
    before = [e for e in summaries if float(e["t"]) <= start]
    for e in before[-1:] + [e for e in summaries if float(e["t"]) > start]:
        posts.append(ReplayPost(max(float(e["t"]), start),
                                summary_text(float(e.get("likelihood") or 0), str(e.get("text") or ""), cfg.language),
                                summary_tiles(str(e.get("image") or ""), list(e.get("pictures") or []),
                                              wa.summary_collages)))
    if end is not None and end.get("milestone") == "disarmed":
        posts.append(ReplayPost(t_end or start, disarmed_text(cfg, str(end.get("by") or ""))))
    return posts, ""


# --------------------------------------------------------------------------- health

def waha_health(lang: str, status: Optional[str], error: Optional[str] = None) -> tuple[bool, str]:
    """WAHA's session status (or why it couldn't be read) -> (ok, what to tell the owner, in `lang`).
    Only WORKING can send and receive: SCAN_QR_CODE means the account was unlinked (the Business app not
    opened for ~2 weeks, or removed from its linked devices)."""
    if error:
        return False, tr(lang, "whatsapp.health_unreachable", error=error[:120])
    if status == "WORKING":
        return True, tr(lang, "whatsapp.health_ok")
    if status == "SCAN_QR_CODE":
        return False, tr(lang, "whatsapp.health_unlinked")
    if status == "STARTING":
        return False, tr(lang, "whatsapp.health_starting")
    return False, tr(lang, "whatsapp.health_status", status=status or tr(lang, "whatsapp.health_absent"))


# --------------------------------------------------------------------------- WAHA HTTP client

def chat_summary(res: Any) -> dict:
    """WAHA's answer about a group (/groups/{id}) or a contact (/contacts) -> {name, members}: what the panel
    shows of each configured chat (members: None for a one-to-one chat)."""
    if not isinstance(res, dict):
        return {"name": "", "members": None}
    meta = res.get("groupMetadata")  # WEBJS nests the group; GOWS writes Go's field names (Name, Participants)
    low = {str(k).lower(): v for d in (meta if isinstance(meta, dict) else {}, res) for k, v in d.items()}
    name = next((low[k] for k in ("subject", "name", "pushname") if isinstance(low.get(k), str) and low[k]), "")
    parts = low.get("participants")
    return {"name": name, "members": len(parts) if isinstance(parts, list) else None}


class WahaError(Exception):
    pass


class Waha:
    """The few WAHA endpoints Vigie uses. `session` is an aiohttp.ClientSession (HA's)."""

    def __init__(self, http: Any, cfg: WhatsApp) -> None:
        self.http, self.cfg = http, cfg

    async def _call(self, method: str, path: str, json: Optional[dict] = None, timeout: float = 20) -> Any:
        import aiohttp  # only here: the core's tests don't need it

        try:
            async with self.http.request(method, f"{self.cfg.url}{path}", json=json,
                                         headers={"X-Api-Key": self.cfg.api_key, "Accept": "application/json"},
                                         timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                body = await resp.text()
                if resp.status >= 300:
                    raise WahaError(f"HTTP {resp.status}: {body[:200]}")
                try:
                    return await resp.json(content_type=None) if body else None
                except ValueError:
                    return body
        except (aiohttp.ClientError, TimeoutError) as err:
            raise WahaError(f"{type(err).__name__}: {err}") from err

    async def send_text(self, chat: str, text: str) -> None:
        await self._call("POST", "/api/sendText", {"session": self.cfg.session, "chatId": chat, "text": text})

    async def send_image(self, chat: str, data: bytes, filename: str, caption: str) -> None:
        await self._call("POST", "/api/sendImage", {
            "session": self.cfg.session, "chatId": chat, "caption": caption,
            "file": {"mimetype": "image/jpeg", "filename": filename, "data": base64.b64encode(data).decode()},
        }, timeout=60)

    async def session_status(self) -> Optional[str]:
        res = await self._call("GET", f"/api/sessions/{self.cfg.session}", timeout=10)
        return str(res.get("status")) if isinstance(res, dict) and res.get("status") else None

    async def chat_info(self, chat: str) -> dict:
        """A configured chat's name and member count (chat_summary)."""
        if chat.endswith("@g.us"):
            res = await self._call("GET", f"/api/{self.cfg.session}/groups/{chat}", timeout=10)
        else:
            res = await self._call("GET", f"/api/contacts?contactId={chat}&session={self.cfg.session}", timeout=10)
        return chat_summary(res)

    async def phone_of_lid(self, lid: str) -> Optional[str]:
        """A LID (WhatsApp's hidden id of a group member) -> its phone number, if WAHA knows it."""
        res = await self._call("GET", f"/api/{self.cfg.session}/lids/{lid.removeprefix('lid:')}@lid")
        pn = res.get("pn") if isinstance(res, dict) else None
        return normalize_phone(str(pn).split("@")[0]) if pn else None
