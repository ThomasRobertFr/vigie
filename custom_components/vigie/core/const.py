"""States, timer names, notification tags and siren groups shared by the core modules."""

DISARMED = "disarmed"
ARMING = "arming"
PENDING = "pending"
TRIGGERED = "triggered"
ARMED_AWAY = "armed_away"
ARMED_NIGHT = "armed_night"
ARMED_VACATION = "armed_vacation"
ARMED_STATES = (ARMED_AWAY, ARMED_NIGHT, ARMED_VACATION, "armed_custom_bypass")  # the last: the panel's visit
AWAY_MODES = (ARMED_AWAY, ARMED_VACATION)
NIGHT_MODES = (ARMED_NIGHT,)  # the night mode: someone is home

# Timer names
T_WARNING_PREFIX = "entry_warning_"  # + n: entry.warnings[n - 1], said before the end of an away countdown
T_TICK = "triggered_tick"  # every 30 s while the alarm goes off: the sirens' sustain and refresh
T_CHECK = "triggered_check"  # the camera check rounds (triggered.check_backoff)
T_MESSAGE = "triggered_message"  # intrusion message
T_NIGHT_STOP = "night_sirens_stop"
UNKNOWN_STATES = ("unknown", "unavailable")
T_GARDEN = "garden_check"
T_INTERNET = "internet_lost"
T_LEAVE = "person_left"
T_GARDEN_WARN = "garden_warning"  # the garden message, repeated while someone is there
T_GROUP_START = "whatsapp_group_start"  # the alert groups are told, start_after s after the trigger
T_SUMMARY = "incident_summary"  # Gemini summary of the incident, while the alarm goes off (not the countdown)
# The alarm's own delays (alarm.mode: vigie): one runs at a time, its end is Engine.deadline
T_EXIT = "alarm_exit"  # arming -> armed
T_ENTRY = "alarm_entry"  # pending -> triggered
T_TRIGGER_END = "alarm_trigger_end"  # triggered -> back to the armed mode
ARM_MODES = (ARMED_AWAY, ARMED_NIGHT, ARMED_VACATION)  # the modes Vigie arms in (alarm.mode: vigie)
VIGIE_ALARM = "alarm_control_panel.vigie"  # the panel when Vigie is the alarm (alarm.mode: vigie)
PRESENCE_PREFIX = "binary_sensor.vigie_presence_"  # + zone key: a confirmed presence, an alarm sensor when away
GARDEN_SPEAKER = "garden"  # message target: the garden zone's speaker sirens (garden.warning_volume); not a zone, so no intrusion message outdoors
COUNTDOWN_TAG = "alarme_compte_a_rebours"
ACTION_DISARM = "ALARM_DISARM"
ACTION_ARM_AWAY = "ALARM_ARM_AWAY"
ACTION_VISIT_ALARM = "VIGIE_VISIT_ALARM"  # « Pas prévu → alarme » on the visit's start notification
VISIT_PREFIX = "visit_"  # a visit's record: its capture folder (and Drive folder) visit_<date>_<time>
LOST_PREFIX = "camera_lost_"
SIREN_LOST_PREFIX = "siren_lost_"  # a siren unavailable in HA (e.g. Zigbee2MQTT availability)

# Siren groups
FULL_AWAY = "away"
FULL_NIGHT = "night"
