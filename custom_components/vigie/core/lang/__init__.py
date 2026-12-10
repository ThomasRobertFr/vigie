"""The string catalogue: every text Vigie shows or says, per language (vigie.yaml `language`).

One module per part of Vigie, each with `FR` and `EN`: key -> text, a str.format template (a literal
brace is doubled). Keys are namespaced by module ("engine.countdown_title"). To add a language: add
its dict to every module and its name to prompts.LANGUAGES; tests/vigie/test_i18n.py checks that
every language has every key, with the same placeholders."""

from __future__ import annotations

from . import engine, entities, journal, messages, whatsapp

MODULES = (engine, entities, journal, whatsapp)


def _merge(lang: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for mod in MODULES:
        for key, text in getattr(mod, lang).items():
            if key in out:
                raise ValueError(f"vigie strings: {key} defined twice")
            out[key] = text
    return out


CATALOGUE: dict[str, dict[str, str]] = {"fr": _merge("FR"), "en": _merge("EN")}
DEFAULT_MESSAGES: dict[str, dict[str, str]] = {"fr": messages.FR, "en": messages.EN}  # spoken (vigie.yaml `messages`)


def tr(lang: str, key: str, /, **kw: object) -> str:
    """The text of `key` in `lang`, formatted with `kw` (test_i18n: every language has every key)."""
    return CATALOGUE[lang][key].format(**kw)
