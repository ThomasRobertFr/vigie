"""Names and labels of Vigie's own entities (see lang/__init__.py). Their entity IDs don't depend on the
language: each entity sets its own (binary_sensor.vigie_presence_<zone>, …)."""

FR: dict[str, str] = {
    "entities.sirens": "Vigie sirènes",
    "entities.garden_watch": "Vigie surveillance jardin",
    "entities.camera_lost": "Vigie caméra {zone} injoignable",
    "entities.siren_lost": "Vigie sirène {key} injoignable",
    "entities.presence": "Vigie présence {zone}",
    "entities.silent": "Vigie alarme silencieuse",
    "entities.contacts_open": "Vigie ouvertures ouvertes",
    "entities.level": "Vigie niveau",
    "entities.level_0": "calme",
    "entities.level_1": "compte à rebours",
    "entities.level_2": "dissuasion jardin",
    "entities.level_3": "alarme",
    "entities.privacy": "Vigie confidentialité",
    "entities.google_alarm": "Vigie alarme Google",
    "entities.alarm": "Vigie alarme",
}

EN: dict[str, str] = {
    "entities.sirens": "Vigie sirens",
    "entities.garden_watch": "Vigie garden watch",
    "entities.camera_lost": "Vigie camera {zone} unreachable",
    "entities.siren_lost": "Vigie siren {key} unreachable",
    "entities.presence": "Vigie presence {zone}",
    "entities.silent": "Vigie silent alarm",
    "entities.contacts_open": "Vigie open contacts",
    "entities.level": "Vigie level",
    "entities.level_0": "quiet",
    "entities.level_1": "countdown",
    "entities.level_2": "garden deterrence",
    "entities.level_3": "alarm",
    "entities.privacy": "Vigie privacy",
    "entities.google_alarm": "Vigie Google alarm",
    "entities.alarm": "Vigie alarm",
}
