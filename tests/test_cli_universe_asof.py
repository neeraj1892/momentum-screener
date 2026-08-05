"""Plan 11 Phase 5 step 36c: `_universe_asof` wires `load_constituents_asof`
into the CLI's backdated-study commands (narrative-backtest, calibrate) so a
point-in-time constituent list is used when data/universe_history/ has one —
falling back to the current list with the existing survivorship warning
otherwise, never breaking the no-PIT-data case."""

from __future__ import annotations

import datetime

import pandas as pd

import screener.data.universe as universe_mod
from screener.cli import _universe_asof
from screener.config import load_config


def test_universe_asof_falls_back_to_current_list_and_warns_without_pit_data(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(universe_mod, "HISTORY_DIR", tmp_path / "does_not_exist")
    cfg = load_config(overrides={"universe": {"refresh_constituents": False}})

    uni = _universe_asof(cfg, years=1.0)

    assert not uni.empty
    out = capsys.readouterr().out.lower()
    assert "survivorship" in out


def test_universe_asof_uses_the_dated_pit_snapshot_when_present(tmp_path, monkeypatch, capsys):
    hist_dir = tmp_path / "universe_history"
    hist_dir.mkdir()
    snap_date = (datetime.date.today() - datetime.timedelta(days=400)).isoformat()
    pd.DataFrame(
        {"symbol": ["AAA"], "company_name": ["AAA Ltd"], "industry": ["X"], "series": ["EQ"]}
    ).to_csv(hist_dir / f"{snap_date}.csv", index=False)
    monkeypatch.setattr(universe_mod, "HISTORY_DIR", hist_dir)
    cfg = load_config(overrides={"universe": {"refresh_constituents": False}})

    uni = _universe_asof(cfg, years=1.0)

    assert list(uni["symbol"]) == ["AAA"]
    out = capsys.readouterr().out.lower()
    assert "survivorship" not in out
