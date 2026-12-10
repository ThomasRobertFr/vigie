"""The string catalogue (core/lang/): every language has every key, with the same placeholders."""

import string

import pytest

import vigie_core as E
from vigie_core import lang as L


def fields(text: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(text) if f}


@pytest.mark.parametrize("mod", [*L.MODULES, L.messages], ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_every_language_has_every_key(mod):
    assert set(mod.FR) == set(mod.EN), set(mod.FR) ^ set(mod.EN)
    for key in mod.FR:
        assert fields(mod.FR[key]) == fields(mod.EN[key]), key


def test_keys_are_namespaced_by_module():
    for mod in L.MODULES:
        prefix = mod.__name__.rsplit(".", 1)[-1] + "."
        assert all(k.startswith(prefix) for k in mod.FR), mod.__name__


def test_any_placeholder_name_works_even_key_and_lang():
    """cfg.t / tr take the key positionally: a {key} placeholder (a siren's key) can't clash with it."""
    from test_engine import RAW
    cfg = E.parse_config({**RAW, "language": "fr"})
    assert cfg.t("entities.siren_lost", key="living") == "Vigie sirène living injoignable"
    assert L.tr("en", "entities.siren_lost", key="x") == "Vigie siren x unreachable"


def test_every_entity_name_renders():
    """What binary_sensor.py & co. ask the catalogue for at setup (a failure there drops backend's sensors)."""
    from test_engine import RAW
    for lang in ("fr", "en"):
        cfg = E.parse_config({**RAW, "language": lang})
        for key, kw in (("entities.presence", {"zone": "living"}), ("entities.camera_lost", {"zone": "living"}),
                        ("entities.siren_lost", {"key": "living"}), ("entities.sirens", {}),
                        ("entities.garden_watch", {}), ("entities.silent", {}), ("entities.contacts_open", {}), ("entities.level", {}),
                        ("entities.privacy", {}), ("entities.google_alarm", {}),
                        *((f"entities.level_{i}", {}) for i in range(4))):
            assert cfg.t(key, **kw)
