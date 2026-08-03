import pytest

from screener.narrative.context import NarrativeContext
from screener.narrative.evidence import build_evidence
from screener.narrative.waves import Pivot, WaveLeg
import pandas as pd


def _leg(direction, kind):
    p0 = Pivot(pd.Timestamp("2024-01-01"), 100.0, "low")
    p1 = Pivot(pd.Timestamp("2024-01-10"), 110.0, "high")
    return WaveLeg(p0, p1, direction, kind, 10.0 if direction == "up" else -10.0, None)


def _bullish_ctx():
    return NarrativeContext(
        stage=2,
        snapshot={
            "sma150_slope_pct": 2.0,
            "rel_volume": 1.5,
            "obv_rising": True,
            "rs_63d": 5.0,
            "macd_bullish": True,
        },
        leg=_leg("up", "impulse"),
        confluence={"consistent": True},
    )


def test_weighted_evidence_ranked_descending_and_capped():
    result = build_evidence(_bullish_ctx())
    weights = [c["weight_pct"] for c in result["contributions"]]
    assert weights == sorted(weights, reverse=True)
    # top contribution is the highest-weight passing check (rising MA slope, 25%)
    assert result["contributions"][0]["weight_pct"] == 25
    assert result["weighted_evidence"]  # signed strings present
    assert result["evidence_score"] < 100
    assert 5 <= result["evidence_score"] <= 95


@pytest.mark.parametrize(
    "ctx",
    [
        NarrativeContext(
            stage=2,
            snapshot={
                "sma150_slope_pct": 99.0,
                "rel_volume": 9.0,
                "obv_rising": True,
                "rs_252d": 99.0,
                "macd_bullish": True,
            },
            leg=_leg("up", "impulse"),
            confluence={"consistent": True},
        ),
        NarrativeContext(
            stage=4,
            snapshot={
                "sma150_slope_pct": -99.0,
                "rel_volume": 0.1,
                "obv_rising": False,
                "rs_252d": -99.0,
                "macd_bullish": False,
            },
            leg=_leg("down", "corrective"),
            confluence={"consistent": False},
        ),
    ],
)
def test_evidence_score_never_hits_extremes(ctx):
    score = build_evidence(ctx)["evidence_score"]
    assert 5 <= score <= 95
