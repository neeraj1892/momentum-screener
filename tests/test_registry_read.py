"""Read/query layer on JsonScanRegistry (Phase 3 of the UX-clarity plan)."""

import time

from screener.pipeline import ScanResult
from screener.registry import JsonScanRegistry, _regime_key


def test_latest_for_regime_returns_newest(tmp_path, cfg):
    reg = JsonScanRegistry(path=tmp_path / "scan_registry.json")

    older = ScanResult(
        candidates=[{"symbol": "OLD"}], regime={"label": "bull", "mode": "momentum"}
    )
    reg.save_scan(older, cfg)
    time.sleep(1.1)  # timestamp resolution is whole seconds; force a later one
    newer = ScanResult(
        candidates=[{"symbol": "NEW"}],
        regime={"label": "Bull / Low Volatility", "mode": "momentum"},
    )
    reg.save_scan(newer, cfg)

    key = _regime_key({"label": "bull", "mode": "momentum"})
    found = reg.latest_for_regime(key)
    assert found is not None
    assert found["candidates"][0]["symbol"] == "NEW"


def test_regime_key_unifies_auto_and_override_label_formats():
    auto_style = {"label": "Bull / Low Volatility", "mode": "momentum"}
    override_style = {"label": "bull", "mode": "momentum"}
    assert _regime_key(auto_style) == _regime_key(override_style)

    # different mode or trend -> different key
    assert _regime_key(auto_style) != _regime_key({"label": "bear", "mode": "value"})
    assert _regime_key(auto_style) != _regime_key({"label": "bull", "mode": "value"})
