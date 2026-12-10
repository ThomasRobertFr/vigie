# Developing Vigie

How the code is laid out, how to check a change, and the conventions. **Each module's docstring explains how its part works** (the camera queue, the capture, sirens, uploads, the purge…): read it before changing that part. What Vigie does, as a user sees it: [how it works](how-it-works.md). For AI agents: [AGENTS.md](../AGENTS.md), with which page to update for each kind of change.

## The pieces

The engine has no Home Assistant code: events in, commands out. The HA layer feeds it, filters its commands, and runs them.

```mermaid
flowchart LR
  IN["<b>Events</b><br/>arm and disarm requests · contacts · presence sensors<br/>camera pings · siren availability · internet<br/>lights · residents · visitors' phones<br/>night times · sun · notification buttons"] --> E["<b>Engine</b><br/>core/engine.py"]
  E --> F["<b>Filters</b><br/>rehearsal · silent alarm and visits<br/>alert groups' gate · sounds off"]
  MODE["<b>Modes</b><br/>panel · card · Google · WhatsApp"] --> F
  F --> OUT["<b>Outputs</b><br/>speech · sirens · lights · blinds · LEDs · privacy<br/>capture, Drive during an incident<br/>vision model · notifications · WhatsApp"]
  OUT -. "vision model verdicts" .-> E
```

## Where things are

| Path | What it is |
|---|---|
| `core/` | **Everything without Home Assistant**, unit-tested. No `homeassistant` import is allowed here. |
| `core/config.py` | `vigie.yaml` → `Config` (one sub-object per section), and every startup check. |
| `core/engine.py` | The state machine. **The decisions are here.** |
| `core/commands.py`, `core/const.py` | The commands (`Say`, `SirensOn`, `CheckCameras`…), the mute and silent-alarm splits; alarm states, timers, tags. |
| `core/prompts.py`, `core/summary.py` | The vision model's prompts, schemas and answers; the incident summary. |
| `core/capture_plan.py`, `core/capstore.py`, `core/camqueue.py`, `core/retention.py` | The capture's timing, its files and index, one camera's request queue, how long things are kept. |
| `core/clients.py` | The vision model's and Google Drive's HTTP clients. |
| `core/sessions.py`, `core/area.py` | Arm sessions, event statuses, the panel's glow; which zone timeline an event goes on. |
| `core/visit.py`, `core/presence.py`, `core/vacation.py`, `core/doors.py`, `core/recordings.py`, `core/whatsapp.py` | The rules of each feature, apart from their HA side. |
| `core/settings.py` | The settings the panel edits, and the YAML rewrite that keeps comments. |
| `core/setup.py` | The tools panel's Setup tab: each zone's parts, what they do per mode (asked to a throwaway `Engine`, not restated), and the problems seen now. |
| `core/lang/` | Every text, `FR` and `EN` with the same keys. |
| `core/page.py` | Assembles the panel page from `www/panel.html`, `www/panel.css` and `www/js/*.js`. |
| `__init__.py`, `services.py` | Setup and the services (all admin-only; their choices from `core/service_options.py`). |
| `vigie.py` | The `Vigie` class: start, stop, `handle()` (the filters) and `_execute()` (one branch per command). |
| `listeners.py`, `journal.py`, `sirens.py`, `leds.py`, `capture.py`, `cameras.py`, `cloud.py`, `incident.py`, `privacy.py`, `tts.py`, `doors.py`, `recordings.py`, `purge.py`, `whatsapp.py`, `household.py`, `vacation.py`, `card.py`, `drill.py`, `testing.py` | One mixin of `Vigie` each, named after its topic. |
| `base.py` | Typing only: the attributes and methods one mixin calls on another, for pyright. |
| `alarm_control_panel.py`, `binary_sensor.py`, `sensor.py`, `switch.py` | The entities: no polling, written at every Vigie update. |
| `panel.py`, `www/` | The two sidebar panels and their websocket commands. |
| `cards/vigie-cards.js` | The dashboard cards, loaded on every dashboard by `__init__.py`. |
| `tests/vigie/` | One test file per feature; `test_example_config.py` checks that `vigie.example.yaml` (repository root) is accepted. `test_optional_backends.py` runs a house with no camera, vision model, Drive or WhatsApp; `test_no_llm.py` one with cameras and no vision model. |

## Checking a change

```bash
./tools/vigie_check.sh
```

It runs the unit tests, ruff and pyright (against Home Assistant from PyPI, `pyrightconfig.json`). **All must pass with nothing reported**: pyright's 0 errors is the rule, not a goal. Then restart HA and check its log for `vigie` errors.

## Conventions

- **Nothing about a particular house in the code.** Zones, entities, wording and habits are in `vigie.yaml`; the prompts' defaults know nothing about any house.
- **Logic goes in `core/`**, with a test. The HA side only translates events and runs commands.
- **Entities** set `_attr_*` values (in `VigieEntity._read()`, before each write), and never override HA's cached properties (`is_on`, `native_value`, `available`…).
- **State-change handlers** take `Event[EventStateChangedData]`.
- **Schemas** use `probatio` (`import probatio as vol`): HA's own voluptuous, which it also installs under the `voluptuous` name at runtime.
- **A new setting:** a field in its `core/config.py` section (unknown keys are refused), its default there, and a line in [configuration.md](configuration.md#other-settings). If the panel edits it, add it to `core/settings.py` `EDITABLE`, after checking that every reader takes it from the running Config (`vigie.cfg`, `engine.cfg`), not a copy made at startup.
- **A new command type** is held back by the rehearsal by default (`core.DRILL_ALLOWED`).
- **A new language:** a dict per module in `core/lang/`, a word list in `core/lang/whatsapp.py`, its name in `prompts.LANGUAGES`. `tests/vigie/test_i18n.py` checks every key exists. Entity ids never depend on the language.

## Docs

- `README.md` is also what the panel's **?** shows (`vigie/doc`, rendered by `www/js/docs.js` with mermaid 10.9.1). In a Mermaid label, use at most one `:` and no `;`. Diagrams inside `<details>` are drawn while the block is open, then closed again.
- Images in `docs/images/` are linked relatively; the panel rewrites them to GitHub's raw URLs.
- Don't write values the panel edits (`core/settings.py` `EDITABLE`) as numbers in a diagram: name the setting.
