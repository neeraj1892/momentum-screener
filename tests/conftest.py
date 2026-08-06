"""Synthetic, seeded OHLCV fixtures — deterministic across runs."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from screener.config import load_config  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_scan_registry(tmp_path, monkeypatch):
    """`run_scan` unconditionally persists to `JsonScanRegistry()`'s default
    path -- without this, every test invocation of run_scan (directly or via
    the web app) appends to the real, project-root `.state/scan_registry.json`
    (measured at 24 MB). Scoped to JsonScanRegistry specifically, not the
    general `paths.STATE_DIR` constant, so it doesn't disturb
    test_state_paths_anchor_to_project_root's coverage of the (deliberately
    unchanged) root-anchoring resolver."""
    import screener.registry as registry_module

    original_init = registry_module.JsonScanRegistry.__init__

    def _patched_init(self, path=None):
        if path is None:
            path = tmp_path / ".state" / "scan_registry.json"
        original_init(self, path=path)

    monkeypatch.setattr(registry_module.JsonScanRegistry, "__init__", _patched_init)


@pytest.fixture(autouse=True)
def _block_live_nselib_calls(monkeypatch):
    """Tests must never make real NSE network calls. NSEProvider wraps
    every nselib call in try/except and returns None on failure (it must
    survive nselib's demonstrated fragility in production), so forcing
    these to raise here degrades to a clean no-op — a safety net on top of
    disabling providers.nse.enabled in the shared `cfg` fixture, since many
    tests build their own load_config(overrides=...) and could easily omit
    that override."""

    def _blocked(*_a, **_k):
        raise RuntimeError("nselib network calls are blocked in tests")

    try:
        import nselib.capital_market as _cm

        monkeypatch.setattr(_cm, "deliverable_position_data", _blocked, raising=False)
        monkeypatch.setattr(_cm, "event_calendar_for_equity", _blocked, raising=False)
        import nselib.capital_market.capital_market_data as _cmd

        monkeypatch.setattr(_cmd, "fii_dii_trading_activity", _blocked, raising=False)
        monkeypatch.setattr(_cmd, "event_calendar_for_equity", _blocked, raising=False)
    except ImportError:
        pass
    yield


def make_ohlcv(
    days: int = 400,
    start_price: float = 500.0,
    daily_drift: float = 0.0008,
    daily_vol: float = 0.012,
    seed: int = 42,
    base_volume: float = 1_000_000,
) -> pd.DataFrame:
    """Geometric random walk with seeded RNG -> reproducible OHLCV."""
    rng = np.random.default_rng(seed)
    rets = rng.normal(daily_drift, daily_vol, days)
    close = start_price * np.exp(np.cumsum(rets))
    spread = np.abs(rng.normal(0.006, 0.003, days))
    high = close * (1 + spread)
    low = close * (1 - spread)
    open_ = np.concatenate([[start_price], close[:-1]]) * (
        1 + rng.normal(0, 0.002, days)
    )
    volume = base_volume * np.exp(rng.normal(0, 0.3, days))
    idx = pd.bdate_range(end="2026-07-31", periods=days)
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": volume},
        index=idx,
    )


def make_uptrend(days: int = 400, seed: int = 7) -> pd.DataFrame:
    """Healthy uptrend: positive drift, moderate vol, volume expansion late."""
    df = make_ohlcv(days, daily_drift=0.0016, daily_vol=0.011, seed=seed)
    # gentle late-stage volume expansion + tightening range (constructive base)
    df.iloc[-15:, df.columns.get_loc("volume")] *= 1.8
    # deterministic constructive finish: last 10 sessions grind mildly higher
    anchor = df["close"].iloc[-11]
    grind = anchor * (1 + 0.004 * np.arange(1, 11))
    df.iloc[-10:, df.columns.get_loc("close")] = grind
    df["high"] = df[["high", "close"]].max(axis=1)
    df["low"] = df[["low", "close"]].min(axis=1)
    return df


def make_downtrend(days: int = 400, seed: int = 9) -> pd.DataFrame:
    return make_ohlcv(days, daily_drift=-0.0015, daily_vol=0.016, seed=seed)


def make_basing(days: int = 400, seed: int = 4) -> pd.DataFrame:
    """Prior decline, now flat/choppy near the lows — Stage 1."""
    rng = np.random.default_rng(seed)
    decline = rng.normal(-0.0025, 0.012, days - 120)
    base = rng.normal(0.0001, 0.006, 120)  # flat drift, low vol
    rets = np.concatenate([decline, base])
    close = 500 * np.exp(np.cumsum(rets))
    idx = pd.bdate_range(end="2026-07-31", periods=days)
    spread = np.abs(rng.normal(0.005, 0.002, days))
    return pd.DataFrame(
        {
            "open": np.concatenate([[500], close[:-1]]),
            "high": close * (1 + spread),
            "low": close * (1 - spread),
            "close": close,
            "volume": 1_000_000 * np.exp(rng.normal(0, 0.3, days)),
        },
        index=idx,
    )


def make_topping(days: int = 400, seed: int = 1) -> pd.DataFrame:
    """Prior uptrend, now flat/choppy near the highs — Stage 3."""
    rng = np.random.default_rng(seed)
    up = rng.normal(0.0016, 0.010, days - 100)
    top = rng.normal(0.0000, 0.007, 100)  # stalling at highs
    rets = np.concatenate([up, top])
    close = 500 * np.exp(np.cumsum(rets))
    idx = pd.bdate_range(end="2026-07-31", periods=days)
    spread = np.abs(rng.normal(0.005, 0.002, days))
    return pd.DataFrame(
        {
            "open": np.concatenate([[500], close[:-1]]),
            "high": close * (1 + spread),
            "low": close * (1 - spread),
            "close": close,
            "volume": 1_000_000 * np.exp(rng.normal(0, 0.3, days)),
        },
        index=idx,
    )


def make_value_setup(
    days_up: int = 250, days_down: int = 100, days_stab: int = 60, seed: int = 25
) -> pd.DataFrame:
    """Quality-stock chart: long rise, ~30% decline, then stabilization."""
    rng = np.random.default_rng(seed)
    r1 = rng.normal(0.0015, 0.009, days_up)
    r2 = rng.normal(-0.0034, 0.010, days_down)  # ~-35% leg down
    r3 = rng.normal(0.0004, 0.004, days_stab)  # basing, gentle recovery
    rets = np.concatenate([r1, r2, r3])
    close = 500 * np.exp(np.cumsum(rets))
    days = len(rets)
    spread = np.abs(rng.normal(0.005, 0.002, days))
    df = pd.DataFrame(
        {
            "open": np.concatenate([[500], close[:-1]]),
            "high": close * (1 + spread),
            "low": close * (1 - spread),
            "close": close,
            "volume": 1_000_000 * np.exp(rng.normal(0, 0.3, days)),
        },
        index=pd.bdate_range(end="2026-07-31", periods=days),
    )
    return df


def make_bear_benchmark(days: int = 400, seed: int = 23) -> pd.DataFrame:
    """Benchmark in a clear downtrend: below falling 200 EMA."""
    return make_ohlcv(days, daily_drift=-0.0012, daily_vol=0.009, seed=seed)


def make_bull_benchmark(days: int = 400, seed: int = 1) -> pd.DataFrame:
    """Benchmark in a clear uptrend: above rising 200 EMA, 50 > 200."""
    return make_ohlcv(days, daily_drift=0.0008, daily_vol=0.008, seed=seed)


def make_healthy_uptrend(seed: int = 7) -> pd.DataFrame:
    """Uptrend with a constructive finish that passes every momentum gate:
    gentle alternating up/down closes (RSI stays in band) + volume pickup."""
    df = make_ohlcv(400, daily_drift=0.0013, daily_vol=0.009, seed=seed)
    anchor = df["close"].iloc[-13]
    pattern = np.array(
        [
            1.004,
            0.999,
            1.005,
            0.998,
            1.004,
            1.000,
            1.005,
            0.999,
            1.004,
            1.001,
            1.005,
            1.002,
        ]
    )
    df.iloc[-12:, df.columns.get_loc("close")] = anchor * np.cumprod(pattern)
    df["high"] = df[["high", "close"]].max(axis=1)
    df["low"] = df[["low", "close"]].min(axis=1)
    df.iloc[-10:, df.columns.get_loc("volume")] *= 1.7
    return df


def make_healthy_pullback(
    seed: int = 2, pullback_pct: float = 6.0, pullback_days: int = 12, bounce_days: int = 4
) -> pd.DataFrame:
    """Long uptrend (rising 150-day MA, well above the recent pullback low)
    that just pulled back through the 20/50-EMA zone on quiet volume — the
    exact bar `narrative/correction.py` calls a 'Healthy Pullback' but that
    monitor.py's old EMA-stack-alignment rule used to force an EXIT on
    (plan 11 step 20). Volume is deliberately damped on the dip (the
    'healthy' tell) and the decline stops a few sessions before the last
    bar so the current close isn't the rolling-window's own low (which
    would otherwise trip the weak-support veto)."""
    rng = np.random.default_rng(seed)
    days = 400
    rets = rng.normal(0.0013, 0.009, days)
    close = 500 * np.exp(np.cumsum(rets))
    peak_idx = days - pullback_days - 1
    peak = close[peak_idx]
    decline_len = pullback_days - bounce_days
    decline = peak * (1 - pullback_pct / 100 * np.linspace(0.1, 1.0, decline_len))
    bottom = decline[-1]
    bounce = bottom * (1 + 0.003 * np.arange(1, bounce_days + 1))
    close[peak_idx + 1 : peak_idx + 1 + decline_len] = decline
    close[peak_idx + 1 + decline_len :] = bounce
    spread = np.abs(rng.normal(0.004, 0.0015, days))
    volume = 1_000_000 * np.exp(rng.normal(0, 0.15, days))
    volume[peak_idx + 1 :] *= 0.6  # quiet volume on the dip
    idx = pd.bdate_range(end="2026-07-31", periods=days)
    return pd.DataFrame(
        {
            "open": np.concatenate([[500], close[:-1]]),
            "high": close * (1 + spread),
            "low": close * (1 - spread),
            "close": close,
            "volume": volume,
        },
        index=idx,
    )


@pytest.fixture
def cfg():
    # Tests must be hermetic regardless of config.yaml's live-provider
    # defaults — nse (nselib) is a real network scraper; force it off here
    # so no test silently depends on NSE being reachable. Tests that
    # specifically exercise the live nse path build their own config with
    # an explicit override instead of using this fixture.
    return load_config(overrides={"providers": {"nse": {"enabled": False}}})


@pytest.fixture
def uptrend():
    return make_uptrend()


@pytest.fixture
def downtrend():
    return make_downtrend()


@pytest.fixture
def benchmark():
    return make_ohlcv(days=400, daily_drift=0.0005, daily_vol=0.008, seed=1)
