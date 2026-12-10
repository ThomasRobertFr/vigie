"""Load custom_components/vigie/core as the package `vigie_core`, without Home Assistant
(the integration's own __init__.py imports HA; the core doesn't)."""

import importlib.util
import sys
from pathlib import Path

CORE = Path(__file__).resolve().parents[2] / "custom_components" / "vigie" / "core"

if "vigie_core" not in sys.modules:
    _spec = importlib.util.spec_from_file_location("vigie_core", CORE / "__init__.py",
                                                   submodule_search_locations=[str(CORE)])
    _mod = importlib.util.module_from_spec(_spec)
    sys.modules["vigie_core"] = _mod
    _spec.loader.exec_module(_mod)
