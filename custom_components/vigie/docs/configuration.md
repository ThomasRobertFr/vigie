# Configuring Vigie: cameras, sensors, sirens, notifications

The [README](../README.md#quick-start) has a minimal `vigie.yaml` (doors, sirens, voice). This page adds the rest of the house, then lists the [other settings](#other-settings). What each setting changes in Vigie's behaviour: [how it works](how-it-works.md).

Every change to `vigie.yaml` needs a restart, except the settings edited in the Vigie panel. A mistake stops Vigie at startup with a notification saying what to fix.

## Cameras

```yaml
zones:
  living_room:
    camera:
      image: camera.living_room_snapshot        # a fast still image: any camera.* entity
      hd: camera.living_room_hd                 # optional: one HD frame from the stream
      ping: binary_sensor.ping_living_room_cam  # optional: notices the camera going offline
```

- Only `image` is required. Without `hd`, the checks and the evidence use the still images.
- The image timeouts were tuned on Tapo cameras (a still image in about 0.2 s, an HD frame in about 2.5 s). For a slower or faster camera, set `timeouts: {direct, hd, hd_hold}` (seconds).
- A camera that uploads its own clips by FTP (a doorbell): `recordings: /media/doorbell` reads a Reolink layout; `recordings: {path, folders, time}` describes another one.

## Presence sensors

A zone's `sensors` are whatever detects someone in it: a PIR motion sensor, a camera's own motion or person detection, a doorbell's. Any `binary_sensor` works. They belong to the zone, not to a camera: the zone's camera is only where Vigie looks when it checks.

```yaml
zones:
  living_room:
    sensors:
      - {entity: binary_sensor.living_room_pir, kind: motion, check: true}       # a PIR: the camera confirms
      - {entity: binary_sensor.living_room_person, kind: person, check: trust}   # the camera's own person detection
```

`kind` is `motion` (the default) or `person`. `check:` decides what a detection does while you're away:

| `check:` | Does | Needs a vision model |
|---|---|---|
| `true` | The vision model confirms the person first, then the countdown | yes |
| `trust` | The countdown at once. Cheap cameras fire on shadows, rain and pets: expect false alarms | no |
| `record` | Pictures and a notification, never an alarm | no |
| `false` (default) | Only a mark on the zone's timeline | no |

Every `check` except `false` needs a camera in the zone. Once the alarm is going off, a `kind: person` sensor counts as a sign that someone is inside; a `kind: motion` one is checked by the vision model first.

With a vision model:

```yaml
    sensors:
      - {entity: binary_sensor.living_room_person, kind: person, check: true}
gemini:
  api_key: !secret gemini_api_key
  fast: [gemini-3.5-flash-lite]
  strong: [gemini-3.5-flash]
```

A local model works too: replace `gemini:` with an `openai:` section ([setup](setup.md#an-openai-compatible-or-local-model)).

## Sirens

Prefer `siren.*` entities: any HA siren works, with the tone, volume and duration of `sounds.alarm.siren`. Also supported:

- **Zigbee2MQTT sirens with separate entities** (`switch.<id>_alarm`, `number.<id>_duration`, `select.<id>_melody`, `select.<id>_volume`). The NEO NAS-AB02B2 is found by its entity names. For another model, name its entities: `{entity: switch.…, duration: number.…, melody: select.…, volume: select.…}`.
- **A speaker playing an alarm sound** (`media_player.*`): the sound files ship with Vigie. Useful for cameras with a speaker, whose own siren often can't be held on.

## Notifications

```yaml
notify:
  targets: [notify.mobile_app_my_phone, notify.mobile_app_partner_iphone]
  critical: true      # iOS: alarm notifications ring through silent mode
```

Every notification goes to each target, with the right fields for Android and iOS, so the same list works for both:

| Level | For | Android | iOS |
|---|---|---|---|
| alarm | the countdown, a person seen, a likely burglary | alarm channel (loud, through Do Not Disturb) | critical alert with `critical: true`, else time-sensitive |
| important | a camera or siren offline, the garden watch, sensors ignored at arming | high priority | time-sensitive |
| info | disarmed, the internet lost, a detection only recorded | default | default |
| low | the sirens muted | low priority | passive |

- **Android:** give the `alarm_stream` channel a loud sound in the Companion app's notification settings.
- **iOS:** allow the app's critical alerts.
- **A `script.*` target** receives `title`, `message` and `data` (with both platforms' fields), to route notifications your own way.

## Disk use

The capture runs all the time, on purpose: an incident gets the pictures from before the countdown.

- At the default rate (an image every 10 s, an HD frame every 20 s), each camera writes about 50 MB an hour (with HD frames of ~180 KB). At an image every 3.3 s and an HD frame every 10 s, about 140 MB an hour.
- By default every image is kept 1 h, then one per camera per 30 min up to 24 h: about 60 MB per camera in all. The pictures of an event or an incident are kept 45 days, a visit's capture 15 days (`capture`, `retention`).
- Longer windows cost disk fast: `retention.full: 86400` (a day of every image) is about 1.2 GB per camera at the default rate.
- To use less disk, shorten `retention` or lower the rate.
- To stop capturing a camera at some moments, use its privacy settings (`camera.privacy`): a camera whose shutter is closed is not captured.

Check the free space before adding cameras. The Vigie panel shows what each category takes.

## Other settings

Unknown keys are refused at startup, so a typo can't go unnoticed.

**Required:** `alarm` (with at least one resident's code), `zones` (at least one main door), `notify.targets`, `tts.entity`, `entry.zone` and `night.zone` (each with speakers).

- **`alarm`:** `exit: {away, night, vacation}` (90, 0, 90 s), `entry` (120 s), `trigger_time` (1800 s), `codes`.
  - A code is `{name, code}`, 4 to 8 digits, from `secrets.yaml`. `name` is who armed or disarmed in the journal.
  - `visitor: true` (or a number of seconds, the visit's minimum length) makes it a visitor's code: it starts a [visit](modes.md#visits) and never disarms.
  - At most one `{name, google: true}`: Google Assistant's code, which works only through Google ([Google Assistant](modes.md#google-assistant)).
- **`language`:** `en` (default) or `fr`. Notifications, WhatsApp texts and commands, entity names, the journal, the spoken messages' defaults and the language of the summaries.
- **`messages`:** overrides any spoken message. A placeholder Vigie doesn't know stops it at startup.
- **`entry`:** `zone` (required) and `warnings`: what the entry zone's speakers say, with the chime, before the end of an away countdown. Each is `{before: seconds, message: text}`; a warning whose `before` doesn't fit in the countdown is skipped. Without `warnings`, one minute and 30 seconds before the end, in the house's language; `warnings: []` for none.

  ```yaml
  entry:
    zone: living_room
    warnings:
      - {before: 60, message: "The alarm is on. One minute before the siren."}
      - {before: 30, message: "Thirty seconds before the siren. You are being filmed."}
  ```
- **`prompts`:** the vision model's prompts, as `str.format` templates. `household` tells the model about your home (who may come in, pets); a zone's `note` is added to its camera's checks and to the summaries; `garden_note` to the garden's. The defaults know nothing about any house.
- **`entrance_light`:** `light`, `dark_below` (the sun's elevation), `after_disarm` (10 min).
- **`lights`:** `exclude` (lights never turned off during an alarm: floodlights, decorations), `ignore_automations`.
- **`garden`:** `zone`, `light` (the floodlight), `spots` and `spots_name`, the watch's timings (`level2_after`, `alarm_after`, `end_after`, `warn_every`, `siren_long`, `warning_volume`). Without a `garden:` section there is no garden watch.
- **`arming`:** `residents`, `leave_after` (60 s). **`night`:** `zone`, `at`, `wake_at`, `sirens_for` (180 s). A zone's `night: full` or `"off"` says whether its sirens ring at night.
- **`visitors`:** `devices`, `off_after` (900 s), `idle` (20 min), `max` (4 h), `card`.
- **`tamper`:** `lost_after` (60 s), `internet_ping`, `internet_lost_after` (60 s).
- **`storage.root`** (default `/media/cameras`): a folder of Vigie's own under `/media`. The capture is in `<root>/capture`.
- **`retention`:** `full` (1 h), `thin_every` (30 min), `thin_until` (24 h), `keep` (45 days), `recordings` (7 days), `visit` (15 days). The purge runs every hour; `vigie.purge` without `apply: true` is a dry run that lists what would go in the journal.
- **`drive`:** `credentials`, `folder`, `backfill` (1800 s), `cleanup` (off by default) and `cleanup_at` ("04:10"). Setup: [setup.md](setup.md#google-drive-off-site-copies).
- **`gemini`** or **`openai`** (one of them): the vision model, needed only by `check: true` sensors. Without it, cameras still capture and sensors use `trust` or `record`, but there are no camera checks, summaries or garden checks. Setup: [setup.md](setup.md#gemini-vision-model).
- **`whatsapp`**, **`google_assistant`:** off unless set ([WhatsApp](whatsapp.md), [Google Assistant](modes.md#google-assistant)).
- **`vacation`:** the [presence simulation](modes.md#presence-simulation).
- **`panel`:** `timeline_hours` (3), `on_save` (an action called with `{message}` after the panel saved `vigie.yaml`).

**Edited from the panel** (Vigie tools › Settings, applied without a restart): `triggered.sustain` and `message_every`, `alarm.entry` and `trigger_time`, `arming.leave_after`, `summary.first_after`, `every` and `max_images`, `capture.every` and `hd_every`, `person_check.confirm_threshold`, `escalate_threshold` and `lock` (with a vision model), `garden.warn_every`, `level2_after`, `alarm_after` and `end_after` (with a garden), `visitors.idle` and `max`, `tamper.lost_after` and `internet_lost_after`, `whatsapp.start_after` (with WhatsApp). The list is `core/settings.py` `EDITABLE`.
