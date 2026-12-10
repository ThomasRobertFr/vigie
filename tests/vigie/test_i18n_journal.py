"""The HA layer's notifications (core/lang/journal.py): French (the default), English for "en".

The HA layer has no unit tests, so these pin the templates it fills (journal.py, cloud.py, drill.py,
vigie.py, incident.py) against the literal French wording."""

import time

from vigie_core.lang import tr


def mode_notice(lang: str, visitor: bool, until, source: str) -> tuple[str, str]:
    """As journal.py's set_silent builds it."""
    end = (tr(lang, "journal.mode_until", time=time.strftime("%H:%M", time.localtime(until))) if until
           else tr(lang, "journal.mode_until_stopped"))
    what = tr(lang, "journal.mode_what_visitor" if visitor else "journal.mode_what_silent")
    return (tr(lang, "journal.mode_title_visitor" if visitor else "journal.mode_title_silent"),
            tr(lang, "journal.mode_body", end=end, source=f" ({source})" if source else "", what=what))


def old_mode_notice(visitor: bool, until, source: str) -> tuple[str, str]:
    """The French wording as literal text, the reference the catalogue must reproduce."""
    end = f"jusqu'à {time.strftime('%H:%M', time.localtime(until))}" if until else "jusqu'à son arrêt"
    what = ("Enregistrement des caméras sans analyse ni alerte ; une notification par pièce et par minute "
            "au plus si quelqu'un est vu." if visitor else "Analyse et notifications normales.")
    return ("👋 Mode visiteur" if visitor else "🤫 Alarme silencieuse",
            f"{end.capitalize()}" + (f" ({source})" if source else "")
            + f". L'alarme reste armée, sans bruit ni lumière. {what}")


def test_mode_notice_french_unchanged():
    until = time.mktime((2026, 12, 8, 18, 30, 0, 0, 0, -1))
    for visitor in (False,):  # the silent alarm's: unchanged (the visit's changed with visits)
        for u in (until, None):
            for source in ("NFC card, Alex", ""):
                assert mode_notice("fr", visitor, u, source) == old_mode_notice(visitor, u, source)


def test_mode_notice_english():
    until = time.mktime((2026, 12, 8, 18, 30, 0, 0, 0, -1))
    title, body = mode_notice("en", True, until, tr("en", "journal.source_card_named", name="Alex"))
    assert title == "👋 Visit"
    assert mode_notice("fr", True, until, "")[0] == "👋 Visite"
    assert body.startswith("Until 18:30 (NFC card, Alex). The alarm stays armed, with no sound or light. ")
    assert mode_notice("en", False, None, "")[1] == ("Until turned off. The alarm stays armed, with no sound or "
                                                      "light. Analysis and notifications as usual.")


def test_drive_and_drill_french_unchanged():
    failed, files, err = ["/media/a/b.jpg"], ["x", "y", "z"], "HTTP 500"
    assert tr("fr", "journal.drive_upload_failed", failed=len(failed), total=len(files), file="b.jpg", error=err) == (
        f"{len(failed)}/{len(files)} fichier(s) non envoyé(s), par ex. " f"b.jpg : {err}")
    assert tr("fr", "journal.drive_test_failed", error=err) == (
        f"Les preuves d'une intrusion ne seraient pas sauvegardées : {err}")
    minutes = 3
    assert tr("fr", "journal.drill_start", minutes=minutes) == (
        f"Une alarme en absence pendant {minutes} min, l'alarme réelle restant désarmée : "
        "captures, vérifications et résumés comme en vrai ; sirènes, messages, volets et lumières "
        "retenus ; WhatsApp vers votre chat de test seulement.")
    mins, d = 2.345, {"incident": "drill_20261208_101500"}
    assert tr("fr", "journal.drill_over", reason="time up", minutes=mins, incident=d.get("incident")) == (
        f"time up · {mins:.1f} min · dossier {d.get('incident')}")
    assert tr("fr", "journal.armed_away_delay", delay=int(30.0)) == "Armée en absence (sortie : 30 s)."
    assert tr("fr", "journal.summary_title", label="cambriolage probable", likelihood=0.83) == (
        "🧠 Résumé — cambriolage probable (83%)")


def test_drive_and_drill_english():
    assert tr("en", "journal.drive_upload_failed", failed=1, total=3, file="b.jpg", error="HTTP 500") == (
        "1/3 file(s) not uploaded, e.g. b.jpg: HTTP 500")
    assert tr("en", "journal.drill_over", reason="time up", minutes=2.345, incident=None) == (
        "time up · 2.3 min · folder None")
    assert tr("en", "journal.armed_away_delay", delay=30) == "Armed away (exit delay: 30 s)."
    assert tr("en", "journal.summary_title", label="likely burglary", likelihood=0.83) == (
        "🧠 Summary — likely burglary (83%)")
