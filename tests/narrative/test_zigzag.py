import numpy as np
import pandas as pd

from screener.narrative.zigzag import find_zigzag


def _bars(closes):
    idx = pd.bdate_range("2024-01-01", periods=len(closes))
    closes = np.array(closes, dtype=float)
    return pd.DataFrame(
        {
            "open": closes,
            "high": closes * 1.001,
            "low": closes * 0.999,
            "close": closes,
            "volume": 1_000_000,
        },
        index=idx,
    )


def test_three_leg_series_yields_three_pivots():
    # up 10%, down 7%, up 12% — built from explicit turning points
    up1 = np.linspace(100, 110, 20)
    down1 = np.linspace(110, 102.3, 15)
    up2 = np.linspace(102.3, 114.6, 20)
    df = _bars(np.concatenate([up1, down1, up2]))
    pivots = find_zigzag(df, pct_threshold=5.0)
    assert len(pivots) == 3
    assert pivots[0].kind == "high"
    assert pivots[1].kind == "low"
    assert pivots[2].kind == "high"


def test_small_noise_spike_does_not_register_a_pivot():
    up = np.linspace(100, 120, 40)
    # a 1-bar dip smaller than the 5% threshold
    noisy = up.copy()
    noisy[20] = noisy[19] * 0.98
    df = _bars(noisy)
    pivots = find_zigzag(df, pct_threshold=5.0)
    # still just the single open "high" pivot at the end of the up-move
    assert len(pivots) == 1
    assert pivots[0].kind == "high"
