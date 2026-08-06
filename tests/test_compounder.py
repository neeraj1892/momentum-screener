"""Plan 11 step 28: `screener compounders` quality-durability screen."""

from types import SimpleNamespace

from screener.strategies.compounder import (
    CompounderStrategy,
    ocf_pat_check,
    quality_durability_score,
)
from tests.conftest import make_uptrend

YEARS = ["2025-03-31", "2024-03-31", "2023-03-31", "2022-03-31"]  # newest first


def _good_financials(**overrides) -> dict:
    financials = {
        "years": list(YEARS),
        "revenue": dict(zip(YEARS, [4000.0, 3400.0, 3000.0, 2600.0])),
        "net_income": dict(zip(YEARS, [760.0, 640.0, 560.0, 480.0])),
        "total_equity": dict(zip(YEARS, [4200.0, 3600.0, 3100.0, 2650.0])),
        "total_debt": dict(zip(YEARS, [800.0, 850.0, 900.0, 950.0])),
    }
    financials.update(overrides)
    return financials


def test_quality_durability_score_passes_a_clean_compounder(cfg):
    q = quality_durability_score(_good_financials(), cfg)
    assert q["passed"] is True
    assert q["roe_years_ok"] == 4
    assert q["revenue_cagr_pct"] > 0
    assert q["profit_cagr_pct"] > 0


def test_quality_durability_score_fails_on_roe_volatility(cfg):
    financials = _good_financials(
        net_income=dict(zip(YEARS, [760.0, 2000.0, 560.0, 480.0]))
    )
    q = quality_durability_score(financials, cfg)
    assert q["passed"] is False
    assert any("volatile" in r for r in q["reasons"])


def test_quality_durability_score_fails_on_collapse_year(cfg):
    financials = _good_financials(
        net_income=dict(zip(YEARS, [760.0, 640.0, -100.0, 480.0]))
    )
    q = quality_durability_score(financials, cfg)
    assert q["passed"] is False
    assert any("collapse" in r for r in q["reasons"])


def test_quality_durability_score_fails_on_rising_debt_to_equity(cfg):
    financials = _good_financials(
        total_debt=dict(zip(YEARS, [1500.0, 900.0, 850.0, 800.0]))
    )
    q = quality_durability_score(financials, cfg)
    assert q["passed"] is False
    assert any("debt/equity rising" in r for r in q["reasons"])


def test_quality_durability_score_passes_a_debt_free_company(cfg):
    """Plan 11 review remediation step 24a: `debt.get(y)` truthiness (not
    `is not None`) dropped a debt-free year (0.0 is falsy) from de_series
    entirely -- a company with ZERO debt every year ended up with an EMPTY
    de_series and was rejected as "debt/equity rising", a fabricated
    reason for exactly the population this screen exists to find."""
    financials = _good_financials(total_debt=dict(zip(YEARS, [0.0, 0.0, 0.0, 0.0])))
    q = quality_durability_score(financials, cfg)
    assert q["passed"] is True
    assert any("flat or falling" in r for r in q["reasons"])
    assert not any("unknown" in r or "rising" in r for r in q["reasons"])


def test_quality_durability_score_debt_equity_unknown_below_two_years(cfg):
    """With fewer than 2 usable debt/equity years, the metric is honestly
    unknown, not silently passed or fabricated as "rising"."""
    financials = _good_financials(
        total_debt={YEARS[0]: 100.0},  # only one usable year
    )
    q = quality_durability_score(financials, cfg)
    assert q["passed"] is False
    assert any("debt/equity unknown" in r for r in q["reasons"])


def test_quality_durability_score_none_with_thin_history(cfg):
    thin = _good_financials(years=YEARS[:2])
    assert quality_durability_score(thin, cfg) is None
    assert quality_durability_score(None, cfg) is None


def test_ocf_pat_check_pass_and_fail(cfg):
    financials = _good_financials()
    ok, ratio = ocf_pat_check({"operating_cash_flow": 650.0}, financials, cfg)
    assert ok is True and ratio == round(650.0 / 760.0, 2)

    not_ok, _ = ocf_pat_check({"operating_cash_flow": 300.0}, financials, cfg)
    assert not_ok is False


def _features(sub_stage="2A", rsi=95.0, beta=3.0) -> dict:
    """Constructed features dict bypassing FeatureEngine — a real seeded
    OHLCV fixture is needed so `passes_tradability` (>=260 sessions, price/
    ADTV floors) clears; only `stage`/`annual_financials`/`sector_strength`/
    `narrative` are hand-built to control the quality-durability gates."""
    df = make_uptrend(seed=7)
    close = float(df["close"].iloc[-1])
    return {
        "symbol": "AAA",
        "industry": "IT",
        "price_history": df,
        "snapshot": {"close": close, "rsi": rsi, "beta": beta, "ext_above_ema50_pct": 60.0,
                    "atr_pct": 9.0},
        "stage": {"sub_stage": sub_stage, "maturity_label": "Early Breakout"},
        "annual_financials": _good_financials(),
        "fundamentals_raw": {"operating_cash_flow": 650.0},
        "sector_strength": 5.0,
        "narrative": SimpleNamespace(
            confirmation_levels={"pullback_entry_level": 95.0, "breakout_level": 110.0}
        ),
    }


def test_compounder_strategy_produces_candidate_with_three_level_tranche_plan(cfg):
    strat = CompounderStrategy(cfg)
    cand = strat.evaluate(_features(), ctx=None)
    assert cand is not None
    assert cand["status"] == "candidate"
    assert cand["honesty_label"] == "screen, not backtested advice"
    levels = cand["trade_plan"]["tranche_plan"]
    assert len(levels) == 3
    labels = {t["label"] for t in levels}
    assert labels == {"initial entry", "add on 150-MA pullback", "add on 52-week-high breakout"}
    assert cand["trade_plan"]["target"] is None  # no fixed upside cap


def test_compounder_strategy_rejects_wrong_substage(cfg):
    strat = CompounderStrategy(cfg)
    assert strat.evaluate(_features(sub_stage="3A"), ctx=None) is None
    assert strat.evaluate(_features(sub_stage="2D"), ctx=None) is None


def test_compounder_strategy_skips_momentum_risk_vetoes_by_design(cfg):
    """RSI 95 and beta 3.0 would both fail `filters/risk.py::risk_vetoes`
    hard caps (rsi_hard_max=75, beta_max=1.2) — the compounders screen must
    still produce a candidate, since it deliberately never calls
    risk_vetoes (see compounder.py's module docstring)."""
    strat = CompounderStrategy(cfg)
    cand = strat.evaluate(_features(rsi=95.0, beta=3.0), ctx=None)
    assert cand is not None
