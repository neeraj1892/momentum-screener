import pandas as pd
import pytest

from screener.config import load_config
from screener.data.provider import MarketDataProvider
from screener.indicators.engine import compute_snapshot
from screener.pipeline import run_scan
from screener.regime import (
    assess_regime,
    compute_breadth,
    compute_sector_rs,
    follow_through_day,
    index_distribution_days,
)
from screener.scoring.value import build_value_trade_plan, value_score, value_vetoes
from tests.conftest import (
    make_bear_benchmark,
    make_bull_benchmark,
    make_downtrend,
    make_ohlcv,
    make_uptrend,
    make_value_setup,
)

# ---------------------------------------------------------------- regime ---


def test_regime_bull(cfg):
    r = assess_regime(make_bull_benchmark(), cfg)
    assert r["label"] == "bull" and r["mode"] == "momentum"


def test_regime_bear(cfg):
    r = assess_regime(make_bear_benchmark(), cfg)
    assert r["label"] == "bear" and r["mode"] == "value"


def test_breadth_downgrade(cfg):
    r = assess_regime(make_bull_benchmark(), cfg, breadth_pct=25.0)
    assert r["label"] == "caution"  # bull downgraded one notch
    assert r["mode"] == "momentum"
    r2 = assess_regime(make_bear_benchmark(), cfg, breadth_pct=25.0)
    assert r2["label"] == "bear"


def test_regime_disabled():
    cfg = load_config(overrides={"regime": {"enabled": False}})
    r = assess_regime(make_bear_benchmark(), cfg)
    assert r["mode"] == "momentum"  # never switches when disabled


def test_compute_breadth(cfg):
    hist = {"UP": make_uptrend(seed=7), "DOWN": make_downtrend(seed=9)}
    b = compute_breadth(hist)
    assert b == 50.0


def _bars(closes, volume):
    idx = pd.bdate_range(end="2026-07-31", periods=len(closes))
    import numpy as np

    closes = np.array(closes, dtype=float)
    return pd.DataFrame(
        {
            "open": closes,
            "high": closes * 1.001,
            "low": closes * 0.999,
            "close": closes,
            "volume": volume,
        },
        index=idx,
    )


def test_index_distribution_days_counts_down_days_on_high_volume():
    import numpy as np

    flat = 100.0 * (1 + 0.0002 * np.arange(60))
    level = flat[-1]
    extra_closes = [level]
    for _ in range(12):
        extra_closes.append(extra_closes[-1] * 0.995)  # -0.5% each day
    closes = np.concatenate([flat, extra_closes[1:]])
    volume = np.concatenate([np.full(60, 1_000_000.0), np.full(12, 3_000_000.0)])
    df = _bars(closes, volume)
    assert index_distribution_days(df) >= 10


def test_index_distribution_days_low_in_a_quiet_uptrend(benchmark):
    assert index_distribution_days(benchmark) < 10


def test_follow_through_day_detected_on_day4_of_a_rally_attempt():
    import numpy as np

    decline = np.linspace(100, 85, 20)
    low = decline[-1]
    day1, day2, day3 = low * 1.01, low * 1.01 * 0.999, low * 1.01 * 0.999 * 1.005
    day4 = day3 * 1.02  # +2%, above the 1.7% threshold
    rest = np.linspace(day4, day4 * 1.05, 5)
    closes = np.concatenate([decline, [day1, day2, day3, day4], rest])
    volume = np.concatenate(
        [
            np.full(20, 1_000_000.0),
            [900_000, 850_000, 950_000, 2_000_000],
            np.full(5, 1_000_000.0),
        ]
    )
    df = _bars(closes, volume)
    r = follow_through_day(df)
    assert r["detected"] is True
    assert r["rally_day"] == 4


def test_follow_through_day_not_detected_without_a_qualifying_day(benchmark):
    """Plan 11 review remediation step 26: `r["detected"] in (True,
    False)` is a tautology (every bool satisfies it) -- it can never
    fail. The plain `benchmark` fixture has no rally-attempt/FTD pattern,
    so detected is deterministically False; assert that directly."""
    r = follow_through_day(benchmark)
    assert r["detected"] is False
    assert r["date"] is None and r["rally_day"] is None


def test_sector_rs_ordering(benchmark):
    hist = {
        "A": make_uptrend(seed=7),
        "B": make_uptrend(seed=8),
        "C": make_downtrend(seed=9),
    }
    industries = {"A": "Tech", "B": "Tech", "C": "Metals"}
    rs = compute_sector_rs(hist, industries, benchmark, 63)
    assert rs["Tech"] > rs["Metals"]


def test_compute_sector_rs_enriched_reports_index_sourced_provenance(benchmark):
    """Plan 11 review remediation step 20: without provenance, a consumer
    can't tell an index-sourced value apart from constituent averaging."""
    from screener.regime import compute_sector_rs_enriched

    hist = {"A": make_uptrend(seed=7), "B": make_downtrend(seed=9)}
    industries = {"A": "Information Technology", "B": "Metals & Mining"}

    def index_fetch_fn(ticker, lookback_days):
        return make_uptrend(days=lookback_days, seed=3)

    values, index_sourced = compute_sector_rs_enriched(
        hist, industries, benchmark, 63, index_fetch_fn
    )
    assert "Information Technology" in index_sourced
    assert "Metals & Mining" in index_sourced  # also mapped (^CNXMETAL)
    assert isinstance(values, dict)

    # no index_fetch_fn -> old constituent-only behaviour, nothing sourced
    plain_values, plain_sourced = compute_sector_rs_enriched(
        hist, industries, benchmark, 63, None
    )
    assert plain_sourced == set()
    assert plain_values == compute_sector_rs(hist, industries, benchmark, 63)


def test_sector_blend_changes_rs_score(cfg, uptrend, benchmark):
    from screener.scoring.scorer import relative_strength_score

    snap = compute_snapshot(uptrend, benchmark, cfg)
    base, _ = relative_strength_score(snap, cfg)
    boosted, reasons = relative_strength_score(snap, cfg, sector_rs_pct=8.0)
    dragged, _ = relative_strength_score(snap, cfg, sector_rs_pct=-8.0)
    assert boosted > base > dragged
    assert any("sector" in r for r in reasons)


# ----------------------------------------------------------------- value ---


def test_value_setup_passes_vetoes(cfg, benchmark):
    df = make_value_setup()
    snap = compute_snapshot(df, benchmark, cfg)
    fund = {"pe": 18.0, "profit_margin": 0.12, "operating_cash_flow": 1e9}
    assert value_vetoes(df, snap, fund, cfg) == []


def test_value_vetoes_uptrend_stock(cfg, uptrend, benchmark):
    # A stock near its highs is not a value candidate.
    snap = compute_snapshot(uptrend, benchmark, cfg)
    vetoes = value_vetoes(uptrend, snap, {}, cfg)
    assert any("not a value setup" in v for v in vetoes)


def test_value_vetoes_falling_knife(cfg, benchmark):
    df = make_downtrend(seed=9)
    snap = compute_snapshot(df, benchmark, cfg)
    vetoes = value_vetoes(df, snap, {}, cfg)
    assert vetoes  # below 20 EMA and/or drawdown too deep


def test_value_vetoes_uses_sector_relative_pe_cap(cfg, benchmark):
    """Plan 11 step 31: PE 30 clears the base 35x cap and the IT-sector
    override (45x) but breaches the bank-sector override (22x) — a
    genuinely threshold-crossing case, not just "it runs"."""
    df = make_value_setup()
    snap = compute_snapshot(df, benchmark, cfg)
    fund = {"pe": 30.0, "profit_margin": 0.12, "operating_cash_flow": 1e9}
    assert value_vetoes(df, snap, fund, cfg) == []
    assert value_vetoes(df, snap, fund, cfg, industry="Information Technology") == []
    bank_vetoes = value_vetoes(df, snap, fund, cfg, industry="Financial Services")
    assert any("PE 30 above cap 22" in v for v in bank_vetoes)


def test_value_vetoes_fmcg_sector_pe_cap_matches_real_nse_industry_string(benchmark):
    """Plan 11 review remediation step 24e: config.yaml's shipped
    `value.pe_max_by_sector` key was `fmcg`, but the real NSE `industry`
    string for these names is "Fast Moving Consumer Goods" -- the
    case-insensitive match never fired, so all ~28 such names silently
    kept the higher base cap (35x), the exact opposite of the override's
    intent. Uses the real, un-overridden config.yaml (not a test
    override) so this pins the actual shipped key."""
    from screener.config import load_config
    from screener.sector_intelligence import SECTOR_INDEX_TICKERS

    cfg = load_config(overrides={"providers": {"nse": {"enabled": False}}})
    assert (
        "fast moving consumer goods" in SECTOR_INDEX_TICKERS
    )  # sanity: real key exists elsewhere too

    df = make_value_setup()
    snap = compute_snapshot(df, benchmark, cfg)
    fund = {"pe": 40.0, "profit_margin": 0.12, "operating_cash_flow": 1e9}
    # PE 40 clears the base cap (35x is exceeded, but the FMCG override is
    # 45x) -- must NOT be vetoed once the key actually matches.
    vetoes = value_vetoes(df, snap, fund, cfg, industry="Fast Moving Consumer Goods")
    assert not any("PE" in v for v in vetoes)


def test_value_score_quality_beats_junk(cfg, benchmark):
    df = make_value_setup()
    snap = compute_snapshot(df, benchmark, cfg)
    good = {
        "pe": 15.0,
        "roe": 0.2,
        "profit_margin": 0.15,
        "operating_cash_flow": 1e9,
        "eps_growth": 0.1,
        "revenue_growth": 0.1,
    }
    junk = {
        "pe": 34.0,
        "roe": 0.04,
        "profit_margin": 0.01,
        "operating_cash_flow": 1e6,
        "eps_growth": -0.1,
        "revenue_growth": -0.05,
    }
    sg = value_score(df, snap, good, "Chemicals", cfg)
    sj = value_score(df, snap, junk, "Chemicals", cfg)
    assert sg["total"] > sj["total"]
    assert sg == value_score(df, snap, good, "Chemicals", cfg)  # deterministic


def test_value_trade_plan_geometry(cfg, benchmark):
    df = make_value_setup()
    snap = compute_snapshot(df, benchmark, cfg)
    plan = build_value_trade_plan(df, snap, cfg)
    assert (
        plan["stop_loss"] < plan["current_price"] < plan["target_1"] <= plan["target_2"]
    )
    assert 8.0 <= plan["expected_upside_pct"] <= 15.0
    assert plan["holding_period_days"] == "45-90"
    assert plan["exit_window"][0] < plan["exit_window"][1]


# -------------------------------------------------------------- pipeline ---


class ModeStub(MarketDataProvider):
    name = "stub"

    def __init__(self, bench):
        self.bench = bench
        self.data = {
            "RELIANCE": make_uptrend(seed=7),  # momentum candidate
            "WIPRO": make_uptrend(seed=10),  # momentum candidate
            "TCS": make_value_setup(),  # value candidate
            "INFY": make_downtrend(seed=9),  # junk in both modes
        }

    def get_ohlcv(self, s, l):
        if s not in self.data:
            raise LookupError(s)
        return self.data[s]

    def get_benchmark_ohlcv(self, l):
        return self.bench

    def get_fundamentals(self, s):
        return {
            "pe": 18.0,
            "roe": 0.18,
            "profit_margin": 0.12,
            "operating_cash_flow": 1e9,
            "eps_growth": 0.08,
            "revenue_growth": 0.07,
            "debt_to_equity_pct": 30.0,
        }


@pytest.fixture
def scan_cfg():
    return load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "providers": {"nse": {"enabled": False}},
        }
    )


def test_scan_switches_to_value_mode_in_bear(scan_cfg):
    res = run_scan(
        ModeStub(make_bear_benchmark()),
        scan_cfg,
        symbols=["RELIANCE", "WIPRO", "TCS", "INFY"],
    )
    assert res.regime["mode"] == "value"
    value_syms = [c["symbol"] for c in res.candidates if c["mode"] == "value"]
    assert "TCS" in value_syms  # beaten-down quality found
    # value mode picks are "value"; value_momentum runs every scan by design
    # (its picks are the cheap-AND-trending hybrid, ranked in their own mode
    # bucket) so those are the only other mode admissible here — momentum and
    # the other tactical modes must not leak into a bear scan.
    assert all(c["mode"] in ("value", "value_momentum") for c in res.candidates)
    # the VALUE strategy rejects the falling knife. (value_momentum now scores
    # every name and would surface INFY only as a penalised, flagged "not in
    # an uptrend" weak match — and only because this 4-symbol universe is too
    # small for the top-N to fill with genuine matches.)
    assert "INFY" not in value_syms


def test_scan_momentum_mode_in_bull(scan_cfg):
    # 2 of 4 stocks above their 200 EMA -> breadth 50% -> no downgrade
    from tests.conftest import make_healthy_uptrend

    stub = ModeStub(make_bull_benchmark())
    stub.data["RELIANCE"] = make_healthy_uptrend(seed=7)  # passes all gates
    res = run_scan(stub, scan_cfg, symbols=["RELIANCE", "WIPRO", "TCS", "INFY"])
    assert res.regime["mode"] == "momentum"
    assert res.sector_rs  # sector map computed
    assert res.candidates  # not vacuous
    # Phase 2: both strategies always run — momentum (the regime-favored
    # mode) ranks first, but TCS still clears the value gates and appears.
    assert res.candidates[0]["mode"] == "momentum"
    assert "value" in {c["mode"] for c in res.candidates}
