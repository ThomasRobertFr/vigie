"""Alarm rehearsal ("drill"): a whole away alarm through the live engine, the real alarm staying disarmed. Mixed into Vigie.

Started from the Vigie tools panel (`vigie.drill`), only while the alarm is disarmed. The engine is fed
disarmed → arming → armed away → triggered (no countdown), and runs as in a real alarm: camera
checks every 30 s, the capture, the summaries, the alert groups' start message 30 s in. Only the
commands of core.DRILL_ALLOWED are carried out (the shutters open, so the pictures aren't black);
sirens, speech, blinds, lights, LEDs and any arming or disarming are held back and journalled.
What the alert groups would get goes to the owner's test chat, and every phone notification is
marked 🧪 (Vigie._notify). The incident is `drill_<date>_<time>` (its capture and Drive folders too).

It ends after its duration (`drill_stop`), with the panel's Stop, or at once on anything real: an
an arm, disarm or trigger request, the person tracker (a departure must arm the house), a scheduled night arming
or wake (`_drill_abort`, from the listeners). The engine is then disarmed as after a real alarm
(the shutters close again) and the real event is handled normally. Nothing of the drill is saved as
an incident in progress; a restart during a drill closes the shutters it opened.
"""

from __future__ import annotations

import asyncio

import logging
import time
from typing import Any, Optional

from homeassistant.core import callback
from homeassistant.helpers.event import async_call_later

from .base import VigieBase
from .core import ARMED_AWAY, ARMING, DISARMED, TRIGGERED, Command, Privacy, split_drill

_LOGGER = logging.getLogger(__name__)

T_DRILL = "drill_end"
DRILL_MINUTES = (2, 10)  # allowed duration


class DrillMixin(VigieBase):

    def _start_drill(self) -> None:
        """At startup: a drill interrupted by a restart left the shutters open; close them once HA runs."""
        if not self._drill_leftover:
            return
        left = self._drill_leftover

        @callback
        def _close(_now: Any) -> None:
            if self.engine.state != DISARMED:
                return  # armed meanwhile: the arming opened them anyway
            self._drill_close_shutters(left.get("private"))
            self._drill_leftover = None  # forgotten only once done: another restart before then still closes them
            self._save(1)
            self._spawn(self._log("🧪 drill interrupted by a restart: shutters closed again", detail=False), "drill log")

        self._unsubs.append(async_call_later(self.hass, 60, _close))

    def strong_models(self) -> tuple:
        """The models of the alarm checks, double checks and summaries: the strong models, or the fast ones during
        a rehearsal started with `cheap` (a test of the rhythm, not of the verdicts)."""
        if self.drill is not None and self.drill.get("cheap") and self.cfg.vision.fast:
            return self.cfg.vision.fast
        return self.cfg.vision.strong

    async def drill_start(self, minutes: int = 3, cheap: bool = False) -> None:
        why = ("a drill is already running" if self.drill is not None
               else "the alarm isn't disarmed" if self.engine.state != DISARMED
               else "an incident's capture is running" if self.incident_capture() is not None else "")
        if why:
            await self._log(f"🧪 drill refused: {why}", detail=False)
            await self._notify(self.cfg.t("journal.drill_refused_title"), why)
            return
        minutes = max(DRILL_MINUTES[0], min(DRILL_MINUTES[1], int(minutes)))
        e = self.engine
        private = [c.key for c in self.cfg.privacy if (s := self.hass.states.get(c.switch)) and s.state == "on"]
        self.drill = {"started": time.time(), "until": time.time() + minutes * 60, "minutes": minutes,
                      "disarmed_at": e.disarmed_at, "incident": None, "cheap": cheap, "private": private}
        e.id_prefix = "drill_"
        await self._log(f"🧪 drill: a {minutes}-min away alarm rehearsal, the real alarm disarmed (sirens, speech, blinds, "
                        "lights and arming held back; WhatsApp to the test chat)"
                        + (f"; cheap models: {', '.join(self.cfg.vision.fast)}" if cheap else ""), detail=False)
        await self._notify(self.cfg.t("journal.drill_start_title"), self.cfg.t("journal.drill_start", minutes=minutes))
        cmds: list[Command] = []
        for old, new in ((DISARMED, ARMING), (ARMING, ARMED_AWAY), (ARMED_AWAY, TRIGGERED)):
            cmds += e.alarm_changed(old, new, {"arm_mode": ARMED_AWAY})
        self.drill["incident"] = e.incident

        @callback
        def _end(_now: Any) -> None:
            self._timers.pop(T_DRILL, None)
            self._drill_end("time over")

        self._timers[T_DRILL] = async_call_later(self.hass, minutes * 60, _end)
        self._save(1)
        self.refresh()
        await self.handle(cmds)

    async def drill_stop(self, reason: str = "stopped") -> None:
        task = self._drill_end(reason)
        if task is not None:
            await task

    @callback
    def _drill_abort(self, why: str) -> None:
        """Something real happened during a drill: end it at once, so the real event that follows finds the
        engine disarmed, as the house is."""
        self._drill_end(f"aborted: {why}")

    @callback
    def _drill_end(self, reason: str) -> Optional[asyncio.Task]:
        """End the drill now (synchronously: the engine is disarmed, its commands computed while still
        filtered), then carry out its end and report in the background (the returned task)."""
        if self.drill is None:
            return None
        run = self._drill_end_commands()
        d = self._drill_clear()

        async def _finish() -> None:
            await self.handle(run)
            await self._drill_report(d, reason)

        return self._spawn(_finish(), "drill end")

    def _drill_end_commands(self) -> list[Command]:
        """The engine disarmed as after a real alarm, filtered. Its privacy request (the shutters close) is made
        here, synchronously: a real event handled right after (an arming that opens them) must come later, since
        the latest privacy request wins."""
        e = self.engine
        run = self._drill_filter(e.alarm_changed(TRIGGERED, DISARMED, {}) if e.state == TRIGGERED else [])
        if any(isinstance(c, Privacy) for c in run):
            self._drill_close_shutters((self.drill or {}).get("private"))
        return [c for c in run if not isinstance(c, Privacy)]

    def _drill_close_shutters(self, private: Optional[list]) -> None:
        """The end of a drill, as a disarm: every camera closes with house privacy on. Those that were private
        when it started (made private by hand) close again too, whatever house privacy says."""
        self.request_privacy(True, False)
        if private:
            self.request_privacy(True, False, rooms=list(private))

    def _drill_clear(self) -> dict:
        d = self.drill or {}
        self.drill = None
        self.engine.id_prefix = "incident_"
        self.engine.disarmed_at = d.get("disarmed_at")  # a drill isn't a disarm (the entrance light's 10 min)
        self._cancel(T_DRILL)
        self._save(1)
        self.refresh()
        return d

    async def _drill_report(self, d: dict, reason: str) -> None:
        mins = (time.time() - float(d.get("started") or time.time())) / 60
        await self._log(f"🧪 drill {d.get('incident')} over ({reason}) after {mins:.1f} min", detail=False)
        await self._notify(self.cfg.t("journal.drill_over_title"),
                           self.cfg.t("journal.drill_over", reason=reason, minutes=mins, incident=d.get('incident')))

    def _drill_filter(self, cmds: list[Command]) -> list[Command]:
        """During a drill: only core.DRILL_ALLOWED runs; the alert groups' posts go to the test chat."""
        run, posts, held = split_drill(cmds)
        test = self.cfg.whatsapp.test_chat
        for post in posts:
            if test and self.waha is not None:
                self._spawn(self._wa_send_all(test, self._group_messages(post),
                                              self.cfg.t("journal.drill_group_prefix")),
                            "drill WhatsApp post")
            else:
                self._spawn(self._log(f"🧪 drill, alert groups' post (no test chat): {post.text[:80]}"), "drill log")
        if held:
            names = ", ".join(sorted({type(c).__name__ for c in held}))
            self._spawn(self._log(f"🧪 drill, held back: {names}"), "drill log")
        return run

    def drill_state(self) -> Optional[dict]:
        return None if self.drill is None else {k: self.drill.get(k) for k in ("started", "until", "minutes", "incident",
                                                                                "private")}
