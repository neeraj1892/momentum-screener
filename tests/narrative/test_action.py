import pandas as pd
import pytest

from screener.config import load_config
from screener.narrative.context import NarrativeContext
from screener.narrative.rating import build_action, build_portfolio_role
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


def test_stage1_condition_is_quantified_with_the_150ma_level():
    a = build_action(_ctx(1), _trend("Sideways"), None, HEALTH, EVID, CFG)
    cond = a["conditions_to_change"][0]
    assert "100.00" in cond  # sma150 from _ctx's snapshot
    assert "volume" in cond


def test_wait_condition_is_quantified_with_sma150_and_high_52w():
    ctx = NarrativeContext(
        stage=None,
        snapshot={"close": 100.0, "sma150": 95.0, "high_52w": 120.0},
        leg=None,
        confluence={"consistent": True},
    )
    a = build_action(ctx, _trend("Unknown"), None, HEALTH, EVID, CFG)
    cond = a["conditions_to_change"][0]
    assert "95.00" in cond
    assert "120.00" in cond


@pytest.mark.parametrize(
    "stage,opportunity_rating,ext_pct,corr,expected",
    [
        (1, None, None, None, "Watchlist"),
        (2, "Excellent", 5.0, None, "New Position"),
        (2, None, 30.0, None, "Hold Existing"),
        (2, None, 5.0, {"classification": "Healthy Pullback"}, "Add on Pullback"),
        (2, None, 5.0, {"classification": "Distribution"}, "Partial Profit Booking"),
        (3, None, None, None, "Partial Profit Booking"),
        (4, None, None, None, "Watchlist"),
    ],
)
def test_portfolio_role_keyed_off_modulators_not_action(
    stage, opportunity_rating, ext_pct, corr, expected
):
    role = build_portfolio_role(stage, opportunity_rating, ext_pct, corr, CFG)
    assert role == expected
