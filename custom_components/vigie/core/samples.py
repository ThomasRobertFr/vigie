"""Test notifications: one sample of each kind of phone notification Vigie sends (no I/O).

The Vigie tools panel sends one to the owner's phone to see how it looks and sounds. Each sample keeps
the real one's wording and options (priority, the alarm channel, a picture) but is marked as a test:
"🧪" in the title, its own tag (a real notification is never replaced or cleared by a test), and
buttons whose actions nothing reacts to (the real countdown buttons disarm or arm away).
"""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from typing import Callable, Optional

from .commands import Notify
from .const import ACTION_ARM_AWAY, ACTION_DISARM
from .lang import tr

TEST_ACTIONS = {ACTION_DISARM: "VIGIE_TEST_DISARM", ACTION_ARM_AWAY: "VIGIE_TEST_ARM_AWAY"}
ALARM = {"level": "alarm"}  # core/notify.py

WITH_PICTURE = {"person_detected", "human_seen", "summary", "llm_down", "visit_person"}


def sample_kinds(lang: str) -> dict[str, str]:
    """key -> what the panel shows, in `lang`; "(photo)": the sample carries the latest picture."""
    return {k: tr(lang, f"engine.sample_kind_{k}") for k in KINDS}


def notification_sample(kind: str, countdown: Notify, room: Optional[str] = None, label: Optional[str] = None,
                        *, lang: str) -> Notify:
    """The sample of `kind`. `countdown`: the engine's real countdown notification (its wording). `lang`:
    the house's language (Config.language)."""
    t = partial(tr, lang)
    if label is None:
        label = t("engine.sample_door")
    if not room:
        room = t("engine.sample_room")
    if kind == "countdown":
        n = countdown
        data = {**n.data, "actions": [{**a, "action": TEST_ACTIONS.get(a["action"], "VIGIE_TEST")}
                                      for a in n.data.get("actions", [])]}
    else:
        n, data = _SAMPLES[kind](t, room, label)
    data = {**data, "tag": f"vigie_test_{kind}"}
    data.pop("timeout", None)  # a test stays until it is seen
    return replace(n, title="🧪 " + n.title, data=data)


def _n(title: str, message: str, data: dict) -> tuple[Notify, dict]:
    return Notify(title, message, data), data


T = Callable[..., str]
# The engine's keys where the real notification is the engine's (the same wording), engine.sample_* for the rest.
_SAMPLES: dict[str, Callable[[T, str, str], tuple[Notify, dict]]] = {
    "person_detected": lambda t, room, _l: _n(
        t("engine.person_title", room=room),
        t("engine.llm_confirmed_body", models="gemini-4-hydrogen", description=t("engine.sample_llm_description")),
        {"level": "important"}),
    "human_seen": lambda t, room, _l: _n(t("engine.human_title", room=room),
                                         t("engine.sample_human_seen_body", room=room), ALARM),
    "summary": lambda t, _r, _l: _n(t("engine.sample_summary_title"), t("engine.sample_summary_body"),
                                    {**ALARM, "url": "/vigie"}),
    "changes": lambda t, room, _l: _n(t("engine.changes_title", rooms=room),
                                      t("engine.changes_item", room=room, text=t("engine.sample_changes_text")),
                                      {"level": "alarm"}),
    "sustain": lambda t, _r, label: _n(t("engine.sustain_title"),
                                       t("engine.sustain_body", what=t("engine.sign_open", label=label)),
                                       {"level": "important"}),
    "sirens_stopped": lambda t, _r, _l: _n(t("engine.sirens_stopped_title"),
                                           t("engine.sirens_stopped_body", minutes=5), {}),
    "camera_lost": lambda t, room, _l: _n(t("engine.camera_lost_title", name=room),
                                          t("engine.sample_camera_lost_body"), {"level": "important"}),
    "internet": lambda t, _r, _l: _n(t("engine.internet_title"), t("engine.internet_body", s=60), {}),
    "bypass": lambda t, _r, label: _n(t("engine.bypass_title"), t("engine.bypass_body", labels=label),
                                      {"level": "important"}),
    "garden": lambda t, _r, _l: _n(t("engine.garden_title"), t("engine.sample_garden_body"), {"level": "important"}),
    "muted": lambda t, _r, _l: _n(t("engine.sample_muted_title"), t("engine.sample_muted_body"), {"level": "low"}),
    "llm_down": lambda t, room, _l: _n(t("engine.llm_down_title", room=room), t("engine.sample_llm_down_body"),
                                       {"level": "important"}),
    "visitor_on": lambda t, _r, _l: _n(t("engine.sample_visitor_title"), t("engine.sample_visitor_body"), {}),
    "visit_person": lambda t, room, _l: _n(t("engine.visit_title", room=room), t("engine.visit_body"),
                                           {"level": "important"}),
    "whatsapp_disarm": lambda t, _r, _l: _n(t("engine.sample_whatsapp_disarm_title"),
                                            t("engine.sample_whatsapp_disarm_body"), {"level": "important"}),
    "whatsapp_down": lambda t, _r, _l: _n(t("engine.sample_whatsapp_down_title"),
                                          t("engine.sample_whatsapp_down_body"), {"level": "important"}),
}
KINDS = ("countdown", *_SAMPLES)  # the countdown's sample is the engine's own notification
