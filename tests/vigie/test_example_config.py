"""vigie.example.yaml (repository root) is a configuration Vigie accepts, so the example can't go stale."""

from pathlib import Path

import vigie_core as E
import yaml

EXAMPLE = Path(__file__).resolve().parents[2] / "vigie.example.yaml"
SECRETS = {"alarm_code": "1234", "alarm_code_partner": "5678", "alarm_code_cleaner": "2468",
           "gemini_api_key": "not-a-key"}


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_constructor("!secret", lambda loader, node: SECRETS[node.value])


def test_example_config_is_valid():
    cfg = E.parse_config(yaml.load(EXAMPLE.read_text(), Loader=_Loader))
    assert cfg.llm and set(cfg.cameras) == {"living_room"}
    assert cfg.check_mode("living_room") == "llm"
