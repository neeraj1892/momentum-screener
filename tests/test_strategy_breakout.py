"""Plan-11 review remediation step 23 / decision 6: `strategies/breakout.py`
used the single-ATR-ratio `volatility_contraction` proxy while
`filters/patterns.py::vcp_multi_leg` (a genuine N-leg contraction read) sat
test-only -- the README advertised multi-leg VCP detection that no
production path reached. Swapped in as primary, with the old proxy kept as
an explicit short-history fallback rather than dead code."""
from __future__ import annotations

from unittest.mock import patch

from screener.config import load_config
from screener.indicators.engine import compute_snapshot
from screener.strategies.breakout import BreakoutStrategy
from tests.conftest import make_bull_benchmark, make_healthy_uptrend


def _features(df, snap):
    return {
        "symbol": "TEST", "industry": "", "price_history": df, "snapshot": snap,
        "ema_alignment": {"aligned": True, "failures": []},
        "momentum_indicators": {
            "rsi": snap["rsi"], "adx": snap["adx"], "roc": snap["roc"],
            "macd_bullish": snap["macd_bullish"], "macd_hist": snap["macd_hist"],
            "rel_volume": snap["rel_volume"], "obv_rising": snap["obv_rising"],
        },
        "liquidity": {"adtv_crore": snap["adtv_crore"]},
    }


def _cfg():
    return load_config(
        overrides={
            "providers": {"nse": {"enabled": False}},
            "strategies": {"breakout": {"enabled": True}},
        }
    )


def test_breakout_prefers_vcp_multi_leg_over_the_old_proxy():
    cfg = _cfg()
    bench = make_bull_benchmark()
    df = make_healthy_uptrend(seed=7)
    snap = compute_snapshot(df, bench, cfg)
    strat = BreakoutStrategy(cfg)

    with patch("screener.strategies.breakout.tight_base", return_value=(False, "")), \
         patch("screener.strategies.breakout.vcp_multi_leg",
               return_value=(True, {"description": "3-leg VCP test"})), \
         patch("screener.strategies.breakout.volatility_contraction") as old_proxy:
        cand = strat.evaluate(_features(df, snap), ctx=None)
        assert cand is not None
        assert "3-leg VCP test" in cand["explanation"]["why_selected"][0]
        old_proxy.assert_not_called()


def test_breakout_falls_back_to_the_old_proxy_when_vcp_multi_leg_finds_nothing():
    """Not enough zigzag legs yet (a younger listing) -- explicit
    documented fallback, not a silently dropped feature."""
    cfg = _cfg()
    bench = make_bull_benchmark()
    df = make_healthy_uptrend(seed=7)
    snap = compute_snapshot(df, bench, cfg)
    strat = BreakoutStrategy(cfg)

    with patch("screener.strategies.breakout.tight_base", return_value=(False, "")), \
         patch("screener.strategies.breakout.vcp_multi_leg",
               return_value=(False, {})) as vcp, \
         patch("screener.strategies.breakout.volatility_contraction",
               return_value=(True, "ATR contracted 30%")) as old_proxy:
        cand = strat.evaluate(_features(df, snap), ctx=None)
        assert cand is not None
        assert "ATR contracted 30%" in cand["explanation"]["why_selected"][0]
        vcp.assert_called_once()
        old_proxy.assert_called_once()
