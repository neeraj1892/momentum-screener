from screener.narrative.context import NarrativeContext
from screener.narrative.evidence import build_evidence
from screener.narrative.waves import Pivot, WaveLeg
import pandas as pd


def _leg(direction, kind):
    p0 = Pivot(pd.Timestamp("2024-01-01"), 100.0, "low")
    p1 = Pivot(pd.Timestamp("2024-01-10"), 110.0, "high")
    return WaveLeg(p0, p1, direction, kind, 10.0 if direction == "up" else -10.0, None)


def test_bullish_snapshot_outweighs_bearish():
    ctx = NarrativeContext(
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
    result = build_evidence(ctx)
    assert len(result["bullish"]) > len(result["bearish"])
    assert result["evidence_score"] > 50


def test_bearish_snapshot_outweighs_bullish():
    ctx = NarrativeContext(
        stage=4,
        snapshot={
            "sma150_slope_pct": -3.0,
            "rel_volume": 0.6,
            "obv_rising": False,
            "rs_63d": -8.0,
            "macd_bullish": False,
        },
        leg=_leg("down", "corrective"),
        confluence={"consistent": False},
    )
    result = build_evidence(ctx)
    assert len(result["bearish"]) > len(result["bullish"])
    assert result["evidence_score"] < 50
