"""WhatsApp in English: the command words and the texts follow vigie.yaml `language`."""

import copy
import re

import pytest
import yaml

from vigie_core import whatsapp as W
from vigie_core.lang import whatsapp as LW

from test_engine import RAW2
from test_whatsapp import WA, cfg_with


def cfg_en(wa=WA):
    raw = copy.deepcopy(yaml.safe_load(RAW2) if isinstance(RAW2, str) else RAW2)
    raw["language"] = "en"
    return cfg_with(wa, raw)


@pytest.mark.parametrize("text,name,minutes", [
    ("disarm", "disarm", None), ("Disarm the alarm please", "disarm", None), ("STOP", "disarm", None),
    ("status", "status", None), ("help", "help", None), ("?", "help", None),
    ("visitor", "visit", None), ("visitor 90", "visit", 90), ("Visitor 2h", "visit", 120),
    ("visit for 2 hours", "visit", 120), ("discreet", None, None), ("guest 45 min", "visit", 45), ("end", "visit_off", None),
    ("should we disarm?", None, None), ("visitor soon", None, None),
    # French words don't parse in an English house (« stop » is both)
    ("désarmer", None, None), ("fin", None, None), ("statut", None, None), ("discret 2h", None, None),
])
def test_parse_command_en(text, name, minutes):
    cmd = W.parse_command(text, "en")
    assert (cmd.name if cmd else None) == name
    if cmd:
        assert cmd.minutes == minutes


def test_english_words_dont_parse_in_french():
    assert W.parse_command("disarm", "fr") is None and W.parse_command("end", "fr") is None
    assert W.parse_command("désarmer", "fr").name == "disarm"


@pytest.mark.parametrize("lang,quote", [("en", r"“([^”]+)”"), ("fr", r"« ([^»]+) »")])
def test_quoted_commands_parse(lang, quote):
    """Every command a text tells people to type works in that language."""
    texts = LW.EN if lang == "en" else LW.FR
    quoted = {q for t in texts.values() for q in re.findall(quote, t)}
    assert quoted
    for q in quoted:
        assert W.parse_command(q, lang) is not None, (lang, q)


def test_texts_in_english():
    cfg = cfg_en()
    assert W.disarmed_text(cfg) == "✅ Alarm disarmed."
    assert W.disarmed_text(cfg, "Marie") == "✅ Alarm disarmed by Marie."
    start = W.group_start_text(cfg)
    assert start.startswith("🚨 The alarm at Alice's place has been going off for 30 seconds") and "“stop”" in start
    assert W.help_text(cfg, W.VISITOR).startswith("Vigie, the alarm at Alice's place. Commands: “visitor”")
    assert W.state_text("en", "triggered") == "GOING OFF" and W.state_text("en", "unavailable") == "unavailable"
    assert W.waha_health("en", "WORKING") == (True, "WhatsApp connected")


def test_empty_home_is_the_language_default():
    assert W.home_name(cfg_en({**WA, "home": ""})) == "the house"
    assert W.home_name(cfg_with({**WA, "home": ""}, {**RAW2, "language": "fr"})) == "la maison"
    assert W.home_name(cfg_en()) == "Alice's place"
