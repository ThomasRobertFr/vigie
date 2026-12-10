"""The engine's notifications in English (vigie.yaml `language: en`): the same wording through the string
catalogue (core/lang/engine.py), and the test notifications follow the configured language."""

import copy

import vigie_core as E  # noqa: E402 - loaded by conftest.py
from vigie_core import samples as S

from test_alert_outputs import MAIN, RAW, WINDOW, Clock


def engine(lang: str = "en") -> E.Engine:
    raw = copy.deepcopy(RAW)
    raw["language"] = lang
    e = E.Engine(E.parse_config(raw), clock=Clock())
    e.alarm_changed(None, E.DISARMED, {})
    return e


def notifies(cmds):
    return [c for c in cmds if isinstance(c, E.Notify)]


def test_countdown_and_disarm_in_english():
    e = engine()
    e.alarm_changed(E.DISARMED, E.ARMED_NIGHT, {"arm_mode": E.ARMED_NIGHT})
    out = e.alarm_changed(E.ARMED_NIGHT, E.PENDING, {"arm_mode": E.ARMED_NIGHT, "open_sensors": {MAIN: "on"},
                                                    "delay": 30})
    (n,) = notifies(out)
    assert n.title == "🚨 Alarm – countdown"
    assert n.message == "Front door open. Siren in 30 s unless disarmed."  # the label is the configured one
    assert [a["title"] for a in n.data["actions"]] == ["Disarm", "I'm leaving (away)"]
    (d,) = notifies(e.alarm_changed(E.PENDING, E.DISARMED, {}))
    assert (d.title, d.message) == ("Alarm", "Alarm disarmed.")


def test_window_open_while_away_triggers_with_an_english_reason():
    e = engine()
    e.alarm_changed(E.DISARMED, "armed_away", {"arm_mode": "armed_away"})
    out = e.contact_changed(WINDOW, "off", "on")
    (trig,) = [c for c in out if isinstance(c, E.AlarmChanged)]
    assert trig.reason == "Kitchen window opened (armed away)"


def test_same_engine_in_french():
    e = engine("fr")
    n = e._countdown_notify(["Front door"], 30, night=False)
    assert n.title == "🚨 Alarme – compte à rebours"
    assert n.message == "Front door ouvert. Sirène dans 30 s si non désarmée."


def test_samples_follow_the_countdowns_language():
    real = engine()._countdown_notify(["Front door"], 120, night=True)
    n = S.notification_sample("sustain", real, "kitchen", lang="en")
    assert (n.title, n.message) == ("🧪 🚨 Alarm: someone still detected", "Front door opened: sirens back on.")
    n = S.notification_sample("internet", real, lang="fr")
    assert n.message == "Plus d'accès à internet depuis 60 s."
    assert S.sample_kinds("en")["garden"] == "Someone in the garden"
    assert list(S.sample_kinds("en")) == list(S.KINDS)
