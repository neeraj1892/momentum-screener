import yaml

from screener.config import load_config
from screener.web.settings import (
    SETTINGS_SCHEMA,
    current_settings,
    save_settings,
    validate_settings,
)
from tests.test_web import client  # reuse app fixture  # noqa: F401


def test_schema_covers_user_keys_only():
    keys = {s["key"] for s in SETTINGS_SCHEMA}
    assert "risk_engine.capital" in keys
    assert "daytrade.risk_per_trade_pct" in keys
    # research-only knobs must NOT be exposed
    assert not any(
        k.startswith(("momentum.", "calibration.", "backtest.")) for k in keys
    )
    # unvalidated strategies carry the warning
    warn = {s["key"]: s.get("warning") for s in SETTINGS_SCHEMA}
    assert warn["strategies.swing.enabled"] is True
    assert not warn.get("strategies.momentum.enabled")


def test_current_settings_reads_effective_config(tmp_path):
    # hermetic: ignore any real config.user.yaml on this machine
    cfg = load_config(user_path=tmp_path / "none.yaml")
    vals = {s["key"]: s["value"] for s in current_settings(cfg)}
    assert vals["risk_engine.capital"] == 1000000
    assert vals["strategies.breakout.enabled"] is False
    assert vals["ui.notifications"] is True
    assert vals["reco_analyzer.flags.analysis_quarterly_results"] is True
    assert vals["strategies.compounder.enabled"] is False


def test_compounder_toggle_roundtrips(tmp_path):
    target = tmp_path / "config.user.yaml"
    save_settings({"strategies.compounder.enabled": True}, target)
    data = yaml.safe_load(target.read_text())
    assert data["strategies"]["compounder"]["enabled"] is True
    cfg = load_config(user_path=target)
    assert bool(cfg.strategies.compounder.enabled) is True


def test_validation_rules():
    assert validate_settings({"risk_engine.capital": 500000}) == {}
    assert "risk_engine.capital" in validate_settings(
        {"risk_engine.capital": 1}
    )  # below min
    assert "risk_engine.max_total_positions" in validate_settings(
        {"risk_engine.max_total_positions": 2.5}
    )  # not integer
    assert "nope.key" in validate_settings({"nope.key": 1})  # whitelist
    assert "ui.daily_scan_time" in validate_settings({"ui.daily_scan_time": "25:99"})
    assert validate_settings({"ui.daily_scan_time": ""}) == {}  # blank = off
    assert "targets.holding_days_max" in validate_settings(
        {"targets.holding_days_min": 40, "targets.holding_days_max": 20}
    )
    assert "reco_analyzer.flags.analysis_quarterly_results" in validate_settings(
        {"reco_analyzer.flags.analysis_quarterly_results": "not-a-bool"}
    )


def test_save_merges_and_loads(tmp_path):
    target = tmp_path / "config.user.yaml"
    save_settings(
        {"risk_engine.capital": 750000, "strategies.breakout.enabled": True}, target
    )
    save_settings({"scoring.top_n": 3}, target)  # merge, not clobber
    data = yaml.safe_load(target.read_text())
    assert data["risk_engine"]["capital"] == 750000
    assert data["strategies"]["breakout"]["enabled"] is True
    assert data["scoring"]["top_n"] == 3
    # and the loader actually applies it
    cfg = load_config(user_path=target)
    assert int(cfg.risk_engine.capital) == 750000
    assert int(cfg.scoring.top_n) == 3


def test_save_quarterly_results_toggle_roundtrips(tmp_path):
    target = tmp_path / "config.user.yaml"
    save_settings({"reco_analyzer.flags.analysis_quarterly_results": False}, target)
    data = yaml.safe_load(target.read_text())
    assert data["reco_analyzer"]["flags"]["analysis_quarterly_results"] is False


def test_settings_endpoints(client, tmp_path, monkeypatch):  # noqa: F811
    r = client.get("/api/settings").json()
    assert any(s["key"] == "risk_engine.capital" for s in r["settings"])
    bad = client.post(
        "/api/settings", json={"values": {"risk_engine.capital": 1}}
    ).json()
    assert bad["ok"] is False and "risk_engine.capital" in bad["errors"]
