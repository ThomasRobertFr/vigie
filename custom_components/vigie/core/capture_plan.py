"""The capture's timing (capture.py), without Home Assistant.

- An image every `capture.every` s per camera; every (hd_every / every)-th one is an HD frame
  (`hd_slot_every`). Cameras are staggered over the interval; their HD frames may run at once.
- Once the alarm goes off, each camera's slots are re-timed (`retime`) so that an HD frame starts 4 s
  before each camera check round (0.5 s earlier per camera before it): every check gets an HD frame
  under 10 s old.
- A person check takes its frames from the capture only when the capture is dense enough
  (`capture_feeds_person_check`).
"""

from __future__ import annotations

__all__ = ["hd_slot_every", "retime", "capture_feeds_person_check"]


def capture_feeds_person_check(every: float, frames: int, window: float) -> bool:
    """Whether a person check can take its `frames` images from the capture (one every `every` s) within
    `window` s around the detection. Else it takes its own direct images: with a sparse capture
    (e.g. every 10 s) the window would hold one picture instead of a sequence."""
    return every * (max(frames, 1) - 1) <= window


def hd_slot_every(every: float, hd_every: float) -> int:
    """Every how many image slots of a camera is an HD frame (the others are direct images):
    hd_every / every, rounded, at least 1 (every slot HD)."""
    if every <= 0:
        raise ValueError("every must be positive")
    return max(1, round(hd_every / every))


def retime(now: float, target: float, every: float, k: int) -> tuple[float, int]:
    """A camera's slots re-timed so that an HD frame starts at `target` (or the last HD slot before it, if
    it is more than one HD period away): (the next slot, its number), the slot numbered n being an HD frame
    when n % k == k - 1. The next slot is at most `every` s away."""
    while target - every * k > now:
        target -= every * k
    back = max(0, int((target - now) // every))
    return target - back * every, k - 1 - back % k
