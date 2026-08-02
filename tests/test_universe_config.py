import pandas as pd

from screener.config import load_config
from screener.data.universe import load_constituents, passes_tradability
from tests.conftest import make_ohlcv


def test_config_loads_and_overrides():
    cfg = load_config(overrides={"scoring": {"top_n": 3}})
    assert int(cfg.scoring.top_n) == 3
    assert (
        abs(sum(float(v) for v in cfg.scoring.weights.as_dict().values()) - 1.0) < 1e-9
    )


def test_snapshot_constituents_clean():
    df = load_constituents(refresh=False)
    assert len(df) > 400
    assert not df["symbol"].str.startswith("DUMMY").any()
    assert df["symbol"].is_unique


def test_snapshot_constituents_industry_unchanged():
    # refresh=False (offline/test mode) skips FinanceDatabase enrichment,
    # so sector/industry_group are present but null, and the pre-existing
    # `industry` field — which FINANCIAL_INDUSTRIES gating keys off — is
    # untouched.
    df = load_constituents(refresh=False)
    assert "sector" in df.columns and "industry_group" in df.columns
    assert df["sector"].isna().all()
    assert df["industry_group"].isna().all()
    bank_row = df[df["symbol"] == "PNB"]
    assert not bank_row.empty
    assert bank_row.iloc[0]["industry"].strip().lower() == "financial services"


def test_financedatabase_enrichment_live():
    # refresh=True attempts the live FinanceDatabase network fetch; skip if
    # unavailable in this environment rather than failing the suite.
    offline = load_constituents(refresh=False)
    df = load_constituents(refresh=True)
    reliance = df[df["symbol"] == "RELIANCE"]
    assert not reliance.empty
    sector = reliance.iloc[0]["sector"]
    if sector is None or (isinstance(sector, float) and pd.isna(sector)):
        import pytest

        pytest.skip("FinanceDatabase enrichment unavailable in this environment")
    assert sector == "Energy"
    assert reliance.iloc[0]["industry_group"] == "Energy"
    # existing `industry` column is exactly what it was before enrichment.
    offline_industry = offline.loc[offline["symbol"] == "RELIANCE", "industry"].iloc[0]
    assert reliance.iloc[0]["industry"] == offline_industry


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
