import numpy as np
import pandas as pd
import pytest

from screener.history import PickHistory, _evaluate_outcome
from tests.conftest import make_ohlcv


def _pick(entry=500.0, stop=480.0, t1=525.0, t2=545.0,
          picked_on="2026-06-01", window=("2026-06-29", "2026-07-13")):
    return {
        "id": "scan:TEST:" + picked_on, "source": "scan", "symbol": "TEST",
        "name": "Test Ltd", "strategy": "momentum", "picked_on": picked_on,
        "entry_price": entry, "stop_loss": stop, "target_1": t1, "target_2": t2,
        "exit_window": list(window), "score": 80.0, "confidence": 75.0,
        "regime_at_pick": "bull",
        "reasons": {"why_selected": ["trend"], "why_now": [], "risks": ["x"]},
        "status": "open", "outcome": {},
    }


def _flat_df(price=500.0, days=120, end="2026-07-31"):
    idx = pd.bdate_range(end=end, periods=days)
    return pd.DataFrame({"open": price, "high": price * 1.004,
                         "low": price * 0.996, "close": price,
                         "volume": 1e6}, index=idx)


def _spike(df, date, high=None, low=None):
    df = df.copy()
    ts = pd.Timestamp(date)
    i = df.index.get_indexer([ts], method="nearest")[0]
    if high:
        df.iloc[i, df.columns.get_loc("high")] = high
    if low:
        df.iloc[i, df.columns.get_loc("low")] = low
    return df


def test_target2_hit():
    df = _spike(_flat_df(), "2026-06-20", high=546.0)
    r = _evaluate_outcome(_pick(), df)
    assert r["status"] == "target2_hit"
    assert r["outcome"]["return_pct"] == 9.0
    assert "Target 2" in r["outcome"]["note"]


def test_stop_before_target_is_pessimistic():
    # same-day stop + target -> stop wins
    df = _spike(_flat_df(), "2026-06-20", high=546.0, low=479.0)
    r = _evaluate_outcome(_pick(), df)
    assert r["status"] == "stopped"
    assert r["outcome"]["return_pct"] == -4.0


def test_t1_then_stop():
    df = _spike(_flat_df(), "2026-06-10", high=526.0)     # T1
    df = _spike(df, "2026-06-25", low=478.0)              # then stop
    r = _evaluate_outcome(_pick(), df)
    assert r["status"] == "stopped_after_t1"
    assert "after Target 1" in r["outcome"]["note"]


def test_expired_needs_review():
    df = _flat_df(end="2026-07-31")                        # never moves
    pick = _pick(window=("2026-06-20", "2026-07-01"))
    r = _evaluate_outcome(pick, df)
    assert r["status"] == "expired"
    assert "extend timeline" in r["outcome"]["note"]


def test_needs_update_when_progress_weak():
    df = _flat_df(end="2026-07-31")
    pick = _pick(window=("2026-07-01", "2026-09-30"))      # past min, before max
    r = _evaluate_outcome(pick, df)
    assert r["status"] == "needs_update"
    assert "revise target" in r["outcome"]["note"]


def test_open_within_window():
    df = _flat_df(end="2026-07-31")
    pick = _pick(picked_on="2026-07-25", window=("2026-08-25", "2026-09-08"))
    r = _evaluate_outcome(pick, df)
    assert r["status"] == "open"
    assert r["outcome"]["return_pct"] == 0.0


def test_record_dedupe_and_update(tmp_path):
    hist = PickHistory(tmp_path / "hist.json")
    pick_like = {"symbol": "TEST", "name": "Test Ltd", "mode": "momentum",
                 "score": {"total": 82.0}, "confidence": 70.0,
                 "explanation": {"why_selected": ["a"], "why_now": ["b"],
                                 "possible_risks": ["c"]},
                 "trade_plan": {"as_of": "2026-06-01", "current_price": 500.0,
                                "stop_loss": 480.0, "target_1": 525.0,
                                "target_2": 545.0,
                                "exit_window": ("2026-06-29", "2026-07-13")}}
    assert hist.record([pick_like], source="scan", regime={"label": "bull"}) == 1
    assert hist.record([pick_like], source="scan") == 0      # dedupe
    assert hist.all()[0]["reasons"]["why_selected"] == ["a"]

    df = _spike(_flat_df(), "2026-06-20", high=546.0)
    changed = hist.update_outcomes(lambda sym, lb: df)
    assert changed == 1
    p = hist.all()[0]
    assert p["status"] == "target2_hit"
    # persisted across reload
    hist2 = PickHistory(tmp_path / "hist.json")
    assert hist2.all()[0]["status"] == "target2_hit"
    s = hist2.summary()
    assert s["total"] == 1 and s["closed"] == 1 and s["t2_hit_rate_pct"] == 100.0


def test_daytrade_flat_setup_recording(tmp_path):
    hist = PickHistory(tmp_path / "h.json")
    setup = {"symbol": "TEST", "setup": "VCB", "as_of": "2026-07-30",
             "trade_date": "2026-07-31", "entry": 500.0, "stop_loss": 493.0,
             "target": 512.0, "quality": 80.0}
    assert hist.record([setup], source="daytrade") == 1
    p = hist.all()[0]
    assert p["target_1"] == 512.0 and p["target_2"] == 512.0
    assert p["strategy"] == "VCB"
