"""The visitor card: an HA event `vigie_nfc_visitor` (typically fired by a phone's NFC automation when a
card is tapped) starts a **visit** (card.py, core/visit.py for how long). Not the plain silent alarm: the
visit is expected, so the cameras are trusted (no Gemini check, no alert); it never disarms the alarm."""

from __future__ import annotations

__all__ = ["CARD_EVENT", "CARD_DEBOUNCE"]

CARD_EVENT = "vigie_nfc_visitor"

CARD_DEBOUNCE = 10.0  # s: one tap can be read twice
