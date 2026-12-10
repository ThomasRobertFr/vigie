#!/bin/sh
# Vigie's checks before a restart or a commit: unit tests, ruff, pyright (against the Home Assistant
# version from PyPI, the same as HA OS runs once updated), then the panel scripts' syntax (node).
# Each must pass with nothing reported.
# Run from anywhere: ./tools/vigie_check.sh
set -e
cd "$(dirname "$0")/.."
echo "== pytest"
uv run --no-project --python 3.14 --with pytest --with pyyaml pytest -p no:cacheprovider tests/vigie -q
echo "== ruff"
uv run --no-project --python 3.14 --with ruff ruff check custom_components/vigie --select F,E9
echo "== pyright"
uv run --no-project --python 3.14 --with homeassistant --with pyright pyright
echo "== panel scripts (syntax)"
if command -v node >/dev/null; then
  for f in custom_components/vigie/www/js/*.js custom_components/vigie/cards/*.js; do node --check "$f"; done
else
  echo "node not installed: skipped"
fi
