"""Gemini's prompts are templates in vigie.yaml `prompts:`: the code's defaults, the placeholders, the checks."""

from pathlib import Path

import pytest

import vigie_core as E
import vigie_core.prompts as P
import vigie_core.summary as S

ROOT = Path(__file__).resolve().parents[2]


def test_default_prompts_know_no_house():
    """The code's defaults: no pets, no French, no site-specific details (those belong in the user's vigie.yaml)."""
    for txt in (P.DEFAULT_PERSON_PROMPT, P.DEFAULT_CAMERA_CHECK_PROMPT, P.DEFAULT_SUMMARY_PROMPT):
        assert "French" not in txt and "Cats live" not in txt and "In the garden" not in txt
    s = S.summary_prompt([S.Picture("/media/a.jpg", 0, "living")], "the alarm is going off", [])
    assert "in English" in s and "Cats" not in s
    assert "in English" in S.summary_schema()["properties"]["summary"]["description"]


def test_household_note_goes_where_the_template_says():
    s = S.summary_prompt([S.Picture("/media/a.jpg", 0, "living")], "x", [], template=P.DEFAULT_SUMMARY_PROMPT,
                         household="Two dogs live here.")
    assert ": x. Two dogs live here. The alarm system" in s
    p = P.DEFAULT_PERSON_PROMPT.format(frames="f", household=P.household_part("A dog lives here."))
    assert "etc.). A dog lives here. Include" in p
    assert "etc.). Include" in P.DEFAULT_PERSON_PROMPT.format(frames="f", household=P.household_part(""))


@pytest.mark.parametrize("prompts,match", [
    ({"person": "no frames here"}, "must say {frames}"),
    ({"summary": "{oops}"}, "prompts.summary: bad placeholder"),
    ({"camera_check": "{frames}"}, "prompts.camera_check: bad placeholder"),
    ({"person": ""}, "non-empty"),
    ({"tone": "x"}, "unknown key"),
    ("text", "expected a mapping"),
])
def test_bad_prompts(prompts, match):
    from test_engine import RAW
    raw = {**RAW, "prompts": prompts}
    with pytest.raises(E.ConfigError, match=match):
        E.parse_config(raw)


def test_language():
    from test_engine import RAW
    assert E.parse_config({k: v for k, v in RAW.items() if k != "language"}).language == "en"
    assert E.parse_config({**RAW, "language": "fr"}).language_name == "French"
    with pytest.raises(E.ConfigError, match="language: one of"):
        E.parse_config({**RAW, "language": "de"})


# ----------------------------------------------------------------------- hardware options (not prompts)

def test_zigbee_siren_named_entities_and_camera_timeouts():
    import copy
    from test_engine import RAW
    raw = copy.deepcopy(RAW)
    raw["zones"]["bedroom"]["sirens"] = [{"entity": "switch.other_siren", "duration": "number.other_time",
                                          "melody": "select.other_tune", "volume": "select.other_level"}]
    cfg = E.parse_config(raw)
    s = cfg.sirens["bedroom"]
    assert (s.duration, s.melody, s.volume) == ("number.other_time", "select.other_tune", "select.other_level")
    siren = cfg.sirens["living"]
    assert (siren.duration, siren.melody, siren.volume) == ("number.siren_1_duration", "select.siren_1_melody",
                                                      "select.siren_1_volume")
    raw["zones"]["bedroom"]["sirens"] = [{"entity": "switch.other_siren", "duration": "number.x"}]
    with pytest.raises(E.ConfigError, match="name all of"):
        E.parse_config(raw)
    raw["zones"]["bedroom"]["sirens"] = ["switch.other_siren"]
    with pytest.raises(E.ConfigError, match="switch.<id>_alarm"):
        E.parse_config(raw)


def test_camera_timeouts():
    import copy
    from test_engine import RAW2
    raw = copy.deepcopy(RAW2)
    cam = raw["zones"]["living"]["camera"]
    assert E.parse_config(raw).cameras["living"].direct_timeout == 3
    cam["timeouts"] = {"direct": 2.5, "hd": 12}
    c = E.parse_config(raw).cameras["living"]
    assert (c.direct_timeout, c.hd_timeout, c.hd_hold) == (2.5, 12, 20)
    cam["timeouts"] = {"slow": 1}
    with pytest.raises(E.ConfigError, match="timeouts: unknown key"):
        E.parse_config(raw)
    cam["timeouts"] = {"hd": 0}
    with pytest.raises(E.ConfigError, match="must be > 0"):
        E.parse_config(raw)
