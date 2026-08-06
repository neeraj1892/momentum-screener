"""Plan-11 review remediation step 10: pipeline.py must size positions off
the real entry (a pending buy-stop, when the breakout hasn't confirmed yet),
not today's close. The old `plan["current_price"] if "current_price" in
plan else plan["entry"]` branch was backwards -- assemble_plan always sets
current_price, so the entry branch was unreachable dead code, and sizing
silently used the wrong (lower, pre-breakout) price."""
from __future__ import annotations

from screener.config import load_config
from screener.pipeline import run_scan
from tests.conftest import make_bull_benchmark, make_healthy_uptrend
from tests.test_regime_value import ModeStub


def _pending_breakout_fixture():
    """A healthy-uptrend fixture whose 20-day high sits just above today's
    close (via one elevated `high` wick 3 sessions back) -- close hasn't
    confirmed the breakout, so `already_triggered` is False and the real
    entry is the buy-stop trigger price, not current_price. The spike is
    kept within ~0.5% of the close so it doesn't also move the 52-week-high
    resistance-distance calculation onto a different code branch."""
    df = make_healthy_uptrend(seed=7).copy()
    df.iloc[-3, df.columns.get_loc("high")] = df["close"].iloc[-1] * 1.005
    return df


def test_pre_breakout_pick_sizes_off_the_trigger_not_current_price():
    cfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "providers": {"nse": {"enabled": False}},
        }
    )
    bench = make_bull_benchmark()
    stub = ModeStub(bench)
    stub.data["RELIANCE"] = _pending_breakout_fixture()

    res = run_scan(stub, cfg, symbols=["RELIANCE"])
    momentum = [c for c in res.candidates if c["strategy"] == "momentum"]
    assert len(momentum) == 1
    c = momentum[0]
    plan = c["trade_plan"]

    assert plan["already_triggered"] is False
    assert plan["entry"] > plan["current_price"]  # a buy-stop above today's close

    qty = c["sizing"]["qty"]
    assert qty > 0
    expected_risk = round(qty * (plan["entry"] - plan["stop_loss"]), 2)
    assert c["sizing"]["capital_at_risk"] == expected_risk

    re_cfg = cfg.risk_engine
    max_value = float(re_cfg.capital) * float(re_cfg.max_position_pct) / 100
    assert c["sizing"]["position_value"] <= max_value + 1e-6  # cap enforced vs entry


def test_dashboard_sizing_respects_the_core_trading_capital_split():
    """Plan 11 review remediation step 19: `pipeline.py` used
    `float(re_cfg.capital)` directly, ignoring `core/risk.py::
    _capital_for_book` -- scan candidates are always the "trading" book,
    so with a configured split a user got dashboard picks sized off the
    FULL pool, double the shares of the `platform` path for the same
    pick."""
    from screener.core.risk import _capital_for_book, size_position

    bench = make_bull_benchmark()
    stub = ModeStub(bench)
    stub.data["RELIANCE"] = make_healthy_uptrend(seed=7)

    full_cfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "providers": {"nse": {"enabled": False}},
        }
    )
    split_cfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "providers": {"nse": {"enabled": False}},
            "risk_engine": {"core_capital": 400000, "trading_capital": 600000},
        }
    )
    assert float(full_cfg.risk_engine.capital) != 600000  # the split actually differs

    full_res = run_scan(stub, full_cfg, symbols=["RELIANCE"])
    split_res = run_scan(stub, split_cfg, symbols=["RELIANCE"])
    full_pick = next(c for c in full_res.candidates if c["strategy"] == "momentum")
    split_pick = next(c for c in split_res.candidates if c["strategy"] == "momentum")

    plan = split_pick["trade_plan"]
    re_cfg = split_cfg.risk_engine
    expected_sizing = size_position(
        plan["entry"], plan["stop_loss"],
        _capital_for_book(re_cfg, "trading"),
        float(re_cfg.risk_per_position_pct), float(re_cfg.max_position_pct),
    )
    assert split_pick["sizing"] == expected_sizing
    assert split_pick["sizing"]["qty"] != full_pick["sizing"]["qty"]
