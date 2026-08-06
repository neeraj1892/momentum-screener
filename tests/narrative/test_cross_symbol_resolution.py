"""Cross-symbol resolution of the narrative engine.

Regression cover for a measured defect: across 6 stocks from unrelated sectors
(pharma, 2x NBFC, sugar, EV two-wheeler, diversified financials) the confluence,
evidence, narrative, risk and wave-confidence fields were byte-identical, as
were the "why this stock" and thesis strings — while health, trend-quality,
base and accumulation (the metrics built from continuous magnitudes) varied.
Cause: booleans scored with fixed weights, then CLAMPED to [5,95], so every
healthy Stage-2 stock landed on the same saturated value.

Per-symbol validation cannot catch this — each value was individually legal —
so these tests work on a cohort.
"""

import pandas as pd
import pytest

from screener.config import load_config
from screener.indicators.engine import compute_snapshot
from screener.narrative import analyze_narrative
from screener.narrative.confluence import check_consistency
from screener.narrative.context import NarrativeContext
from screener.narrative.evidence import build_evidence
from screener.narrative.validate import (
    _COHORT_MIN_SYMBOLS,
    validate_narrative_cohort,
)
from screener.narrative.waves import Pivot, WaveLeg, wave_read
from tests.conftest import (
    make_basing,
    make_bull_benchmark,
    make_downtrend,
    make_topping,
    make_uptrend,
)

CFG = load_config()


@pytest.fixture(scope="module")
def cohort():
    """A heterogeneous cohort — what a real scan looks like: different stages,
    directions and volume behaviour, not 24 copies of one shape."""
    bench = make_bull_benchmark()
    out = []
    for name, builder in (
        ("UP", make_uptrend),
        ("DN", make_downtrend),
        ("BASE", make_basing),
        ("TOP", make_topping),
    ):
        for seed in (3, 7, 11, 17, 23, 31):
            df = builder(days=400, seed=seed)
            result = analyze_narrative(
                f"{name}{seed}", df, bench, compute_snapshot(df, bench, CFG), CFG
            )
            if result is not None:
                out.append(result)
    return out


def test_cohort_is_large_enough_for_the_check_to_apply(cohort):
    assert len(cohort) >= _COHORT_MIN_SYMBOLS


def test_heterogeneous_cohort_has_no_degenerate_narrative_field(cohort):
    assert validate_narrative_cohort(cohort) == []


def test_headline_scores_actually_discriminate(cohort):
    """The specific fields reported identical. Each is built from continuous
    inputs, so on 24 varied symbols they must take many values."""
    for field in ("evidence_score", "narrative_score", "risk_score"):
        distinct = {getattr(r, field) for r in cohort}
        assert len(distinct) > len(cohort) / 3, (
            f"{field} took only {len(distinct)} values across {len(cohort)} symbols"
        )


def test_why_this_stock_is_per_symbol(cohort):
    whys = [" | ".join(r.why_this_stock or []) for r in cohort]
    assert len(set(whys)) > len(cohort) / 2


def test_evidence_scores_are_not_pinned_to_the_honesty_cap(cohort):
    """The old `min(95, max(5, raw*100))` collapsed every symbol with a raw
    fraction >=0.95 onto exactly 95.0. Rescaling keeps the bound without
    eating the ordering."""
    at_cap = [r.symbol for r in cohort if r.evidence_score == 95.0]
    assert len(at_cap) <= 1, f"{len(at_cap)} symbols pinned at the 95 cap: {at_cap}"
    for r in cohort:
        assert 5 <= r.evidence_score <= 95


def test_validator_has_teeth_against_a_constant_field(cohort):
    """Guard the guard: if `validate_narrative_cohort` cannot fail, its silence
    above means nothing."""

    class _Degenerate:
        symbol = "X"
        evidence_score = 95.0
        narrative_score = 95.0
        risk_score = 5.0
        confluence_score = 95.0
        structural_quality = 95.0
        wave_confidence = 0.95
        trend_intermediate = "Unknown"
        why_this_stock = ["150-day MA slope is rising +25%"]
        thesis_summary = {"primary_thesis": "stage 2, evidence score 95/100"}

    degenerate = [_Degenerate() for _ in range(_COHORT_MIN_SYMBOLS + 4)]
    violations = validate_narrative_cohort(degenerate)
    assert "cohort_field_constant:evidence_score" in violations
    assert "cohort_field_constant:risk_score" in violations
    assert "cohort_field_constant:why_this_stock" in violations
    assert "cohort_field_constant:confluence_score" in violations


def test_below_minimum_cohort_size_reports_nothing(cohort):
    """A constant field across 3 symbols is unremarkable — don't cry wolf."""
    assert validate_narrative_cohort(cohort[:3]) == []


# -- evidence display ------------------------------------------------------


def _leg(direction="up", kind="impulse", pct=10.0):
    return WaveLeg(
        Pivot(pd.Timestamp("2024-01-01"), 100.0, "low"),
        Pivot(pd.Timestamp("2024-01-10"), 110.0, "high"),
        direction,
        kind,
        pct,
        None,
    )


def _ctx(**snap):
    base = {
        "sma150_slope_pct": 4.2,
        "rel_volume": 1.7,
        "obv_rising": True,
        "rs_63d": 11.3,
        "macd_bullish": True,
    }
    base.update(snap)
    return NarrativeContext(
        stage=2,
        snapshot=base,
        leg=_leg(),
        confluence={"consistent": True, "confirmed": True, "timeframes_effective": 3},
    )


def test_displayed_evidence_weights_sum_to_100():
    """`weight_pct` is each factor's raw model weight; printing those as shares
    of one whole made the displayed list sum to 110-120%."""
    ev = build_evidence(_ctx())
    shares = [c["share_pct"] for c in ev["contributions"]]
    assert shares and abs(sum(shares) - 100) <= 1


def test_weighted_evidence_strings_use_the_normalized_share():
    ev = build_evidence(_ctx())
    printed = [
        int(s.rsplit(" ", 1)[-1].rstrip("%").lstrip("+−-"))
        for s in ev["weighted_evidence"]
    ]
    assert abs(sum(printed) - 100) <= 2


def test_evidence_labels_carry_measured_magnitudes():
    """A pass/fail label alone says only THAT a condition held, which is why
    two unrelated Stage-2 stocks produced identical prose."""
    ev = build_evidence(_ctx())
    slope = next(c for c in ev["contributions"] if c["factor"] == "rising_ma_slope")
    assert "4.2%" in slope["label"]
    rs = next(
        c for c in ev["contributions"] if c["factor"] == "positive_relative_strength"
    )
    assert "11.3%" in rs["label"]


def test_same_checks_different_magnitudes_read_differently():
    a = build_evidence(_ctx(sma150_slope_pct=1.1, rs_63d=2.0))
    b = build_evidence(_ctx(sma150_slope_pct=9.9, rs_63d=30.0))
    assert a["bullish"] != b["bullish"]


def test_timeframes_aligned_requires_confirmed_not_merely_uncontradicted():
    """Keyed off `consistent`, this check fired for every symbol whose
    weekly/monthly stage was simply unavailable, adding a constant +15% to
    every thesis."""
    untested = _ctx()
    untested.confluence = {
        "consistent": True,
        "confirmed": False,
        "timeframes_effective": 1,
    }
    assert "monthly/weekly/daily timeframes aligned" not in build_evidence(untested)[
        "bullish"
    ]
    assert "monthly/weekly/daily timeframes aligned" in build_evidence(_ctx())["bullish"]


# -- confluence ------------------------------------------------------------


def test_untested_timeframes_do_not_score_as_full_confluence():
    """At the live-scan lookback, weekly/monthly classify_stage returns None,
    so stage-consistency was TRIVIALLY true and all three timeframes counted
    as aligned — pinning every symbol to the cap."""
    partial = check_consistency(
        {
            "monthly": {"direction": "up", "stage": None},
            "weekly": {"direction": "up", "stage": None},
            "daily": {"direction": "up", "stage": 2},
        },
        CFG,
    )
    assert partial["timeframes_effective"] == 1
    assert partial["confirmed"] is False
    assert partial["confluence_score"] < 95.0

    full = check_consistency(
        {
            "monthly": {"direction": "up", "stage": 2},
            "weekly": {"direction": "up", "stage": 2},
            "daily": {"direction": "up", "stage": 2},
        },
        CFG,
    )
    assert full["timeframes_effective"] == 3
    assert full["confirmed"] is True
    assert full["confluence_score"] == 95.0
    assert full["confluence_score"] > partial["confluence_score"]


def test_confluence_never_below_the_honesty_floor():
    assert (
        check_consistency({"daily": {"direction": None, "stage": None}}, CFG)[
            "confluence_score"
        ]
        >= 5.0
    )


# -- waves -----------------------------------------------------------------


def test_alternate_confidence_is_not_a_function_of_the_primary():
    """`headroom = max(1, min(conf-1, 95-conf))` made the alternate a pure
    function of the primary: at conf=95 it could only ever be 1%."""
    legs = [_leg(pct=10.0), _leg("down", "corrective", pct=-4.0)]
    high = wave_read(legs, 0.95)
    low = wave_read(legs, 0.60)
    assert high["alternates"][0]["confidence_pct"] == low["alternates"][0][
        "confidence_pct"
    ], "alternate confidence still moves with the primary's number"
    assert high["alternates"][0]["confidence_pct"] > 5


def test_wave_read_declares_it_is_not_a_probability_pair():
    legs = [_leg(pct=10.0), _leg("down", "corrective", pct=-4.0)]
    assert wave_read(legs, 0.9)["not_a_probability_pair"] is True


# -- thesis ----------------------------------------------------------------


def test_biggest_risk_is_a_phrase_with_a_number_not_a_bare_token(cohort):
    """It used to emit the raw component name ('gap') — jargon, and one of only
    six tokens, so it was identical across most picks."""
    values = [(r.thesis_summary or {}).get("biggest_risk") for r in cohort]
    assert all(v for v in values)
    assert all(v not in {"gap", "market", "volatility", "liquidity", "event",
                         "structural"} for v in values)
    assert len(set(values)) > 1
