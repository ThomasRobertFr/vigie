"""Test notifications (core.samples) and the WhatsApp health classification."""

import vigie_core as E  # noqa: E402 - loaded by conftest.py
from vigie_core import samples as S
from vigie_core import whatsapp as W

from test_engine import RAW


def countdown():
    eng = E.Engine(E.parse_config(RAW))
    return eng._countdown_notify(["Front door"], 120, night=True)


def test_every_sample_is_a_safe_test():
    real = countdown()
    for kind in S.KINDS:
        n = S.notification_sample(kind, real, "living", "Front door", lang="fr")
        assert n.title.startswith("🧪 "), kind
        assert n.data["tag"] == f"vigie_test_{kind}"  # never a real tag: a test can't replace or clear one
        assert "timeout" not in n.data
        for a in n.data.get("actions", []):
            assert a["action"] not in (E.ACTION_DISARM, E.ACTION_ARM_AWAY)


def test_countdown_sample_keeps_the_real_wording_with_inert_buttons():
    real = countdown()
    n = S.notification_sample("countdown", real, lang="fr")
    assert n.message == real.message and n.data["level"] == "alarm"
    assert [a["title"] for a in n.data["actions"]] == [a["title"] for a in real.data["actions"]]
    assert [a["action"] for a in n.data["actions"]] == ["VIGIE_TEST_DISARM", "VIGIE_TEST_ARM_AWAY"]
    assert real.data["tag"] == E.COUNTDOWN_TAG  # the real one is untouched
    # and the engine ignores those actions
    eng = E.Engine(E.parse_config(RAW))
    assert eng.notification_action("VIGIE_TEST_DISARM") == [] and eng.notification_action("VIGIE_TEST_ARM_AWAY") == []


def test_waha_health():
    assert W.waha_health("fr", "WORKING") == (True, "WhatsApp connecté")
    ok, text = W.waha_health("fr", "SCAN_QR_CODE")
    assert not ok and "relier" in text
    ok, text = W.waha_health("fr", None, "ClientConnectorError: cannot connect")
    assert not ok and "injoignable" in text
    assert not W.waha_health("fr", "FAILED")[0] and not W.waha_health("fr", None)[0]
