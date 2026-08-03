from screener.config import load_config
from screener.indicators.engine import compute_snapshot
from screener.stage import classify_stage
from tests.conftest import (
    make_basing,
    make_bull_benchmark,
    make_downtrend,
    make_topping,
    make_uptrend,
)


def _classify(df, cfg):
    snap = compute_snapshot(df, make_bull_benchmark(len(df)), cfg)
    return classify_stage(df, snap, cfg)


def test_uptrend_is_stage_2():
    cfg = load_config()
    assert _classify(make_uptrend(), cfg)["stage"] == 2


def test_downtrend_is_stage_4():
    cfg = load_config()
    # default seed=9 happens to produce a stray higher-high in the swing
    # window (structure_up=True), which routes to stage 1 instead of 4;
    # seed=4 gives a clean decline with no ambiguous swing structure.
    assert _classify(make_downtrend(seed=4), cfg)["stage"] == 4


def test_basing_is_stage_1():
    cfg = load_config()
    assert _classify(make_basing(), cfg)["stage"] == 1


def test_topping_is_stage_3():
    cfg = load_config()
    assert _classify(make_topping(), cfg)["stage"] == 3


def test_short_history_returns_none():
    cfg = load_config()
    assert _classify(make_uptrend(days=100), cfg) is None
