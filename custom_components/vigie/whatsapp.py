"""WhatsApp: the alert groups and the visitor chats, through a WAHA bridge. Mixed into Vigie.

- Out: the engine's GroupPost commands (the alarm going off while away: start, pictures, sirens,
  end) and the incident summaries go to every alert group, only while the sounds are on and
  the silent alarm is off, a whole incident or none of it (core.GroupGate, applied in Vigie.handle);
  held while the sounds are off, they go to the owner's test chat if one is set.
- In: WAHA posts every message to a local HA webhook, signed (HMAC). Being in a configured chat is the
  permission: anyone in an alert group can disarm from it once it was told of the alarm; anyone in a
  visitor chat turns visitor mode on for a while / off. Every command is journalled with the sender's
  WhatsApp name and the last 4 digits of their number, and notified to the owner.
- Timed silent alarm / visitor mode: `silent_until` is in the Store; a timer turns it off (postponed
  by 10 min while the alarm is pending or going off), with a reminder 10 min before.

Pure logic: core/whatsapp.py. Behaviour: docs/whatsapp.md.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
import time
from collections import deque
from typing import Any, Optional

from aiohttp import web
from homeassistant.components import webhook
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_change
from homeassistant.util import dt as dt_util

from .util import day_stats
from .base import VigieBase
from .core import QUIET_OFF, QUIET_VISIT, VIGIE_ALARM, GroupPost
from .core.whatsapp import (
    ALERT,
    COLLAGE_TILES,
    TEST,
    VISITOR,
    Incoming,
    Waha,
    WahaError,
    authorize,
    disarm_ok,
    chat_kind,
    chats_of,
    collage_groups,
    disarmed_text,
    group_start_text,
    help_text,
    home_name,
    masked_jid,
    parse_command,
    parse_webhook,
    replay_session,
    summary_text,
    sender_label,
    sender_phone,
    state_text,
    verify_signature,
    visit_minutes,
    waha_health,
)
from .core import visit_end

_LOGGER = logging.getLogger(__name__)

T_SILENT_END = "wa_silent_end"
T_SILENT_REMIND = "wa_silent_remind"
REMIND_BEFORE = 600  # s
POSTPONE = 600  # s: the silent alarm / visitor mode doesn't end while the alarm is pending or going off


def _hhmm(ts: float) -> str:
    return dt_util.as_local(dt_util.utc_from_timestamp(ts)).strftime("%H:%M")



# Why the alert groups are held (_group_why_not; logged as is). Those with a label are shown to the test chat.
HELD_WA_OFF = "WhatsApp off"
HELD_NO_GROUP = "no alert group yet"
HELD_SILENT = "silent alarm"
HELD_SOUNDS_OFF = "sounds off"
HELD_TEST_LABELS = {HELD_SOUNDS_OFF: "whatsapp.held_sounds_off", HELD_NO_GROUP: "whatsapp.held_no_group"}


async def _wait_state(hass: HomeAssistant, entity: str, state: str, timeout: float) -> bool:
    """True once `entity` is in `state` (at once if it already is), False after `timeout` s."""
    st = hass.states.get(entity)
    if st is not None and st.state == state:
        return True
    reached = asyncio.Event()

    @callback
    def _changed(event: Event[EventStateChangedData]) -> None:
        new = event.data.get("new_state")
        if new is not None and new.state == state:
            reached.set()

    unsub = async_track_state_change_event(hass, [entity], _changed)
    try:
        async with asyncio.timeout(timeout):
            await reached.wait()
        return True
    except TimeoutError:
        return False
    finally:
        unsub()


class WhatsAppMixin(VigieBase):

    # ------------------------------------------------------------------ setup
    def _start_whatsapp(self) -> None:
        wa = self.cfg.whatsapp
        self.waha = Waha(async_get_clientsession(self.hass), wa) if wa.enabled else None
        self._wa_seen: deque = deque(maxlen=200)  # message ids handled (WAHA retries a webhook)
        self._wa_lids: dict[str, str] = {}  # lid -> phone (WAHA lookups; only the ones it knows)
        self._wa_lock = asyncio.Lock()  # one post at a time: the group gets them in order
        self._wa_disarmed_by: Optional[tuple[str, float]] = None  # (name, when): the group's "désarmée par"
        self._wa_end_asked = False  # "fin" during an alarm: visitor mode ends with it (quietly postponed)
        self._wa_checked_at = 0.0  # monotonic: the last health check (a failed send asks for one, rate-limited)
        if self.waha is not None:
            webhook.async_register(self.hass, "vigie", "Vigie WhatsApp", wa.webhook_id, self._wa_webhook,
                                   local_only=True, allowed_methods=("POST",))
            self._unsubs.append(lambda: webhook.async_unregister(self.hass, wa.webhook_id))

            @callback
            def _daily(_now: Any) -> None:  # 12:00, like the Drive test
                self._spawn(self.whatsapp_check(daily=True), "WhatsApp check")

            @callback
            def _started(_now: Any) -> None:
                self._spawn(self.whatsapp_check(), "WhatsApp check")

            self._unsubs.append(async_track_time_change(self.hass, _daily, hour=12, minute=0, second=0))
            self._unsubs.append(async_call_later(self.hass, 60, _started))  # once HA has started
        self._schedule_silent_end()

    # ------------------------------------------------------------------ health
    def _wa_count(self, ok: bool, error: str = "") -> None:
        s = day_stats(self.wa_stats, sent=0, failed=0)
        if ok:
            s["sent"] = s.get("sent", 0) + 1
            s["last_ok"] = time.time()
        else:
            s["failed"] = s.get("failed", 0) + 1
            s["last_error"] = {"t": time.time(), "error": error[:200]}
        self._save()

    async def whatsapp_check(self, manual: bool = False, daily: bool = False) -> bool:
        """WAHA's session status -> wa_stats; the owner is notified (phone, never WhatsApp) when it goes bad,
        and when it comes back. `manual`: the panel's button (the result is notified either way); `daily`:
        the noon check (a failure that lasts is notified again)."""
        if self.waha is None:
            return False
        self._wa_checked_at = time.monotonic()
        try:
            status, error = await self.waha.session_status(), None
        except WahaError as err:
            status, error = None, str(err)
        ok, text = waha_health(self.cfg.language, status, error)
        was_ok = self.wa_stats.get("ok")
        self.wa_stats.update({"ok": ok, "status": status, "status_text": text, "checked": time.time()})
        if ok:  # the configured chats as WhatsApp knows them (the panel lists them): a wrong id shows here
            self.wa_stats["chats"] = await self._chat_infos()
        self._save()
        self.refresh()
        if not ok and (was_ok is not False or manual or daily):
            await self._log(f"⚠️ WhatsApp: {text}", detail=False)
            await self._notify(self.cfg.t("whatsapp.down_title"), self.cfg.t("whatsapp.down", text=text),
                               {"level": "important"})
        elif ok and (was_ok is False or manual):
            await self._log("✅ WhatsApp: connected", detail=False)
            await self._notify(self.cfg.t("whatsapp.up_title"), self.cfg.t("whatsapp.up"))
        return ok

    async def _chat_infos(self) -> list[dict]:
        """Each configured chat: its kind, its id masked, its name and member count from WAHA, or the error."""
        out: list[dict] = []
        if self.waha is None:
            return out
        for kind in (ALERT, VISITOR, TEST):
            for chat in chats_of(self.cfg.whatsapp, kind):
                row = {"kind": kind, "id": masked_jid(chat)}
                try:
                    row.update(await self.waha.chat_info(chat))
                except WahaError as err:
                    row["error"] = str(err)[:120]
                out.append(row)
        return out

    def _group_why_not(self) -> Optional[str]:
        """Why the alert groups can't be posted to now (core.GroupGate), None if they can: only once the
        sirens are unmuted (phase 2), never with the silent alarm on (a visitor is in)."""
        if self.waha is None:
            return HELD_WA_OFF
        if not self.cfg.whatsapp.alert_chats:
            return HELD_NO_GROUP
        if self.quiet.silent:
            return HELD_SILENT
        return None if self.sounds_on else HELD_SOUNDS_OFF

    def _group_allowed(self) -> bool:
        """The alert groups were told of the incident in progress and get the rest of it."""
        inc = self.engine.group_incident
        return (self.drill is None and bool(inc) and self.engine.group_started and inc not in self._wa_gate.held
                and self._group_why_not() is None)

    def _group_messages(self, post: GroupPost) -> list[tuple[str, tuple]]:
        """What a post becomes in the chat: (text, pictures) messages. The start message is followed by the
        incident's latest summary if one came before it (the first one is ~25 s after the trigger)."""
        text = post.text
        if post.kind == "disarmed" and self._wa_disarmed_by:
            name, at = self._wa_disarmed_by
            if time.time() - at < 30:  # this disarm is the one asked on WhatsApp
                text = disarmed_text(self.cfg, f"{name} (WhatsApp)")
            self._wa_disarmed_by = None
        out = [(text, tuple(post.images))]
        last = self.last_summary or {}
        if post.kind == "start" and post.incident and last.get("incident") == post.incident:
            out.append((summary_text(float(last.get("likelihood") or 0), str(last.get("text") or ""), self.cfg.language),
                        tuple(last.get("group_images") or ())))
        return out

    async def _group_held(self, post: GroupPost, why: str) -> None:
        if self.waha is None:
            return
        await self._log(f"💬 alert groups: held ({why}): {post.text[:80]}")
        test = self.cfg.whatsapp.test_chat
        if why in HELD_TEST_LABELS and test:  # the owner sees what the group would get
            label = self.cfg.t(HELD_TEST_LABELS[why])
            self._spawn(self._wa_send_all(test, self._group_messages(post), self.cfg.t("whatsapp.held_prefix", label=label)),
                        "WhatsApp test-chat post")

    # ------------------------------------------------------------------ out
    async def _wa_send(self, chat: str, text: str, images: tuple = ()) -> bool:
        """One message and its pictures, the first image captioned with the text. `images`: local paths, or
        (path, label) pairs. The first picture goes alone, full size (the summary's key picture); the
        others as mosaics of COLLAGE_TILES stacked in one column, each labelled with its room. Logged on
        failure; never raises."""
        if self.waha is None or not chat:
            return False
        items = [(i, "") if isinstance(i, str) else (str(i[0]), str(i[1]) if len(i) > 1 else "") for i in images]
        async with self._wa_lock:
            try:
                sent_text = False
                groups = [items[:1], *collage_groups(items[1:])]
                for n, group in enumerate(groups):
                    if not group:
                        continue
                    data = None
                    if len(group) > 1:
                        name = f"vigie_{dt_util.now().strftime('%Y%m%d_%H%M%S')}_{n + 1}.jpg"
                        data = await self.hass.async_add_executor_job(_collage, group)  # skips unreadable files
                    else:
                        name = os.path.basename(group[0][0])
                        data = await self.hass.async_add_executor_job(_read_or_none, group[0][0])
                    if not data:
                        continue  # purged or unreadable: the others still go
                    await self.waha.send_image(chat, data, name, "" if sent_text else text)
                    sent_text = True
                if not sent_text:
                    await self.waha.send_text(chat, text)
                self._wa_count(True)
                return True
            except WahaError as err:
                _LOGGER.warning("vigie: WhatsApp send to %s failed: %s", chat, err)
                await self._log(f"💬 WhatsApp: sending failed ({err})", detail=False)
                self._wa_count(False, str(err))
                if time.monotonic() - self._wa_checked_at > 600:  # is the session itself down? (at most every 10 min)
                    self._spawn(self.whatsapp_check(), "WhatsApp check")
                return False

    async def _wa_send_all(self, chat: str, messages: list[tuple[str, tuple]], prefix: str = "") -> int:
        sent = 0
        for text, images in messages:
            sent += await self._wa_send(chat, prefix + text, images)
        return sent

    async def group_post(self, cmd: GroupPost) -> None:
        chats = self.cfg.whatsapp.alert_chats
        for text, images in self._group_messages(cmd):
            sent = [await self._wa_send(chat, text, images) for chat in chats]
            if any(sent):
                where = "alert group" if len(chats) == 1 else f"alert groups ({sum(sent)}/{len(chats)})"
                await self._log(f"💬 {where}: {text[:120]}" + (f" (+ {len(images)} pictures)" if images else ""))

    async def whatsapp_simulate(self, session_id: Optional[str]) -> None:
        """To the test chat: what the alert groups would have got from an arm session (the given one,
        else the latest that went off), at the sounds on and the silent alarm off. With no such session: a
        live run (start message, a summary of the last 15 min, the disarm message)."""
        wa = self.cfg.whatsapp
        if not wa.test_chat:
            await self._log("🧪 WhatsApp simulation: no whatsapp.test_chat", detail=False)
            return
        session = (self.sessions.get_session(session_id) if session_id else
                   next((s for s in reversed(self.sessions.sessions) if s.get("triggered")), None))
        if session_id and session is None:
            await self._wa_send(wa.test_chat, self.cfg.t("whatsapp.sim_unknown", id=session_id))
            return
        if session is not None:
            posts, why = replay_session(session, self.cfg)
            if not posts:
                await self._wa_send(wa.test_chat, self.cfg.t("whatsapp.sim_nothing", id=session.get("id"), why=why))
                return
            await self._wa_send(wa.test_chat, self.cfg.t("whatsapp.sim_posts", id=session.get("id"), n=len(posts)))
            t0 = posts[0].t - wa.start_after
            for post in posts:
                d = int(post.t - t0)
                await self._wa_send(wa.test_chat, f"🧪 [+{d // 60}:{d % 60:02d}] {post.text}", post.images)
            await self._log(f"🧪 WhatsApp simulation of {session.get('id')}: {len(posts)} messages", detail=False)
            return
        # Live: nothing has gone off yet
        await self._wa_send(wa.test_chat, self.cfg.t("whatsapp.sim_live"))
        await self._wa_send(wa.test_chat, "🧪 " + group_start_text(self.cfg))
        before = self.last_summary
        await self.summarize(f"test_{dt_util.now().strftime('%Y%m%d_%H%M%S')}", test=True)
        last = self.last_summary
        if last and last is not before:
            await self._wa_send(wa.test_chat, "🧪 " + summary_text(float(last.get("likelihood") or 0),
                                                                  str(last.get("text") or ""), self.cfg.language),
                                tuple(last.get("group_images") or ()))
        else:
            await self._wa_send(wa.test_chat, self.cfg.t("whatsapp.sim_no_summary"))
        await self._wa_send(wa.test_chat, "🧪 " + disarmed_text(self.cfg))
        await self._log("🧪 WhatsApp simulation (live)", detail=False)

    async def whatsapp_test(self, which: str) -> None:
        """One test message to every chat of a kind (alert, visitor, test)."""
        chats = chats_of(self.cfg.whatsapp, which)
        sent = [await self._wa_send(chat, self.cfg.t("whatsapp.test_message", home=home_name(self.cfg))) for chat in chats]
        ok = bool(sent) and all(sent)
        await self._log(f"🧪 WhatsApp test to the {which} chat: {'sent' if ok else 'FAILED'}", detail=False)
        await self._notify("🧪 WhatsApp", self.cfg.t("whatsapp.test_sent" if ok else "whatsapp.test_failed", which=which))

    # ------------------------------------------------------------------ in
    async def _wa_webhook(self, hass: HomeAssistant, webhook_id: str, request: web.Request) -> web.Response:
        body = await request.read()
        if not verify_signature(self.cfg.whatsapp.hmac_key, body, request.headers.get("X-Webhook-Hmac"),
                                request.headers.get("X-Webhook-Hmac-Algorithm")):
            _LOGGER.warning("vigie: WhatsApp webhook with a bad or missing signature, ignored")
            return web.Response(status=401)
        try:
            msg = parse_webhook(json.loads(body), self.cfg.whatsapp.session)
        except ValueError:
            return web.Response(status=400)
        if msg is None or (msg.id and msg.id in self._wa_seen):
            return web.Response(status=200)
        if msg.id:
            self._wa_seen.append(msg.id)
        self.wa_stats["last_in"] = time.time()  # the proof that the webhook path works (any chat)
        if chat_kind(self.cfg.whatsapp, msg.chat) or msg.chat.endswith("@lid"):
            self._spawn(self._wa_message(msg), "WhatsApp message")
        elif parse_command(msg.text, self.cfg.language) is not None:
            # A command in a chat that isn't configured: journalled, so a wrong or changed chat id shows
            # (conversations elsewhere are not: Vigie's number may be in other chats).
            self._spawn(self._log(f"💬 WhatsApp: «{msg.text[:40]}» in a chat that isn't configured "
                                  f"({masked_jid(msg.chat)}) ignored", detail=False), "WhatsApp log")
        return web.Response(status=200)

    async def _wa_phone(self, jid: str) -> str:
        """A jid -> its phone number; a LID (WhatsApp's hidden id) is asked to WAHA, else 'lid:<id>'. Needed
        to recognise the test chat when WhatsApp shows the owner's private chat by its LID."""
        phone = sender_phone(jid)
        if phone.startswith("lid:") and self.waha is not None:
            if phone not in self._wa_lids:
                try:
                    number = await self.waha.phone_of_lid(phone)
                except WahaError as err:
                    _LOGGER.warning("vigie: WhatsApp LID lookup failed: %s", err)
                    return phone  # not cached: tried again next time
                if not number:
                    return phone  # WAHA doesn't know it yet: not cached either (tried again next time)
                self._wa_lids[phone] = number
            return self._wa_lids[phone]
        return phone

    async def _wa_message(self, msg: Incoming) -> None:
        cmd = parse_command(msg.text, self.cfg.language)
        if cmd is None:
            return  # conversation: not for Vigie
        wa = self.cfg.whatsapp
        if msg.chat.endswith("@lid"):  # a private chat shown by its LID: the configured id is the number's
            number = await self._wa_phone(msg.chat)
            if not number.startswith("lid:"):
                msg = dataclasses.replace(msg, chat=f"{number}@c.us",
                                          sender=msg.sender if msg.sender != msg.chat else f"{number}@c.us")
        why = authorize(wa, msg.chat, cmd)
        kind = chat_kind(wa, msg.chat)
        name = sender_label(msg.name, await self._wa_phone(msg.sender))
        if why or kind is None:
            await self._log(f"💬 WhatsApp: «{msg.text[:40]}» from {name} ignored: {why}", detail=False)
            return
        reply = lambda text: self._wa_send(msg.chat, text)  # noqa: E731
        await self._log(f"💬 WhatsApp: {name} ({kind} chat): «{msg.text[:40]}»", detail=False)
        if cmd.name == "help":
            await reply(help_text(self.cfg, kind))
        elif cmd.name == "status":
            await reply(self._wa_status())
        elif cmd.name == "disarm" and self.drill is not None and kind != ALERT:
            await self.drill_stop(f"« stop » on WhatsApp ({name})")  # a rehearsal: its stop path, for real
            await reply(self.cfg.t("whatsapp.drill_stopped"))
        elif cmd.name == "disarm":
            if not disarm_ok(kind, self.engine.state, self._group_allowed()):
                if kind == ALERT:  # their chat: never an answer, only the journal
                    await self._log(f"💬 WhatsApp: «{msg.text[:40]}» from {name} in an alert group ignored: "
                                    "the groups weren't told of an alarm in progress", detail=False)
                else:
                    await reply(self.cfg.t("whatsapp.nothing_to_disarm"))
                return
            await self._wa_disarm(name, reply)
        elif cmd.name == "visit":
            minutes = visit_minutes(wa, cmd.minutes)
            until = time.time() + minutes * 60
            self._wa_end_asked = False
            # A visit: its reminder and end go to this chat; the owner is notified by set_quiet.
            if not await self.set_quiet(QUIET_VISIT, until=until, chat=msg.chat, source=f"WhatsApp, {name}"):
                await reply(self.cfg.t("whatsapp.visit_disarmed"))
                return
            await reply(self.cfg.t("whatsapp.visitor_on", until=_hhmm(self.quiet.until or until)))
        elif cmd.name == "visit_off":
            if not self.quiet.silent:
                await reply(self.cfg.t("whatsapp.mode_not_on", word=self._mode_word()))
                return
            if self.engine.state in ("pending", "triggered"):
                # The visitor's own visit set the alarm off (visitor mode never disarms): ending it now would
                # start the sirens on them. It ends with the alarm instead.
                self._wa_end_asked = True
                self._postpone_silent(60)
                await reply(self.cfg.t("whatsapp.mode_end_with_alarm", word=self._mode_word()))
                await self._notify("💬 WhatsApp", self.cfg.t("whatsapp.mode_end_with_alarm_notify", name=name,
                                                             word=self._mode_word()))
                return
            word = self._mode_word()
            await self.set_quiet(QUIET_OFF, exit_delay=self.quiet.visit, source=f"WhatsApp, {name}")
            await reply(self.cfg.t("whatsapp.mode_over", Word=word.capitalize()))
            await self._notify("💬 WhatsApp", self.cfg.t("whatsapp.mode_over_notify", name=name, word=word))

    def _mode_word(self) -> str:
        """« mode visiteur » or « mode alarme silencieuse », for the texts."""
        return self.cfg.t("whatsapp.word_visitor" if self.quiet.visit else "whatsapp.word_silent")

    def _wa_status(self) -> str:
        st = self.hass.states.get(VIGIE_ALARM)
        state = st.state if st is not None else "unknown"
        out = self.cfg.t("whatsapp.status", state=state_text(self.cfg.language, state))
        if self.quiet.silent:
            word = self._mode_word().capitalize()
            out += (self.cfg.t("whatsapp.status_mode_until", Word=word, until=_hhmm(self.quiet.until))
                    if self.quiet.until else self.cfg.t("whatsapp.status_mode", Word=word))
        return out

    async def _wa_disarm(self, name: str, reply: Any) -> None:
        group_answers = self._group_allowed()  # the groups' own "✅ Alarme désarmée" will say who
        self._wa_disarmed_by = (name, time.time()) if group_answers else None
        await self._log(f"🔓 disarmed from WhatsApp by {name}", detail=False)
        await self._notify(self.cfg.t("whatsapp.disarm_notify_title"), self.cfg.t("whatsapp.disarm_notify", name=name),
                           {"level": "important"})
        try:
            await self.alarm_request("disarm", by=f"{name} (WhatsApp)")
        except Exception as err:  # noqa: BLE001 - told to the person who asked
            _LOGGER.error("vigie: WhatsApp disarm failed: %s", err)
        if not await _wait_state(self.hass, VIGIE_ALARM, "disarmed", 10):
            self._wa_disarmed_by = None
            await reply(self.cfg.t("whatsapp.disarm_failed"))
            await self._notify(self.cfg.t("whatsapp.disarm_failed_title"),
                               self.cfg.t("whatsapp.disarm_failed_notify", name=name), {"level": "important"})
        elif not group_answers:  # a countdown, or the incident's posts held: answer here
            await reply(disarmed_text(self.cfg, name))

    # ------------------------------------------------------------------ timed silent alarm / visitor mode
    def _postpone_silent(self, seconds: float) -> None:
        """The silent alarm now ends in `seconds` (an alarm is running: it can't end yet)."""
        self.quiet.until = time.time() + seconds
        self._save(1)
        self._schedule_silent_end()

    def _schedule_silent_end(self) -> None:
        """(Re)arm the end and reminder timers from `silent_until` (also after a restart). Every change
        of the end comes through here: binary_sensor.vigie_silent_alarm is refreshed."""
        self.refresh()
        for name in (T_SILENT_END, T_SILENT_REMIND):
            self._cancel(name)
        until = self.quiet.until
        if until is None:
            return
        left = until - time.time()

        @callback
        def _end(_now: Any) -> None:
            self._timers.pop(T_SILENT_END, None)
            self._spawn(self._silent_expired(), "silent alarm end")

        @callback
        def _remind(_now: Any) -> None:
            self._timers.pop(T_SILENT_REMIND, None)
            self._spawn(self._wa_send(
                self.quiet.chat,
                self.cfg.t("whatsapp.mode_reminder", word=self._mode_word(), until=_hhmm(until))),
                "silent alarm reminder")

        self._timers[T_SILENT_END] = async_call_later(self.hass, max(1.0, left), _end)
        if left > REMIND_BEFORE + 300:
            self._timers[T_SILENT_REMIND] = async_call_later(self.hass, left - REMIND_BEFORE, _remind)

    async def _visit_expired(self, chat: str) -> None:
        """A visit's planned end came (core/visit.py): later if someone moved since (at most its ceiling),
        else it ends and the house is armed again at once (nobody seen for `visitors.idle`)."""
        now, idle, t = time.time(), self.cfg.visitors.idle, self.cfg.t
        last = self.engine.visit_last
        asked = self.quiet.asked if self.quiet.asked is not None else now
        ceiling = self.quiet.ceiling if self.quiet.ceiling is not None else now
        due = visit_end(asked, last, idle, ceiling)
        if due > now + 1:
            self.quiet.until = due
            self._save(1)
            self._schedule_silent_end()
            await self._log(f"🤫 visit: activity {round((now - last) / 60)} min ago, now ends at {_hhmm(due)} at "
                            f"the earliest (at the latest {_hhmm(ceiling)})")
            await self._wa_send(chat, t("whatsapp.visit_extended", until=_hhmm(due)))
            return
        if now >= ceiling - 1 and last + idle > now:
            why = t("journal.visit_why_limit")
        elif asked + 1 >= last + idle:
            why = t("journal.visit_why_asked")
        else:
            why = t("journal.visit_why_idle", minutes=round(idle / 60))
        word = self._mode_word().capitalize()
        await self.set_quiet(QUIET_OFF, source=why)
        await self._wa_send(chat, t("whatsapp.mode_over", Word=word))

    async def visit_not_expected(self) -> None:
        """The owner's « Pas prévu → alarme » on the visit's notification: the visit ends, the alarm goes off."""
        if not self.quiet.visit:
            return
        t = self.cfg.t
        await self.set_quiet(QUIET_OFF, source=t("journal.visit_why_not_expected"))
        await self.alarm_request("trigger", reason=t("journal.visit_alarm_reason"))

    async def _silent_expired(self) -> None:
        if not self.quiet.silent or self.quiet.until is None or self.quiet.until > time.time() + 1:
            return
        chat = self.quiet.chat  # the chat that asked for it ("": the panel, nothing to message)
        if self.quiet.visit:
            await self._visit_expired(chat)
            return
        if self.engine.state in ("pending", "triggered") and self._wa_end_asked:
            self._postpone_silent(60)  # "fin" was asked: quietly, as soon as the alarm is over
            return
        if self.engine.state in ("pending", "triggered"):
            # Ending it now would start the sirens on whoever is inside: 10 more minutes, and say so.
            self._postpone_silent(POSTPONE)
            word = self._mode_word()
            await self._log(f"🤫 {word} due to end during an alarm: postponed by 10 min", detail=False)
            await self._wa_send(chat, self.cfg.t("whatsapp.mode_postponed", word=word,
                                                   until=_hhmm(self.quiet.until)))
            await self._notify(self.cfg.t("whatsapp.mode_postponed_title", Word=word.capitalize()),
                               self.cfg.t("whatsapp.mode_postponed_notify"), {"level": "important"})
            return
        asked, self._wa_end_asked = self._wa_end_asked, False
        word = self._mode_word().capitalize()
        await self.set_quiet(QUIET_OFF)
        await self._wa_send(chat, self.cfg.t("whatsapp.mode_over", Word=word))
        await self._notify(self.cfg.t("whatsapp.mode_over_title", Word=word),
                           self.cfg.t("whatsapp.mode_over_asked" if asked else "whatsapp.mode_over_timeout"))


TILE = (1080, 608)  # one picture of a mosaic: phone width, 16:9 like the cameras' frames
GAP = 8


def _collage(items: list[tuple[str, str]]) -> Optional[bytes]:
    """Up to 4 pictures stacked in one column (a tall JPEG, read on a phone), each labelled bottom-left
    with its room. None if none of them can be read."""
    import io

    from PIL import Image, ImageDraw, ImageFont, ImageOps

    tiles = []
    for path, label in items[:COLLAGE_TILES]:
        try:
            with Image.open(path) as src:
                tiles.append((ImageOps.contain(ImageOps.exif_transpose(src).convert("RGB"), TILE), label))
        except (OSError, ValueError):
            continue
    if not tiles:
        return None
    tw, th = TILE
    canvas = Image.new("RGB", (tw, th * len(tiles) + GAP * (len(tiles) - 1)), (18, 18, 18))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=40)
    for i, (im, label) in enumerate(tiles):
        y0 = i * (th + GAP)
        canvas.paste(im, ((tw - im.width) // 2, y0 + (th - im.height) // 2))
        if label:
            box = draw.textbbox((0, 0), label, font=font)
            bw, bh = box[2] - box[0] + 24, box[3] - box[1] + 16
            draw.rectangle((12, y0 + th - bh - 12, 12 + bw, y0 + th - 12), fill=(0, 0, 0))
            draw.text((24, y0 + th - bh - 12 + 8 - box[1]), label, font=font, fill=(255, 255, 255))
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=85)
    return out.getvalue()


def _read_or_none(path: str) -> Optional[bytes]:
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None
