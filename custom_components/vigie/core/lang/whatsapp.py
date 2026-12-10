"""Strings of Vigie's whatsapp texts (see lang/__init__.py): the alert groups, the visitor chats' and the
test chat's replies, and the owner's WhatsApp notifications. Command words: WORDS and FILLER below."""

FR: dict[str, str] = {
    "whatsapp.default_home": "la maison",  # whatsapp.home left empty
    # the alert groups
    "whatsapp.group_start": "🚨 L'alarme de {home} sonne depuis {seconds} secondes et personne n'est censé être à la "
                            "maison. Si vous voyez ou entendez quelque chose de suspect, appelez le 17. Fausse alerte ? "
                            "Répondez « stop ».",
    "whatsapp.group_start_summaries": "🚨 L'alarme de {home} sonne depuis {seconds} secondes et personne n'est censé "
                                      "être à la maison. Je posterai ici un résumé de ce que voient les caméras, avec "
                                      "des photos, toutes les {every} minutes. Si vous voyez ou entendez quelque chose "
                                      "de suspect, appelez le 17. Fausse alerte ? Répondez « stop ».",
    "whatsapp.disarmed": "✅ Alarme désarmée.",
    "whatsapp.disarmed_by": "✅ Alarme désarmée par {by}.",
    # help
    "whatsapp.help_visitor": "Vigie, l'alarme de {home}. Commandes : « visite » (mode visiteur {minutes} min : ni "
                             "sirène ni message, les caméras continuent d'enregistrer), « visite 90 » ou « visite 2h », "
                             "« fin » (arrêter le mode visiteur), « statut ».",
    "whatsapp.help_test": "Vigie, l'alarme de {home} (chat de test). Commandes : « stop » (désarmer, pendant un "
                          "déclenchement), « visite » / « visite 2h » / « fin » (mode visiteur, {minutes} min par "
                          "défaut), « statut ».",
    # status
    "whatsapp.status": "Alarme : {state}.",
    "whatsapp.status_mode": " {Word}.",
    "whatsapp.status_mode_until": " {Word} jusqu'à {until}.",
    "whatsapp.state_disarmed": "désarmée",
    "whatsapp.state_arming": "en cours d'armement",
    "whatsapp.state_armed_away": "armée (absence)",
    "whatsapp.state_armed_night": "armée (nuit)",
    "whatsapp.state_armed_home": "armée (nuit)",  # legacy state name, kept for sessions recorded under it
    "whatsapp.state_armed_vacation": "armée (vacances)",
    "whatsapp.state_pending": "compte à rebours en cours",
    "whatsapp.state_triggered": "DÉCLENCHÉE",
    # disarm
    "whatsapp.drill_stopped": "🧪 Exercice arrêté.",
    "whatsapp.nothing_to_disarm": "L'alarme n'est pas déclenchée : rien à désarmer.",
    "whatsapp.disarm_notify_title": "🔓 Alarme désarmée par WhatsApp",
    "whatsapp.disarm_notify": "Par {name}.",
    "whatsapp.disarm_failed": "❌ Le désarmement a échoué. En cas de doute, appelez le 17.",
    "whatsapp.disarm_failed_title": "⚠️ Désarmement WhatsApp échoué",
    "whatsapp.disarm_failed_notify": "Demandé par {name}.",
    # visitor mode (or the silent alarm)
    "whatsapp.word_visitor": "mode visiteur",
    "whatsapp.word_silent": "mode alarme silencieuse",
    "whatsapp.visitor_on": "👋 Visite jusqu'à {until} au moins, prolongée tant que vous bougez : ni sirène, ni "
                           "message, ni lumière, les portes ne déclenchent rien. Les caméras continuent d'enregistrer. "
                           "Répondez « fin » en partant.",
    "whatsapp.visit_disarmed": "L'alarme est désarmée : pas besoin de visite.",
    "whatsapp.visit_extended": "⏳ Visite prolongée jusqu'à {until} au moins : quelqu'un a bougé il y a peu. Répondez "
                               "« fin » en partant.",
    "whatsapp.mode_not_on": "Le {word} n'est pas actif.",
    "whatsapp.mode_end_with_alarm": "L'alarme est encore déclenchée (sans bruit) depuis votre passage : le {word} "
                                        "s'arrêtera tout seul quand elle sera terminée. Vous pouvez partir.",
    "whatsapp.mode_end_with_alarm_notify": "{name} : fin du {word} demandée ; il s'arrêtera avec l'alarme en cours.",
    "whatsapp.mode_over": "🔔 {Word} terminé : l'alarme fonctionne de nouveau normalement.",
    "whatsapp.mode_over_notify": "{name} : {word} terminé.",
    "whatsapp.mode_reminder": "⏳ Le {word} se termine à {until}. Répondez « visite 60 » pour le prolonger, "
                                  "« fin » si vous êtes parti.",
    "whatsapp.mode_postponed": "⚠️ L'alarme est en cours : {word} prolongé jusqu'à {until}. Répondez « fin » pour "
                                   "l'arrêter.",
    "whatsapp.mode_postponed_title": "🤫 {Word} prolongé",
    "whatsapp.mode_postponed_notify": "L'alarme est en cours : +10 min.",
    "whatsapp.mode_over_title": "🤫 {Word} terminé",
    "whatsapp.mode_over_asked": "L'alarme est terminée : fin demandée sur WhatsApp.",
    "whatsapp.mode_over_timeout": "Fin du délai demandé.",
    # health
    "whatsapp.health_unreachable": "WAHA injoignable ({error}) : l'add-on est-il démarré ?",
    "whatsapp.health_ok": "WhatsApp connecté",
    "whatsapp.health_unlinked": "WhatsApp déconnecté : il faut relier à nouveau le compte (QR code).",
    "whatsapp.health_starting": "session WhatsApp en cours de démarrage",
    "whatsapp.health_status": "session WhatsApp {status}",
    "whatsapp.health_absent": "absente",
    "whatsapp.down_title": "⚠️ WhatsApp de Vigie hors service",
    "whatsapp.down": "{text} Les groupes d'alerte ne seraient pas prévenus d'une alarme.",
    "whatsapp.up_title": "✅ WhatsApp de Vigie",
    "whatsapp.up": "Connecté : les messages partent et arrivent.",
    # the owner's tests (test chat)
    "whatsapp.held_prefix": "🧪 [aux groupes d'alerte, non envoyé : {label}]\n",
    "whatsapp.held_sounds_off": "sons coupés",
    "whatsapp.held_no_group": "pas encore de groupe",
    "whatsapp.sim_unknown": "🧪 Simulation : session {id} inconnue.",
    "whatsapp.sim_nothing": "🧪 Simulation de la session {id} : rien n'aurait été envoyé aux groupes d'alerte ({why}).",
    "whatsapp.sim_posts": "🧪 Simulation de la session {id} : {n} messages, dans l'ordre.",
    "whatsapp.sim_live": "🧪 Simulation en direct (aucune session déclenchée) :",
    "whatsapp.sim_no_summary": "🧪 (pas de résumé : aucune image récente, ou LLM indisponible)",
    "whatsapp.test_message": "🧪 Test de Vigie, l'alarme de {home}. Répondez « aide » pour les commandes.",
    "whatsapp.test_sent": "Test vers {which} : envoyé",
    "whatsapp.test_failed": "Test vers {which} : échec (voir le journal)",
}

EN: dict[str, str] = {
    "whatsapp.default_home": "the house",
    # the alert groups
    "whatsapp.group_start": "🚨 The alarm at {home} has been going off for {seconds} seconds and nobody is supposed to "
                            "be home. If you see or hear anything suspicious, call the police. False alarm? Reply "
                            "“stop”.",
    "whatsapp.group_start_summaries": "🚨 The alarm at {home} has been going off for {seconds} seconds and nobody is "
                                      "supposed to be home. I'll post a summary of what the cameras see here, with "
                                      "pictures, every {every} minutes. If you see or hear anything suspicious, call "
                                      "the police. False alarm? Reply “stop”.",
    "whatsapp.disarmed": "✅ Alarm disarmed.",
    "whatsapp.disarmed_by": "✅ Alarm disarmed by {by}.",
    # help
    "whatsapp.help_visitor": "Vigie, the alarm at {home}. Commands: “visitor” (visitor mode for {minutes} min: no "
                             "siren, no messages, the cameras keep recording), “visitor 90” or “visitor 2h”, “end” "
                             "(stop visitor mode), “status”.",
    "whatsapp.help_test": "Vigie, the alarm at {home} (test chat). Commands: “stop” (disarm, while it's going off), "
                          "“visitor” / “visitor 2h” / “end” (visitor mode, {minutes} min by default), “status”.",
    # status
    "whatsapp.status": "Alarm: {state}.",
    "whatsapp.status_mode": " {Word}.",
    "whatsapp.status_mode_until": " {Word} until {until}.",
    "whatsapp.state_disarmed": "disarmed",
    "whatsapp.state_arming": "arming",
    "whatsapp.state_armed_away": "armed (away)",
    "whatsapp.state_armed_night": "armed (night)",
    "whatsapp.state_armed_home": "armed (night)",  # legacy state name, kept for sessions recorded under it
    "whatsapp.state_armed_vacation": "armed (vacation)",
    "whatsapp.state_pending": "countdown running",
    "whatsapp.state_triggered": "GOING OFF",
    # disarm
    "whatsapp.drill_stopped": "🧪 Drill stopped.",
    "whatsapp.nothing_to_disarm": "The alarm isn't going off: nothing to disarm.",
    "whatsapp.disarm_notify_title": "🔓 Alarm disarmed from WhatsApp",
    "whatsapp.disarm_notify": "By {name}.",
    "whatsapp.disarm_failed": "❌ Disarming failed. If in doubt, call the police.",
    "whatsapp.disarm_failed_title": "⚠️ WhatsApp disarm failed",
    "whatsapp.disarm_failed_notify": "Asked by {name}.",
    # visitor mode (or the silent alarm)
    "whatsapp.word_visitor": "visitor mode",
    "whatsapp.word_silent": "silent alarm mode",
    "whatsapp.visitor_on": "👋 Visit until {until} at least, longer while you move: no siren, no messages, no "
                           "lights, the doors set nothing off. The cameras keep recording. Reply “end” when you leave.",
    "whatsapp.visit_disarmed": "The alarm is off: no visit needed.",
    "whatsapp.visit_extended": "⏳ Visit extended until {until} at least: someone moved a moment ago. Reply “end” "
                               "when you leave.",
    "whatsapp.mode_not_on": "Not in {word}.",
    "whatsapp.mode_end_with_alarm": "The alarm is still going off (silently) since you came in: {word} will end "
                                        "by itself once it's over. You can leave.",
    "whatsapp.mode_end_with_alarm_notify": "{name} asked to end {word}; it will end with the alarm in progress.",
    "whatsapp.mode_over": "🔔 {Word} over: the alarm works normally again.",
    "whatsapp.mode_over_notify": "{name}: {word} over.",
    "whatsapp.mode_reminder": "⏳ Reminder: {word} ends at {until}. Reply “visitor 60” to extend it, “end” if "
                                  "you've left.",
    "whatsapp.mode_postponed": "⚠️ The alarm is going off: {word} extended until {until}. Reply “end” to stop it.",
    "whatsapp.mode_postponed_title": "🤫 {Word} extended",
    "whatsapp.mode_postponed_notify": "The alarm is going off: +10 min.",
    "whatsapp.mode_over_title": "🤫 {Word} over",
    "whatsapp.mode_over_asked": "The alarm is over: end asked on WhatsApp.",
    "whatsapp.mode_over_timeout": "The time asked for is up.",
    # health
    "whatsapp.health_unreachable": "WAHA unreachable ({error}): is the add-on running?",
    "whatsapp.health_ok": "WhatsApp connected",
    "whatsapp.health_unlinked": "WhatsApp disconnected: the account must be linked again (QR code).",
    "whatsapp.health_starting": "WhatsApp session starting",
    "whatsapp.health_status": "WhatsApp session {status}",
    "whatsapp.health_absent": "missing",
    "whatsapp.down_title": "⚠️ Vigie's WhatsApp is down",
    "whatsapp.down": "{text} The alert groups wouldn't be told of an alarm.",
    "whatsapp.up_title": "✅ Vigie's WhatsApp",
    "whatsapp.up": "Connected: messages go out and come in.",
    # the owner's tests (test chat)
    "whatsapp.held_prefix": "🧪 [to the alert groups, not sent: {label}]\n",
    "whatsapp.held_sounds_off": "sounds off",
    "whatsapp.held_no_group": "no group yet",
    "whatsapp.sim_unknown": "🧪 Simulation: unknown session {id}.",
    "whatsapp.sim_nothing": "🧪 Simulation of session {id}: nothing would have been sent to the alert groups ({why}).",
    "whatsapp.sim_posts": "🧪 Simulation of session {id}: {n} messages, in order.",
    "whatsapp.sim_live": "🧪 Live simulation (no session went off):",
    "whatsapp.sim_no_summary": "🧪 (no summary: no recent picture, or LLM unavailable)",
    "whatsapp.test_message": "🧪 Test from Vigie, the alarm at {home}. Reply “help” for the commands.",
    "whatsapp.test_sent": "Test to {which}: sent",
    "whatsapp.test_failed": "Test to {which}: failed (see the journal)",
}

# The first word of a command (accent-folded, lower case: core.whatsapp._norm) -> the command, per language.
WORDS: dict[str, dict[str, str]] = {
    "fr": {
        "desarmer": "disarm", "desarme": "disarm", "desactiver": "disarm", "stop": "disarm", "arreter": "disarm",
        "statut": "status", "etat": "status", "status": "status",
        "aide": "help", "help": "help", "?": "help",
        "visite": "visit", "visiteur": "visit", "visiteurs": "visit", "invite": "visit", "invites": "visit",
        "fin": "visit_off", "normal": "visit_off",
    },
    "en": {
        "disarm": "disarm", "stop": "disarm", "off": "disarm",
        "status": "status", "state": "status",
        "help": "help", "?": "help",
        "visitor": "visit", "visitors": "visit", "visit": "visit", "guest": "visit", "guests": "visit",
        "end": "visit_off", "done": "visit_off", "normal": "visit_off",
    },
}
# Words that may come around a command without making it a sentence ("désarmer l'alarme stp").
FILLER: dict[str, set[str]] = {
    "fr": {"l", "la", "le", "alarme", "svp", "stp", "please", "vigie", "mode", "pendant", "pour", "merci"},
    "en": {"the", "alarm", "please", "pls", "vigie", "mode", "for", "thanks"},
}
