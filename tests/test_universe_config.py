from screener.config import load_config
from screener.data.universe import load_constituents, passes_tradability
from tests.conftest import make_ohlcv


def test_config_loads_and_overrides():
    cfg = load_config(overrides={"scoring": {"top_n": 3}})
    assert int(cfg.scoring.top_n) == 3
    assert abs(sum(float(v) for v in cfg.scoring.weights.as_dict().values()) - 1.0) < 1e-9


def test_snapshot_constituents_clean():
    df = load_constituents(refresh=False)
    assert len(df) > 400
    assert not df["symbol"].str.startswith("DUMMY").any()
    assert df["symbol"].is_unique


def test_tradability_price_floor():
    df = make_ohlcv(start_price=50, seed=61)
    ok, reason = passes_tradability(df, 100, 20, 3)
    assert not ok and "price" in reason


def test_tradability_liquidity_floor():
    df = make_ohlcv(start_price=500, base_volume=1_000, seed=62)
    ok, reason = passes_tradability(df, 100, 20, 3)
    assert not ok and "ADTV" in reason


def test_tradability_passes_liquid_stock():
    df = make_ohlcv(start_price=800, base_volume=5_000_000, seed=63)
    ok, _ = passes_tradability(df, 100, 20, 3)
    assert ok
