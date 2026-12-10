"""The panel's live images, pushed: every new camera image Vigie keeps in memory is announced to the
panels subscribed (`vigie/live/subscribe`), so a card shows it at once instead of asking every 3 s."""

from __future__ import annotations

import logging
from typing import Callable

__all__ = ["LiveHub"]

_LOGGER = logging.getLogger(__name__)

# (room, kind, epoch): a new image of that camera in memory
LiveListener = Callable[[str, str, float], None]


class LiveHub:
    """The listeners of new live images (one per subscribed panel). A listener that raises is
    logged and the others still get the image; one removed while an image is announced is skipped."""

    def __init__(self) -> None:
        self._listeners: list[LiveListener] = []

    def __len__(self) -> int:
        return len(self._listeners)

    def add(self, listener: LiveListener) -> Callable[[], None]:
        """Add a listener; returns the function that removes it (idempotent)."""
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def notify(self, room: str, kind: str, t: float) -> None:
        for listener in list(self._listeners):
            if listener not in self._listeners:
                continue
            try:
                listener(room, kind, t)
            except Exception:  # noqa: BLE001 - one broken panel never stops the others (or the capture)
                _LOGGER.exception("vigie: live image listener failed")
