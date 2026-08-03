import pandas as pd
import pytest

from screener.config import load_config
from screener.narrative.context import NarrativeContext
from screener.narrative.rating import build_action
from screener.narrative.waves import Pivot, WaveLeg

CFG = load_config()

VOCAB = {"Buy", "Wait", "Hold", "Reduce", "Watchlist", "Avoid"}


def _ctx(stage, ext_pct=5.0):
    close = 100.0 * (1 + ext_pct / 100)
    return NarrativeContext(
        stage=stage,
        snapshot={"close": close, "sma150": 100.0},
        leg=None,
        confluence={"consistent": True},
    )


def _trend(short):
    return {"long_term": "Uptrend", "intermediate": "Uptrend", "short_term": short}


EVID = {"bullish": [], "bearish": []}
HEALTH = {}


@pytest.mark.parametrize(
    "stage,short,corr,expected",
    [
        (2, "Uptrend", None, "Buy"),
        (2, "Downtrend", {"classification": "Healthy Pullback"}, "Hold"),
        (2, "Downtrend", {"classification": "Distribution"}, "Reduce"),
        (1, "Sideways", None, "Watchlist"),
        (3, "Downtrend", None, "Reduce"),
        (4, "Downtrend", None, "Avoid"),
        (None, "Unknown", None, "Wait"),
    ],
)
def test_decision_table(stage, short, corr, expected):
    a = build_action(_ctx(stage), _trend(short), corr, HEALTH, EVID, CFG)
    assert a["action"] == expected
    assert a["action"] in VOCAB or expected in VOCAB


def test_extended_stage2_uptrend_holds_not_buys():
    a = build_action(_ctx(2, ext_pct=30.0), _trend("Uptrend"), None, HEALTH, EVID, CFG)
    assert a["action"] == "Hold"


def test_honesty_contract_fields():
    a = build_action(_ctx(2), _trend("Uptrend"), None, HEALTH, EVID, CFG)
    assert a["calibrated"] is False
    assert a["disclaimer"]
    assert "not backtested" in a["disclaimer"]
    assert a["conditions_to_change"]
