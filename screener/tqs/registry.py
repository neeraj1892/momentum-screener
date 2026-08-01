"""Feature registry — Epic A.

Loads the declarative feature/block configuration (tqs_features.yaml),
validates it, extracts raw feature values from candidate payloads, and
fingerprints the schema for version stamps. Contains NO scoring math:
direction/band handling here is *orientation* (declared semantics), the
quantitative engine owns everything numerical beyond that.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import yaml

from ..paths import ROOT

DEFAULT_REGISTRY_PATH = ROOT / "tqs_features.yaml"
_VALID_DIRECTIONS = {"higher", "lower", "band"}
_VALID_MISSING = {"omit", "zero"}


class FeatureRegistry:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else DEFAULT_REGISTRY_PATH
        raw = yaml.safe_load(self.path.read_text())
        self.schema_version = int(raw.get("schema_version", 1))
        self.blocks: list[dict] = raw["blocks"]
        self._validate()
        self.fingerprint = hashlib.sha256(
            self.path.read_bytes()).hexdigest()[:12]

    def _validate(self) -> None:
        seen: set[str] = set()
        if not self.blocks:
            raise ValueError("feature registry has no blocks")
        for block in self.blocks:
            if not block.get("features"):
                raise ValueError(f"block '{block.get('name')}' has no features")
            for f in block["features"]:
                for req in ("name", "source", "direction", "on_missing",
                            "explain"):
                    if req not in f:
                        raise ValueError(
                            f"feature '{f.get('name', '?')}' missing '{req}'")
                if f["name"] in seen:
                    raise ValueError(f"duplicate feature '{f['name']}'")
                seen.add(f["name"])
                if f["direction"] not in _VALID_DIRECTIONS:
                    raise ValueError(f"{f['name']}: bad direction")
                if f["direction"] == "band" and "center" not in f:
                    raise ValueError(f"{f['name']}: band needs 'center'")
                if f["on_missing"] not in _VALID_MISSING:
                    raise ValueError(f"{f['name']}: bad on_missing")

    def block_names(self) -> list[str]:
        return [b["name"] for b in self.blocks]

    def block_label(self, name: str) -> str:
        for b in self.blocks:
            if b["name"] == name:
                return b.get("label", name)
        return name

    def feature_explain(self, name: str) -> str:
        for b in self.blocks:
            for f in b["features"]:
                if f["name"] == name:
                    return f["explain"]
        return name

    # ------------------------------------------------------------ extraction

    def extract(self, payload: dict) -> dict[str, dict[str, float | None]]:
        """-> {block: {feature: oriented_value_or_None}}.

        Orientation makes every value 'higher is better' per its declared
        semantics: `lower` negates, `band` becomes -|x - center|. NaNs and
        missing paths follow the feature's on_missing rule.
        """
        out: dict[str, dict[str, float | None]] = {}
        for block in self.blocks:
            vals: dict[str, float | None] = {}
            for f in block["features"]:
                raw = _dig(payload, f["source"])
                if raw is None or raw != raw:          # missing or NaN
                    vals[f["name"]] = 0.0 if f["on_missing"] == "zero" else None
                    continue
                x = float(raw)
                if f["direction"] == "lower":
                    x = -x
                elif f["direction"] == "band":
                    x = -abs(x - float(f["center"]))
                vals[f["name"]] = x
            out[block["name"]] = vals
        return out


def _dig(payload: dict, dotted: str):
    node = payload
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node
