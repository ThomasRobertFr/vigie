"""The visitor card: an HA event (`vigie_nfc_visitor`) that starts a visit. Mixed into Vigie.

Typically an NFC card tapped on a phone left in the entrance, whose automation fires the event. It starts a
**visit** (journal.set_quiet) that lasts while someone moves (core/visit.py), never the plain silent alarm:
it never disarms; doors and people are recorded, never a countdown. A tap during the countdown or the alarm
stops it (the visitor set it off). The owner is notified at every tap, with « Pas prévu → alarme ».

Security: the card proves nothing by itself. Whoever can fire the event gets a visit:
any HA user (an admin from anywhere, any user's phone app), and anyone who can use the phone that reads
the card. The owner's notification is the safeguard.
"""

from __future__ import annotations

import time
from typing import Optional

from homeassistant.core import Event, callback
from homeassistant.util import dt as dt_util

from .base import VigieBase
from .core import CARD_DEBOUNCE, QUIET_VISIT


def _hhmm(ts: float) -> str:
    return dt_util.as_local(dt_util.utc_from_timestamp(ts)).strftime("%H:%M")


class CardMixin(VigieBase):
    @callback
    def _on_card(self, event: Event) -> None:
        self.hass.async_create_task(self.card_tapped(event.context.user_id))

    async def card_tapped(self, user_id: Optional[str] = None) -> None:
        now = time.time()
        if now - self._card_at < CARD_DEBOUNCE:  # one tap can be read twice
            return
        self._card_at = now
        user = await self.hass.auth.async_get_user(user_id) if user_id else None
        name = user.name if user is not None and user.name else ""
        await self.start_visit("💳 NFC card tapped on the wall iPhone" + (f" ({name})" if name else ""),
                               self.cfg.t("journal.source_card_named", name=name) if name
                               else self.cfg.t("journal.source_card"))

    async def start_visit(self, who: str, source: str, until: Optional[float] = None) -> bool:
        """A visit (the NFC card, Google Home « désarmer », a visitor's code at the keypad): until `until` at
        least (None: as long as there is activity, core/visit.py). A visit going on is asked again: its end never
        comes nearer, its chat (a visitor chat's reminder and end) is kept. Only while the alarm is on: False
        when refused (set_quiet journals why); the owner is notified by set_quiet."""
        now = time.time()
        await self._log(f"{who}: visit" + (f" until {_hhmm(until)} at least" if until else ", while someone moves")
                        + (" (already going on)" if self.quiet.visit else ""), detail=False)
        self._wa_end_asked = False
        return await self.set_quiet(QUIET_VISIT, until=until or now, chat=self.quiet.chat if self.quiet.visit else "",
                                    source=source)
