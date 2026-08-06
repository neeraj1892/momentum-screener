"""Plan 11 step 29: weekly/monthly stage classification needs 150+ bars of
its OWN resampled timeframe. At the live-scan's `data.lookback_days`
(~400 calendar days => ~274 trading sessions), that's never enough, so
weekly/monthly stage silently reads None and `trend_long` falls back to
the daily read — every "Long-term Uptrend" label was really just the
daily chart's read wearing a costume. `analyze_narrative`'s new optional
`long_df`/`long_benchmark` (an opt-in deeper fetch, `data.long_lookback_days`)
fixes this WITHOUT changing the default (short-history) call site."""

import numpy as np
import pandas as pd

from screener.config import load_config
from screener.indicators.engine import compute_snapshot
from screener.narrative import analyze_narrative


def _make_fixture(up_days, up_drift, up_vol, down_days, down_drift, down_vol, seed):
    rng = np.random.default_rng(seed)
    rets = np.concatenate([
        rng.normal(up_drift, up_vol, up_days),
        rng.normal(down_drift, down_vol, down_days),
    ])
    close = 500 * np.exp(np.cumsum(rets))
    days = len(rets)
    spread = np.abs(rng.normal(0.005, 0.002, days))
    idx = pd.bdate_range(end="2026-07-31", periods=days)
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


def _fixture():
    """~900 trading days: an 850-day uptrend followed by a sharp, short
    (50-day) decline. Engineered (empirically, see plan 11 step 29 work)
    so that the SHORT (274-day, ordinary scan-depth) daily read is
    dominated by the decline -> Stage 4, while the FULL 900-day history's
    weekly view stays anchored above its much slower-moving 150-WEEK MA
    -> Stage 2. A clean, provable daily-vs-weekly divergence."""
    df = _make_fixture(850, 0.0018, 0.010, 50, -0.0028, 0.012, seed=3)
    bench = _make_fixture(850, 0.0006, 0.008, 50, -0.0005, 0.008, seed=99)
    return df, bench


def test_weekly_stage_none_without_long_history(cfg):
    """Ordinary (short) scan-depth call site, unchanged: with only ~274
    trading days, weekly stage classification can't clear its own 150-bar
    floor and reads None — same behaviour as before this step."""
    df, bench = _fixture()
    short_df, short_bench = df.tail(274), bench.tail(274)
    snap = compute_snapshot(short_df, short_bench, cfg)
    result = analyze_narrative("TEST", short_df, short_bench, snap, cfg)
    assert result is not None
    assert result.timeframe_views.get("weekly", {}).get("stage") is None
    # plan 11 review remediation step 27: the dashboard's "Long-term"
    # label must self-report this is the thin, daily-derived fallback,
    # not a genuine monthly read wearing a costume.
    assert result.trend_long_basis == "daily-derived"


def test_weekly_stage_is_real_and_independent_of_the_daily_read(cfg):
    """Acceptance (plan 11 step 29): with >=750 trading days available via
    `long_df`/`long_benchmark`, weekly stage classification is non-None and
    PROVABLY independent of the daily read — the fixture is built so the
    two disagree (daily Stage 4 decline; weekly Stage 2 advance), and the
    weekly view must show its OWN answer, not the daily one silently
    substituted in."""
    df, bench = _fixture()
    assert len(df) >= 750
    short_df, short_bench = df.tail(274), bench.tail(274)
    snap = compute_snapshot(short_df, short_bench, cfg)

    result = analyze_narrative(
        "TEST", short_df, short_bench, snap, cfg,
        long_df=df, long_benchmark=bench,
    )
    assert result is not None
    assert result.stage == 4  # the daily read, over the short/ordinary window
    weekly_stage = result.timeframe_views["weekly"]["stage"]
    assert weekly_stage == 2  # the genuine weekly read — different from daily
    assert weekly_stage != result.stage
    # plan 11 review remediation step 27: a genuine long_df backs this
    # read, so the chip must say so rather than "daily-derived".
    assert result.trend_long_basis == "monthly"
