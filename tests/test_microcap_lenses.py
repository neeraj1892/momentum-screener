"""Pure lens engine (plan 12 Phase 2): twelve named lenses + two composites
+ the verdict ladder.

Pure-function tests — no provider, no market data stub needed, copying the
idiom of `tests/test_reco_decision.py`: a `dcfg` config fixture and a
neutral-defaults helper (`_call`, borrowed here as `_resolve`) so each test
states only the one condition it is exercising.
"""

from pathlib import Path

import pytest

from screener.config import load_config
from screener.microcap import lenses as L
from screener.recoanalyzer.decision import CALL_ORDER


@pytest.fixture
def dcfg():
    return load_config(overrides={"universe": {"refresh_constituents": False}})


def _resolve(dcfg, **kw):
    base = dict(short_score=70.0, long_score=70.0, vetoes=[], cfg=dcfg)
    base.update(kw)
    return L.resolve_microcap_call(**base)


def _checks_sum_to_100(result):
    if not result["checks"]:
        return
    assert sum(c["share"] for c in result["checks"]) == 100


# ------------------------------------------------------------------ capital ---


def test_lens_capital_pass(dcfg):
    res = L.lens_capital({"roce": 0.20, "roce_trend": "rising"}, dcfg)
    assert res["score"] == 100.0
    assert res["verdict"] == "PASS"
    assert res["missing"] == []
    _checks_sum_to_100(res)


def test_lens_capital_fail(dcfg):
    res = L.lens_capital({"roce": 0.05, "roce_trend": "falling"}, dcfg)
    assert res["score"] == 0.0
    assert res["verdict"] == "FAIL"


def test_lens_capital_missing_data(dcfg):
    res = L.lens_capital({"roce": None, "roce_trend": None}, dcfg)
    assert res["score"] is None
    assert res["verdict"] == "NO DATA"
    assert set(res["missing"]) == {"roce", "roce_trend"}
    assert any("partially blind" in r for r in res["reasons"])


# ---------------------------------------------------------------- liquidity ---


def test_lens_liquidity_short_penalises_low_adtv(dcfg):
    floor = float(dcfg.microcap.min_adtv_crore)
    good = L.lens_liquidity(
        {"adtv_crore": floor * 10, "delivery_pct_trend": "rising"}, dcfg, "short"
    )
    bad = L.lens_liquidity(
        {"adtv_crore": floor / 10, "delivery_pct_trend": "rising"}, dcfg, "short"
    )
    assert good["score"] > bad["score"]
    assert any("thin trading risk" in r for r in bad["reasons"])
    _checks_sum_to_100(good)


def test_lens_liquidity_long_frames_illiquidity_as_size_down_not_penalty(dcfg):
    floor = float(dcfg.microcap.min_adtv_crore)
    thin = L.lens_liquidity(
        {"adtv_crore": floor / 10, "delivery_pct_trend": "rising"}, dcfg, "long"
    )
    liquid = L.lens_liquidity(
        {"adtv_crore": floor * 10, "delivery_pct_trend": "rising"}, dcfg, "long"
    )
    # low ADTV must not drag the long-book score down the way it does short
    assert thin["score"] == liquid["score"]
    assert any("illiquidity premium — size down" in r for r in thin["reasons"])


def test_lens_liquidity_missing_data(dcfg):
    res = L.lens_liquidity({"adtv_crore": None, "delivery_pct_trend": None}, dcfg, "short")
    assert res["score"] is None
    assert "adtv_crore" in res["missing"]
    assert any("partially blind" in r for r in res["reasons"])


# ------------------------------------------------------------- market_trend ---


def test_lens_market_trend_pass(dcfg):
    res = L.lens_market_trend(
        {"trend_regime": "Bull", "vol_regime": "Normal", "breadth_pct": 65.0}, dcfg
    )
    assert res["verdict"] == "PASS"
    _checks_sum_to_100(res)


def test_lens_market_trend_fail(dcfg):
    res = L.lens_market_trend(
        {"trend_regime": "Bear", "vol_regime": "High Volatility", "breadth_pct": 20.0}, dcfg
    )
    assert res["verdict"] == "FAIL"


def test_lens_market_trend_missing_data(dcfg):
    res = L.lens_market_trend({"trend_regime": None, "vol_regime": None, "breadth_pct": None}, dcfg)
    assert res["score"] is None
    assert set(res["missing"]) == {"trend_regime", "vol_regime", "breadth_pct"}


# --------------------------------------------------------- index_performance -


def test_lens_index_performance_pass(dcfg):
    res = L.lens_index_performance(
        {"index_rs_21d": 2.0, "index_rs_63d": 3.0, "index_rs_126d": 4.0}, dcfg
    )
    assert res["verdict"] == "PASS"
    _checks_sum_to_100(res)


def test_lens_index_performance_fail(dcfg):
    res = L.lens_index_performance(
        {"index_rs_21d": -2.0, "index_rs_63d": -3.0, "index_rs_126d": -4.0}, dcfg
    )
    assert res["verdict"] == "FAIL"


def test_lens_index_performance_missing_data(dcfg):
    res = L.lens_index_performance(
        {"index_rs_21d": None, "index_rs_63d": None, "index_rs_126d": None}, dcfg
    )
    assert res["score"] is None
    assert len(res["missing"]) == 3


# ------------------------------------------------------------------- stage ---


def test_lens_stage_pass(dcfg):
    res = L.lens_stage({"stage": 2, "maturity_label": "2A Early Breakout", "stage_health_score": 80.0}, dcfg)
    assert res["verdict"] == "PASS"
    assert any("Maturity" in r for r in res["reasons"])
    _checks_sum_to_100(res)


def test_lens_stage_fail(dcfg):
    res = L.lens_stage({"stage": 4, "maturity_label": None, "stage_health_score": 10.0}, dcfg)
    assert res["verdict"] == "FAIL"


def test_lens_stage_missing_data(dcfg):
    res = L.lens_stage({"stage": None, "maturity_label": None, "stage_health_score": None}, dcfg)
    assert res["score"] is None
    assert set(res["missing"]) == {"stage", "stage_health_score"}


# -------------------------------------------------------------- technicals ---


def test_lens_technicals_pass(dcfg):
    res = L.lens_technicals(
        {"trend": 80.0, "momentum": 75.0, "volume": 70.0, "relative_strength": 90.0}, dcfg
    )
    assert res["verdict"] == "PASS"
    _checks_sum_to_100(res)


def test_lens_technicals_fail(dcfg):
    res = L.lens_technicals(
        {"trend": 10.0, "momentum": 20.0, "volume": 15.0, "relative_strength": 5.0}, dcfg
    )
    assert res["verdict"] == "FAIL"


def test_lens_technicals_missing_data(dcfg):
    res = L.lens_technicals({"trend": None, "momentum": None, "volume": None, "relative_strength": None}, dcfg)
    assert res["score"] is None
    assert len(res["missing"]) == 4


# ------------------------------------------------------------ jhunjhunwala ---

_QUALITY_PASSED = {"passed": True, "reasons": ["ROE >=15% in 4/4 years"]}
_QUALITY_FAILED = {"passed": False, "reasons": ["ROE too volatile"]}


def test_lens_jhunjhunwala_pass(dcfg):
    res = L.lens_jhunjhunwala(
        {
            "quality": _QUALITY_PASSED,
            "valuation_flag": None,
            "pe_percentile_own_history": {"percentile": 20.0},
        },
        dcfg,
    )
    assert res["verdict"] == "PASS"
    assert any("multi-year record available" in r for r in res["reasons"])
    _checks_sum_to_100(res)


def test_lens_jhunjhunwala_fail(dcfg):
    res = L.lens_jhunjhunwala(
        {
            "quality": _QUALITY_FAILED,
            "valuation_flag": "target implies a PE beyond own history",
            "pe_percentile_own_history": {"percentile": 95.0},
        },
        dcfg,
    )
    assert res["verdict"] == "FAIL"


def test_lens_jhunjhunwala_missing_data(dcfg):
    res = L.lens_jhunjhunwala(
        {"quality": None, "valuation_flag": None, "pe_percentile_own_history": None}, dcfg
    )
    assert "quality_durability" in res["missing"]
    assert any("single-period only" in r for r in res["reasons"])
    # a valuation-flag-free reading still contributes a check (not missing)
    assert res["score"] is not None


# ----------------------------------------------------------------- buffett ---


def test_lens_buffett_pass(dcfg):
    res = L.lens_buffett(
        {"roe": 0.25, "debt_to_equity_pct": 10.0, "ocf_pat_ratio": 1.1, "margin_trend": "rising"},
        dcfg,
    )
    assert res["verdict"] == "PASS"
    _checks_sum_to_100(res)


def test_lens_buffett_fail(dcfg):
    res = L.lens_buffett(
        {"roe": 0.05, "debt_to_equity_pct": 200.0, "ocf_pat_ratio": 0.2, "margin_trend": "falling"},
        dcfg,
    )
    assert res["verdict"] == "FAIL"


def test_lens_buffett_missing_data(dcfg):
    res = L.lens_buffett(
        {"roe": None, "debt_to_equity_pct": None, "ocf_pat_ratio": None, "margin_trend": None}, dcfg
    )
    assert res["score"] is None
    assert len(res["missing"]) == 4


# ---------------------------------------------------------------- kacholia ---


def test_lens_kacholia_pass(dcfg):
    res = L.lens_kacholia(
        {
            "revenue_trend": "rising",
            "margin_trend": "rising",
            "earnings_surprise_pct": 12.0,
            "institutional_holding_pct": 8.0,
            "institutional_holding_rising": True,
            "cap_tier": "micro",
        },
        dcfg,
    )
    assert res["verdict"] == "PASS"
    _checks_sum_to_100(res)


def test_lens_kacholia_fail(dcfg):
    res = L.lens_kacholia(
        {
            "revenue_trend": "falling",
            "margin_trend": "falling",
            "earnings_surprise_pct": -5.0,
            "institutional_holding_pct": 8.0,
            "institutional_holding_rising": False,
            "cap_tier": "mid_or_larger",
        },
        dcfg,
    )
    assert res["verdict"] == "FAIL"


def test_lens_kacholia_missing_data(dcfg):
    res = L.lens_kacholia(
        {
            "revenue_trend": None,
            "margin_trend": None,
            "earnings_surprise_pct": None,
            "institutional_holding_pct": None,
            "institutional_holding_rising": None,
            "cap_tier": None,
        },
        dcfg,
    )
    assert res["score"] is None
    assert len(res["missing"]) == 5


# ------------------------------------------------------------------ bakshi ---


def _bakshi_inputs(**overrides):
    base = dict(
        shareholding_row={"promoter_pct": 55.0, "pledged_pct": 0.0},
        pledge_veto_reason=None,
        interest_coverage=6.0,
        net_debt_trend="falling",
        ocf_pat_ratio=0.9,
        peg_ratio=1.0,
        pe_percentile_own_history={"percentile": 30.0},
        roce=0.20,
        roce_sustained=True,
    )
    base.update(overrides)
    return base


def test_lens_bakshi_pass(dcfg):
    res = L.lens_bakshi(_bakshi_inputs(), dcfg)
    assert res["verdict"] == "PASS"
    assert res["missing"] == []
    _checks_sum_to_100(res)


def test_lens_bakshi_fail(dcfg):
    res = L.lens_bakshi(
        _bakshi_inputs(
            interest_coverage=1.0,
            net_debt_trend="rising",
            ocf_pat_ratio=0.1,
            peg_ratio=4.0,
            pe_percentile_own_history={"percentile": 95.0},
            roce=0.05,
            roce_sustained=False,
        ),
        dcfg,
    )
    assert res["verdict"] == "FAIL"


def test_lens_bakshi_pledge_veto_forces_avoid(dcfg):
    """The torpedo-avoidance rule: a triggered pledge veto wins over every
    other check, no matter how strong the QARP side looks."""
    res = L.lens_bakshi(
        _bakshi_inputs(pledge_veto_reason="promoter pledge 45% of holding — P1 red flag"),
        dcfg,
    )
    assert res["verdict"] == "AVOID"
    assert any("Torpedo-avoidance veto" in r for r in res["reasons"])


def test_lens_bakshi_missing_shareholding_is_partially_blind_not_a_pass(dcfg):
    """No shareholding.csv coverage must never read as "checked, no
    pledge" — it must say so explicitly and go into `missing`."""
    res = L.lens_bakshi(
        _bakshi_inputs(shareholding_row=None, pledge_veto_reason=None), dcfg
    )
    assert "promoter_pledge_data" in res["missing"]
    assert res["reasons"][0] == "Bakshi lens partially blind: no shareholding.csv"
    # the veto did not fire (no row => no computed reason), so this must
    # NOT silently resolve to AVOID/PASS as if the check had run
    assert res["verdict"] != "AVOID"


def test_lens_bakshi_missing_other_fields_still_scores_present_ones(dcfg):
    res = L.lens_bakshi(
        _bakshi_inputs(interest_coverage=None, net_debt_trend=None, ocf_pat_ratio=None), dcfg
    )
    assert res["score"] is not None
    assert "interest_coverage" in res["missing"]
    assert any("Bakshi lens partially blind: missing" in r for r in res["reasons"])


# --------------------------------------------------------------- greenblatt --


def test_lens_greenblatt_pass(dcfg):
    res = L.lens_greenblatt({"roce": 0.25, "pe": 12.0}, dcfg)
    assert res["verdict"].startswith("PASS")
    assert "proxy (no EV/EBIT data)" in res["verdict"]
    assert any("Magic-Formula proxy" in r for r in res["reasons"])
    _checks_sum_to_100(res)


def test_lens_greenblatt_fail(dcfg):
    res = L.lens_greenblatt({"roce": 0.03, "pe": 60.0}, dcfg)
    assert res["verdict"].startswith("FAIL")
    assert "proxy (no EV/EBIT data)" in res["verdict"]


def test_lens_greenblatt_missing_data(dcfg):
    res = L.lens_greenblatt({"roce": None, "pe": None}, dcfg)
    assert res["score"] is None
    assert "proxy (no EV/EBIT data)" in res["verdict"]
    assert len(res["missing"]) == 2


# ------------------------------------------------------------------ cassel ---


def test_lens_cassel_pass(dcfg):
    res = L.lens_cassel(
        {
            "cap_tier": "micro",
            "promoter_pct": 55.0,
            "revenue_trend_multi_year": "rising",
            "adtv_crore": 0.3,
        },
        dcfg,
    )
    assert res["verdict"] == "PASS"
    assert any("acceptable for the long book only" in r for r in res["reasons"])
    _checks_sum_to_100(res)


def test_lens_cassel_fail(dcfg):
    res = L.lens_cassel(
        {
            "cap_tier": "micro",
            "promoter_pct": 5.0,
            "revenue_trend_multi_year": "falling",
            "adtv_crore": 0.3,
        },
        dcfg,
    )
    assert res["verdict"] == "FAIL"


def test_lens_cassel_requires_micro_cap_tier(dcfg):
    res = L.lens_cassel(
        {"cap_tier": "small", "promoter_pct": 55.0, "revenue_trend_multi_year": "rising"}, dcfg
    )
    assert res["score"] is None
    assert res["verdict"] == "N/A"
    assert "not applicable" in res["reasons"][0]


def test_lens_cassel_missing_cap_tier(dcfg):
    res = L.lens_cassel({"cap_tier": None, "promoter_pct": None, "revenue_trend_multi_year": None}, dcfg)
    assert res["score"] is None
    assert res["missing"] == ["cap_tier"]


# --------------------------------------------------------------- composites --


def _full_short_results(**overrides):
    base = {
        "market_trend": {"score": 80.0, "verdict": "PASS"},
        "stage": {"score": 80.0, "verdict": "PASS"},
        "technicals": {"score": 80.0, "verdict": "PASS"},
        "index_performance": {"score": 80.0, "verdict": "PASS"},
        "liquidity": {"score": 80.0, "verdict": "PASS"},
    }
    base.update(overrides)
    return base


def _full_long_results(**overrides):
    base = {
        "jhunjhunwala": {"score": 80.0, "verdict": "PASS"},
        "buffett": {"score": 80.0, "verdict": "PASS"},
        "kacholia": {"score": 80.0, "verdict": "PASS"},
        "bakshi": {"score": 80.0, "verdict": "PASS"},
        "greenblatt": {"score": 80.0, "verdict": "PASS"},
        "cassel": {"score": 80.0, "verdict": "PASS"},
        "capital": {"score": 80.0, "verdict": "PASS"},
        "liquidity": {"score": 80.0, "verdict": "PASS"},
    }
    base.update(overrides)
    return base


def test_short_term_composite_full_data(dcfg):
    score, reasons, weights_used = L.short_term_composite(_full_short_results(), dcfg)
    assert 0.0 <= score <= 100.0
    assert len(weights_used) == 5
    assert reasons


def test_long_term_composite_full_data(dcfg):
    score, reasons, weights_used = L.long_term_composite(_full_long_results(), dcfg)
    assert 0.0 <= score <= 100.0
    assert len(weights_used) == 8
    assert reasons


def test_composite_redistribution_drops_missing_lens_without_neutral_fill(dcfg):
    """The honesty mechanism (copies decision.py:114's rationale): dropping
    one lens must re-spread its weight proportionally across the rest, and
    must NOT behave as though the missing lens scored a neutral 50."""
    full = _full_short_results()
    score_full, _, weights_full = L.short_term_composite(full, dcfg)

    dropped = _full_short_results(liquidity={"score": None, "verdict": "NO DATA"})
    score_dropped, _, weights_dropped = L.short_term_composite(dropped, dcfg)

    # liquidity's weight must be gone, and re-spread across the other four
    assert "liquidity" not in weights_dropped
    assert len(weights_dropped) == 4
    assert pytest.approx(sum(weights_dropped.values()), abs=1e-6) == 1.0
    for name, w in weights_dropped.items():
        assert w > weights_full[name]

    # every present lens scored identically (80) in both cases, so dropping
    # one must not move the composite AT ALL if it were a true weighted
    # mean of only the present lenses -- confirming no neutral-50 fill
    # dragged it down.
    assert score_dropped == pytest.approx(score_full, abs=0.5)


def test_composite_with_no_lenses_present_is_not_neutral(dcfg):
    empty = {name: {"score": None, "verdict": "NO DATA"} for name in L._SHORT_LENSES}
    score, reasons, weights_used = L.short_term_composite(empty, dcfg)
    assert weights_used == {}
    assert score == pytest.approx(5.0, abs=0.1)  # honest_scale floor, not 50
    assert "missing" in reasons[0]


# -------------------------------------------------------------- the ladder ---


def test_pledge_veto_blocks_any_call(dcfg):
    res = _resolve(dcfg, vetoes=["promoter pledge 45% of holding"])
    assert res["call"] == "AVOID"
    assert "Promoter pledge" in res["call_reason"]


def test_untradeable_liquidity_blocks_the_short_book(dcfg):
    res = _resolve(dcfg, vetoes=["untradeable ADTV for the short book"])
    assert res["call"] == "AVOID"


def test_no_data_at_all_is_a_skip(dcfg):
    res = _resolve(dcfg, short_score=None, long_score=None)
    assert res["call"] == "SKIP"
    assert res["horizon_agreement"] is None


def test_strong_long_weak_short_buys_in_parts(dcfg):
    res = _resolve(dcfg, short_score=30.0, long_score=80.0)
    assert res["call"] == "BUY IN PARTS"


def test_both_horizons_strong_buys_now(dcfg):
    res = _resolve(dcfg, short_score=80.0, long_score=80.0)
    assert res["call"] == "BUY NOW"
    assert res["horizon_agreement"] == "agree"


def test_strong_short_weak_long_is_watch_not_a_buy(dcfg):
    res = _resolve(dcfg, short_score=85.0, long_score=20.0)
    assert res["call"] == "WATCH"
    assert res["horizon_agreement"] == "disagree"


def test_cap_tier_unknown_is_stated_not_hidden(dcfg):
    res = _resolve(dcfg, vetoes=["cap tier unknown — Cassel skipped"])
    assert "cap tier unknown" in res["call_reason"].lower() or "Cap tier is unknown" in res["call_reason"]
    assert res["call"] != "AVOID"


def test_every_call_the_ladder_emits_is_in_the_declared_order(dcfg):
    emitted = {
        _resolve(dcfg, vetoes=["promoter pledge 45%"])["call"],
        _resolve(dcfg, vetoes=["untradeable liquidity"])["call"],
        _resolve(dcfg, short_score=None, long_score=None)["call"],
        _resolve(dcfg, short_score=30.0, long_score=80.0)["call"],
        _resolve(dcfg, short_score=80.0, long_score=80.0)["call"],
        _resolve(dcfg, short_score=85.0, long_score=20.0)["call"],
        _resolve(dcfg, short_score=20.0, long_score=65.0)["call"],
        _resolve(dcfg, short_score=20.0, long_score=20.0)["call"],
    }
    assert emitted <= set(CALL_ORDER)
    assert len(emitted) >= 5


def test_headline_is_short_number_free_and_ends_with_a_period(dcfg):
    branches = [
        dict(vetoes=["promoter pledge 45%"]),
        dict(vetoes=["untradeable liquidity"]),
        dict(short_score=None, long_score=None),
        dict(short_score=30.0, long_score=80.0),
        dict(short_score=80.0, long_score=80.0),
        dict(short_score=85.0, long_score=20.0),
        dict(short_score=20.0, long_score=65.0),
        dict(short_score=20.0, long_score=20.0),
    ]
    for kw in branches:
        res = _resolve(dcfg, **kw)
        headline = res["call_headline"]
        assert headline, f"{res['call']} has no headline ({kw})"
        assert not any(ch.isdigit() for ch in headline), (
            f"{res['call']} headline leaks a number: {headline}"
        )
        assert len(headline) <= 80, f"{res['call']} headline is not short: {headline}"
        assert headline.endswith("."), headline


# --------------------------------------------------------------- purity -----


def test_lenses_module_stays_pure_and_free_of_provider_engine_imports():
    """Copies `tests/test_recoanalyzer.py::
    test_decision_module_stays_pure_and_free_of_engine_imports` (`:913`),
    adapted for `screener.microcap.lenses`. Importing `CALL_ORDER` from
    `screener.recoanalyzer.decision` is fine and expected — that module is
    itself pure per its own docstring — so this checks for provider/engine/
    yfinance/IO markers specifically, not a blanket ban on cross-module
    imports."""
    src = (
        Path(__file__).resolve().parent.parent
        / "screener"
        / "microcap"
        / "lenses.py"
    ).read_text(encoding="utf-8")
    for forbidden in (
        "import yfinance",
        "from .engine",
        "from ..data",
        "from ..fundamentals",
        "from ..strategies",
        "import requests",
        "open(",
        "get_ohlcv",
        "get_fundamentals",
        "get_index_ohlcv",
        "datetime.now",
        "Path(",
    ):
        assert forbidden not in src, f"lenses.py must not contain {forbidden!r}"
