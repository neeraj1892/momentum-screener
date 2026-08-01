"""Configuration loader.

All thresholds and weights live in config.yaml so behaviour can be tuned
without touching business logic. Access is via a simple attribute-style
wrapper around the parsed YAML.
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yaml"


class Config:
    """Read-only attribute/dict hybrid view over nested config data."""

    def __init__(self, data: dict[str, Any]):
        self._data = data

    def __getattr__(self, item: str) -> Any:
        try:
            value = self._data[item]
        except KeyError as exc:
            raise AttributeError(f"No config key '{item}'") from exc
        return Config(value) if isinstance(value, dict) else value

    def __getitem__(self, item: str) -> Any:
        value = self._data[item]
        return Config(value) if isinstance(value, dict) else value

    def get(self, item: str, default: Any = None) -> Any:
        value = self._data.get(item, default)
        return Config(value) if isinstance(value, dict) else value

    def as_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self._data)

    def __repr__(self) -> str:  # pragma: no cover
        return f"Config({self._data!r})"


def load_config(path: str | Path | None = None,
                overrides: dict[str, Any] | None = None,
                user_path: str | Path | None = None) -> Config:
    """Load config.yaml (research config), overlay config.user.yaml (the
    ~12 user-facing settings — see config.user.example.yaml), then apply
    programmatic overrides. Users tune the small file; the research file
    stays frozen and hash-stamped."""
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    with open(cfg_path) as fh:
        data = yaml.safe_load(fh)

    u_path = Path(user_path) if user_path \
        else cfg_path.parent / "config.user.yaml"
    if u_path.exists():
        with open(u_path) as fh:
            user_data = yaml.safe_load(fh) or {}
        data = _deep_merge(data, user_data)

    if overrides:
        data = _deep_merge(data, overrides)
    return Config(data)


def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, val in extra.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], val)
        else:
            out[key] = val
    return out
