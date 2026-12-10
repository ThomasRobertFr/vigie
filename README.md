# Vigie

A home alarm for Home Assistant, with deterrence and camera evidence: voice countdowns, sirens that stay on while someone is inside, an optional vision model that checks the cameras before raising the alarm, summaries of an incident, off-site copies and WhatsApp alert groups.

**The documentation is in [custom_components/vigie/README.md](custom_components/vigie/README.md)** (it is also what the Vigie panel's **?** button shows): what it does, what you need, the quick start, and links to every other page.

## Install

- **HACS:** add `https://github.com/ThomasRobertFr/vigie` as a custom repository (type *Integration*), install Vigie, then restart.
- **By hand:** copy `custom_components/vigie/` into `/config/custom_components/`.

Then add `vigie:` to `configuration.yaml` and write `/config/vigie.yaml`: start from the [quick start](custom_components/vigie/README.md#quick-start) or the fuller [`vigie.example.yaml`](vigie.example.yaml).

## Development

`./tools/vigie_check.sh` runs the unit tests, ruff, pyright and the panel scripts' syntax check; CI runs the same. See [development.md](custom_components/vigie/docs/development.md) and, for AI agents, [AGENTS.md](custom_components/vigie/AGENTS.md).

## Licence

[MIT](LICENSE).
