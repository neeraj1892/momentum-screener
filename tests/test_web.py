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


def test_plain_js_served_at_root_relative_path(client):
    """index.html and reco.html both load plain.js via a relative
    <script src="plain.js">, which resolves to /plain.js from either page
    -- must be routed, not 404."""
    r = client.get("/plain.js")
    assert r.status_code == 200
    assert "GLOSSARY" in r.text
    assert "application/javascript" in r.headers["content-type"]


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
    assert results[0]["verdict"] in (
        "HOLD", "WARN", "EXIT", "BOOK", "BOOK HALF", "MOVE STOP TO ENTRY", "REDUCE",
    )

    s = client.get("/api/state").json()
    assert len(s["positions_raw"]) == 1
    assert s["last_monitor"] is not None

    assert client.delete("/api/positions/TEST").json()["ok"]
    assert client.get("/api/state").json()["positions_raw"] == []
    assert client.delete("/api/positions/TEST").status_code == 404


def test_add_watch_evaluated_via_monitor_cycle(client):
    """Plan 11 step 19: watchlist.yaml entries are evaluated on the same
    background monitor cycle positions use (`/api/refresh`), and the
    TRIGGERED/APPROACHING/etc. status is visible in /api/state. The alert
    fires on a status *transition*, which is exercised directly against
    StateStore in test_web_state.py (no prior state exists on the very
    first pass, so nothing to transition from here)."""
    r = client.post(
        "/api/watchlist",
        json={"symbol": "test", "trigger": 1.0, "trigger_type": "cross_above"},
    )
    assert r.json()["ok"]
    watch_id = r.json()["watch"]["id"]

    r = client.post("/api/refresh")
    assert r.json()["ok"]

    s = client.get("/api/state").json()
    assert len(s["watchlist_raw"]) == 1
    results = s["watchlist_results"]
    assert len(results) == 1 and results[0]["symbol"] == "TEST"
    assert results[0]["status"] == "TRIGGERED"  # trigger=1.0 is trivially crossed

    assert client.delete(f"/api/watchlist/{watch_id}").json()["ok"]
    assert client.get("/api/state").json()["watchlist_raw"] == []
    assert client.delete(f"/api/watchlist/{watch_id}").status_code == 404


class CrashingProvider(MarketDataProvider):
    name = "crashing"

    def get_ohlcv(self, symbol, lookback_days):
        return make_uptrend(seed=7)

    def get_benchmark_ohlcv(self, lookback_days):
        raise RuntimeError("boom: benchmark feed unavailable")

    def get_fundamentals(self, symbol):
        return {}


def _wait_for_scan(scan_client, timeout_s: float = 10.0) -> dict:
    import time

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        s = scan_client.get("/api/state").json()
        if not s["scan_running"]:
            return s
        time.sleep(0.05)
    pytest.fail("scan did not finish in time")


def test_crashed_scan_surfaces_error_not_empty_market(tmp_path, monkeypatch):
    """Regression: a crashed scan used to be swallowed silently -- the
    dashboard rendered "no picks" indistinguishably from a real empty
    market. It must now surface last_scan_error instead."""
    monkeypatch.chdir(tmp_path)
    cfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},  # no live NSE/FinanceDatabase fetch
            "ui": {
                "positions_file": str(tmp_path / "positions.yaml"),
                "state_dir": str(tmp_path / ".state"),
                "user_config_file": str(tmp_path / "config.user.yaml"),
                "notifications": False,
            }
        }
    )
    app = create_app(cfg, provider_factory=lambda ttl: CrashingProvider())
    crashing_client = TestClient(app)

    r = crashing_client.post("/api/scan")
    assert r.json()["ok"] is True
    s = _wait_for_scan(crashing_client)

    assert s["picks"] == []
    assert s["last_scan_error"] is not None
    assert "boom" in s["last_scan_error"]


def test_close_position_via_api_produces_ledger_entry(client):
    client.post(
        "/api/positions",
        json={"symbol": "SOLD", "entry_price": 100.0, "entry_date": "2026-07-20", "qty": 10},
    )
    r = client.post(
        "/api/positions/SOLD/close",
        json={"exit_price": 110.0, "exit_date": "2026-08-01"},
    )
    assert r.json()["ok"] is True
    assert r.json()["record"]["realized_pnl"] == 100.0

    s = client.get("/api/state").json()
    assert s["positions_raw"] == []
    assert s["closed_positions"][0]["symbol"] == "SOLD"

    assert client.post(
        "/api/positions/SOLD/close",
        json={"exit_price": 100.0, "exit_date": "2026-08-02"},
    ).status_code == 404


def test_add_position_duplicate_symbol_appends_tranche_via_api(client):
    """Supersedes the Phase 0 step 3 stopgap: a second buy of a held
    symbol now appends a tranche (plan 11 step 27) instead of a 409."""
    client.post(
        "/api/positions",
        json={"symbol": "DUP", "entry_price": 500.0, "entry_date": "2026-07-20",
             "qty": 10},
    )
    r = client.post(
        "/api/positions",
        json={"symbol": "DUP", "entry_price": 600.0, "entry_date": "2026-08-01",
             "qty": 10},
    )
    assert r.json()["ok"] is True

    s = client.get("/api/state").json()
    positions = [p for p in s["positions_raw"] if p["symbol"] == "DUP"]
    assert len(positions) == 1
    assert positions[0]["entry_price"] == 550.0  # qty-weighted average
    assert len(positions[0]["tranches"]) == 2


def test_portfolio_endpoint_reports_cost_basis_and_market_value(client):
    """Plan 11 step 27: /api/portfolio surfaces cost basis / market value /
    unrealized P&L / XIRR / dividend income / allocation % per position and
    in aggregate."""
    client.post(
        "/api/positions",
        json={"symbol": "AAA", "entry_price": 500.0, "entry_date": "2026-01-01",
             "qty": 10},
    )
    r = client.get("/api/portfolio").json()
    assert len(r["positions"]) == 1
    pos = r["positions"][0]
    assert pos["symbol"] == "AAA"
    assert pos["cost_basis"] == 5000.0
    assert pos["market_value"] is not None
    assert pos["allocation_pct"] == 100.0
    assert r["totals"]["cost_basis"] == 5000.0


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


def test_sector_table_flows_through_reuse_to_state(client, cfg, tmp_path):
    """Plan 11 step 32: the sector rotation table survives a scan-reuse
    round-trip into /api/state, same persistence pattern as trade_today."""
    from screener.pipeline import ScanResult
    from screener.registry import JsonScanRegistry

    sector_table = [
        {"sector": "financial services", "rank": 1, "percentile_short": 80.0,
         "percentile_long": 60.0, "rank_change": 20.0, "quadrant": "leading"}
    ]
    reg = JsonScanRegistry(path=tmp_path / ".state" / "scan_registry.json")
    reg.save_scan(
        ScanResult(
            candidates=[{"symbol": "X"}],
            regime={"label": "bull", "mode": "momentum"},
            sector_table=sector_table,
        ),
        cfg,
    )

    r = client.post("/api/scan/reuse?regime=Bull").json()
    assert r["ok"] is True

    s = client.get("/api/state").json()
    assert s["sector_table"] == sector_table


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


@pytest.fixture
def nb_client(tmp_path, monkeypatch):
    """A dedicated client for the narrative-backtest web trigger (plan 10) —
    shrinks the replay to a couple of symbols and small horizons so the
    background thread finishes almost instantly."""
    monkeypatch.chdir(tmp_path)
    cfg = load_config(
        overrides={
            "ui": {
                "positions_file": str(tmp_path / "positions.yaml"),
                "state_dir": str(tmp_path / ".state"),
                "user_config_file": str(tmp_path / "config.user.yaml"),
                "notifications": False,
            },
            "universe": {"refresh_constituents": False},  # bundled snapshot, no live NSE fetch
            "narrative_backtest": {
                "years": 1,
                "horizons": [20],
                "primary_horizon": 20,
                "sample_every_days": 20,
                "exploratory_every_days": 60,
                "warmup_bars": 260,
                "embargo_days": 20,
                "min_resolved": 1,
                "min_independent_dates": 1,
                "file": str(tmp_path / "narrative_backtest.json"),
            },
        }
    )
    app = create_app(cfg, provider_factory=lambda ttl: StubProvider())
    return TestClient(app)


def _wait_for_narrative_backtest(nb_client, timeout_s: float = 15.0) -> dict:
    import time

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        status = nb_client.get("/api/narrative-backtest/status").json()
        if not status["running"]:
            return status
        time.sleep(0.1)
    pytest.fail("narrative backtest did not finish in time")


def test_narrative_backtest_report_runs_via_web_and_stores_result(nb_client):
    r = nb_client.post("/api/narrative-backtest?mode=report&symbols=ABB,ACC").json()
    assert r["ok"] is True

    status = _wait_for_narrative_backtest(nb_client)
    lr = status["last_result"]
    assert lr["mode"] == "report"
    assert lr["error"] is None
    assert "report_text" in lr
    assert lr["n_symbols"] <= 2


def test_narrative_backtest_second_run_while_running_is_rejected(nb_client):
    first = nb_client.post("/api/narrative-backtest?mode=report&symbols=ABB,ACC").json()
    assert first["ok"] is True
    second = nb_client.post("/api/narrative-backtest?mode=report&symbols=ABB,ACC").json()
    assert second["ok"] is False
    assert "already running" in second["message"]
    _wait_for_narrative_backtest(nb_client)  # drain before the test ends


def test_narrative_backtest_rejects_an_unknown_mode(nb_client):
    r = nb_client.post("/api/narrative-backtest?mode=bogus").json()
    assert r["ok"] is False
    assert "mode" in r["message"]
