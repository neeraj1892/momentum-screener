import pandas as pd
import pytest
from fastapi.testclient import TestClient

from screener.config import load_config
from screener.data.provider import MarketDataProvider
from screener.web.app import create_app
from screener.web.state import StateStore
from tests.conftest import make_ohlcv, make_uptrend


class StubProvider(MarketDataProvider):
    name = "stub"

    def get_ohlcv(self, symbol, lookback_days):
        return make_uptrend(seed=7)

    def get_benchmark_ohlcv(self, lookback_days):
        return make_ohlcv(daily_drift=0.0004, daily_vol=0.008, seed=1)

    def get_fundamentals(self, symbol):
        return {}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = load_config(
        overrides={
            "ui": {
                "positions_file": str(tmp_path / "positions.yaml"),
                "state_dir": str(tmp_path / ".state"),
                "user_config_file": str(tmp_path / "config.user.yaml"),
                "notifications": False,
            }
        }
    )
    app = create_app(cfg, provider_factory=lambda ttl: StubProvider())
    return TestClient(app)


def test_state_empty(client):
    s = client.get("/api/state").json()
    assert s["monitor"] == [] and s["picks"] == [] and s["positions_raw"] == []
    assert s["scan_running"] is False


def test_add_refresh_remove_position(client):
    r = client.post(
        "/api/positions",
        json={"symbol": "test", "entry_price": 500.0, "entry_date": "2026-07-20"},
    )
    assert r.json()["ok"]

    r = client.post("/api/refresh")
    results = r.json()["results"]
    assert len(results) == 1 and results[0]["symbol"] == "TEST"
    assert results[0]["verdict"] in ("HOLD", "WARN", "EXIT", "BOOK", "REDUCE")

    s = client.get("/api/state").json()
    assert len(s["positions_raw"]) == 1
    assert s["last_monitor"] is not None

    assert client.delete("/api/positions/TEST").json()["ok"]
    assert client.get("/api/state").json()["positions_raw"] == []
    assert client.delete("/api/positions/TEST").status_code == 404


def test_verdict_change_creates_alert(tmp_path):
    store = StateStore(
        state_dir=tmp_path / ".state", positions_file=tmp_path / "positions.yaml"
    )
    store.set_monitor_results([{"symbol": "X", "verdict": "HOLD", "reasons": []}])
    alerts = store.set_monitor_results(
        [{"symbol": "X", "verdict": "EXIT", "reasons": ["stop breached"]}]
    )
    assert len(alerts) == 1 and alerts[0]["verdict"] == "EXIT"
    # no duplicate alert when verdict unchanged
    assert (
        store.set_monitor_results(
            [{"symbol": "X", "verdict": "EXIT", "reasons": ["stop breached"]}]
        )
        == []
    )


def test_index_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "Momentum Screener" in r.text


def test_scan_status_not_available_on_empty_registry(client):
    r = client.get("/api/scan/status?regime=Bull").json()
    assert r["status"] == "not_available"
    assert r["reason"]


def test_scan_status_scanned_after_save(client, cfg, tmp_path):
    from screener.pipeline import ScanResult
    from screener.registry import JsonScanRegistry

    reg = JsonScanRegistry(path=tmp_path / ".state" / "scan_registry.json")
    reg.save_scan(
        ScanResult(
            candidates=[{"symbol": "X"}], regime={"label": "bull", "mode": "momentum"}
        ),
        cfg,
    )

    r = client.get("/api/scan/status?regime=Bull").json()
    assert r["status"] == "scanned"
    assert r["pick_count"] == 1
    assert r["last_scan_at"] is not None


def test_scan_reuse_populates_state_without_setting_scan_running(client, cfg, tmp_path):
    from screener.pipeline import ScanResult
    from screener.registry import JsonScanRegistry

    reg = JsonScanRegistry(path=tmp_path / ".state" / "scan_registry.json")
    reg.save_scan(
        ScanResult(
            candidates=[{"symbol": "X", "snapshot": {"big": "drop me"}}],
            regime={"label": "bull", "mode": "momentum"},
        ),
        cfg,
    )

    r = client.post("/api/scan/reuse?regime=Bull").json()
    assert r["ok"] is True
    assert r["reused_from"] is not None

    s = client.get("/api/state").json()
    assert s["picks"] == [{"symbol": "X"}]
    assert s["scan_running"] is False


def test_scan_reuse_not_found_when_no_matching_regime(client):
    r = client.post("/api/scan/reuse?regime=Bear").json()
    assert r["ok"] is False
    assert r["reason"]


def test_scan_history_empty(client):
    r = client.get("/api/scan/history").json()
    assert r == []


def _save_with_timestamp(reg, cfg, *, candidates, regime, overridden, timestamp):
    from screener.pipeline import ScanResult

    scan_id = reg.save_scan(
        ScanResult(candidates=candidates, regime=regime, regime_overridden=overridden),
        cfg,
    )
    reg._data["scans"][scan_id]["timestamp"] = timestamp
    reg._save()
    return scan_id


def test_scan_status_auto_ignores_newer_override_scan(client, cfg, tmp_path):
    from screener.registry import JsonScanRegistry

    reg = JsonScanRegistry(path=tmp_path / ".state" / "scan_registry.json")
    _save_with_timestamp(
        reg,
        cfg,
        candidates=[{"symbol": "AUTO"}],
        regime={"label": "bull", "mode": "momentum"},
        overridden=False,
        timestamp="2026-01-01T00:00:00",
    )
    _save_with_timestamp(
        reg,
        cfg,
        candidates=[{"symbol": "OVR1"}, {"symbol": "OVR2"}],
        regime={"label": "bear", "mode": "value"},
        overridden=True,
        timestamp="2026-01-02T00:00:00",
    )

    r = client.get("/api/scan/status").json()
    assert r["status"] == "scanned"
    assert r["pick_count"] == 1
    assert r["last_scan_at"] == "2026-01-01T00:00:00"


def test_scan_status_auto_not_available_when_only_override_scans(client, cfg, tmp_path):
    from screener.registry import JsonScanRegistry

    reg = JsonScanRegistry(path=tmp_path / ".state" / "scan_registry.json")
    _save_with_timestamp(
        reg,
        cfg,
        candidates=[{"symbol": "OVR"}],
        regime={"label": "bear", "mode": "value"},
        overridden=True,
        timestamp="2026-01-01T00:00:00",
    )

    r = client.get("/api/scan/status").json()
    assert r["status"] == "not_available"
    assert r["reason"] == "no auto-detected scan recorded yet"


def test_scan_reuse_auto_ignores_newer_override_scan(client, cfg, tmp_path):
    from screener.registry import JsonScanRegistry

    reg = JsonScanRegistry(path=tmp_path / ".state" / "scan_registry.json")
    _save_with_timestamp(
        reg,
        cfg,
        candidates=[{"symbol": "AUTO"}],
        regime={"label": "bull", "mode": "momentum"},
        overridden=False,
        timestamp="2026-01-01T00:00:00",
    )
    _save_with_timestamp(
        reg,
        cfg,
        candidates=[{"symbol": "OVR"}],
        regime={"label": "bear", "mode": "value"},
        overridden=True,
        timestamp="2026-01-02T00:00:00",
    )

    r = client.post("/api/scan/reuse").json()
    assert r["ok"] is True
    assert r["reused_from"] == "2026-01-01T00:00:00"

    s = client.get("/api/state").json()
    assert s["picks"] == [{"symbol": "AUTO"}]
