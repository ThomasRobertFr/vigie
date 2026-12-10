"""The spoken messages' defaults per language (vigie.yaml `messages` overrides them). Only {label}, the
contact's name, is available."""

FR: dict[str, str] = {
    "welcome": "Bonjour, l'alarme est activée. Vous avez deux minutes pour la désactiver.",
    "last60": "Plus qu'une minute avant la sirène.",
    "last30": "Plus que trente secondes avant la sirène.",
    "disarmed": "Alarme désactivée.",
    "night_door": "{label} ouverte, alarme de nuit.",
    "test": "Test de la vigie.",
    "intrusion": "Intrusion détectée. Vous êtes filmé, les images sont envoyées en ligne.",
    "night_intrusion": "Intrusion : alarme déclenchée.",
    "garden_night": "Quelqu'un est dans le jardin depuis deux minutes.",
    "lights_off": "Intrusion détectée. Les lumières restent éteintes. Quittez les lieux.",
    "garden_warning": "Attention, alarme activée.",
}

EN: dict[str, str] = {
    "welcome": "Hello, the alarm is on. You have two minutes to turn it off.",
    "last60": "One minute left before the siren.",
    "last30": "Thirty seconds left before the siren.",
    "disarmed": "Alarm off.",
    "night_door": "{label} open, night alarm.",
    "test": "Vigie test.",
    "intrusion": "Intrusion detected. You are being filmed, the pictures are sent online.",
    "night_intrusion": "Intrusion: alarm triggered.",
    "garden_night": "Someone has been in the garden for two minutes.",
    "lights_off": "Intrusion detected. The lights stay off. Leave the premises.",
    "garden_warning": "Warning, the alarm is on.",
}
