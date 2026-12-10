# AGENTS.md: working on Vigie

Vigie is a Home Assistant custom integration: an alarm (`alarm_control_panel.vigie`) with its deterrence and camera evidence. Its settings are in `/config/vigie.yaml`.

## Read first

| For | Read |
|---|---|
| What Vigie does, in short | [README.md](README.md) |
| The code layout, the checks, the conventions | [docs/development.md](docs/development.md) |
| What Vigie does for each event, in each alarm state | [docs/how-it-works.md](docs/how-it-works.md) |
| Sounds off, silent alarm, visits, rehearsal, presence simulation | [docs/modes.md](docs/modes.md) |
| Every `vigie.yaml` setting | [docs/configuration.md](docs/configuration.md) |
| WhatsApp, the panel, cards, entities, services | [docs/whatsapp.md](docs/whatsapp.md), [docs/panel.md](docs/panel.md) |
| External services (vision model, Drive, WAHA, Google) | [docs/setup.md](docs/setup.md) |
| How one part works inside | **the docstring of its module**: `capture.py` and `core/camqueue.py` (camera images), `sirens.py`, `cloud.py` and `core/clients.py` (vision model, Drive), `incident.py`, `journal.py`, `purge.py` and `core/retention.py`, `vigie.py` (the filters, command execution)… |

## Rules

- **Decisions go in `core/`**, pure Python with no `homeassistant` import, with a unit test (`tests/vigie/`). The HA layer only turns events into engine calls and runs the engine's commands.
- **Nothing about a particular house in the code or the docs.** Zones, entities, wording and habits belong in `vigie.yaml`. Use generic examples (living room, front door, a cleaner).
- **Every text in both languages:** `core/lang/`, `FR` and `EN` with the same keys (`test_i18n*.py` checks them).
- **Before calling a change done:** `./tools/vigie_check.sh` (from the repository root). The tests, ruff and pyright must all report nothing; pyright's 0 errors is the rule.
- **Code or `vigie.yaml` changes need an HA restart**, except the settings the panel edits (`core/settings.py` `EDITABLE`). A `vigie.yaml` Vigie refuses means no alarm at all.
- **Don't weaken a safety behaviour without saying so:** what sets the alarm off, what silences it (visits, the silent alarm, WhatsApp "stop", the visitor card), the admin-only services and panel.

## Keep the docs in step

When a change alters behaviour, update the page that describes it in the same change:

| Change | Update |
|---|---|
| A new or changed setting | `core/config.py`, then [docs/configuration.md](docs/configuration.md) |
| What an event does, a delay, a notification | [docs/how-it-works.md](docs/how-it-works.md); the README's "How it works" block if it shows it |
| A mode, visits, the rehearsal | [docs/modes.md](docs/modes.md) |
| A service, an entity, a card, the panel | [docs/panel.md](docs/panel.md) |
| A new effect or issue code in `core/setup.py` (the Setup tab) | its words in `www/js/setup.js` (`EFFECT`, `ISSUE`); `test_setup` fails otherwise |
| How a module works inside | its docstring |
| A headline feature | [README.md](README.md) |

- The README is also shown by the panel's **?** button (Mermaid 10.9.1): in a diagram label use at most one `:` and no `;`.
- Don't write values the panel edits as numbers in a diagram: name the setting.
- Images in `docs/images/` are SVG with an explicit width and height; mark mockups as such in the alt text.
