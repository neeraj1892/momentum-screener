"""Phase 4 tests for `screener.mf.backtest`.

The IC/leakage machinery is exercised on synthetic rows (deterministic), and
`run_backtest` end-to-end on synthetic monotone funds with a JSON round-trip.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from screener.mf import backtest as bt
from screener.narrative.backtest import fama_macbeth_ic


def test_ic_one_when_score_equals_label_and_leakage_collapses():
    # Each date gets an INDEPENDENT cross-sectional ordering; score == label
    # -> per-date IC = 1 every date. Shifting labels to the next date's
    # (independent) ordering must decorrelate -> IC ~ 0. This is the anti-
    # lookahead guarantee the real backtest relies on.
    rng = np.random.default_rng(0)
    n_funds = 8
    dates = [f"2020-{m:02d}-01" for m in range(1, 13)] + [
        f"2021-{m:02d}-01" for m in range(1, 13)
    ]
    rows = []
    for d in dates:
        perm = rng.permutation(n_funds).astype(float)
        for f in range(n_funds):
            rows.append(
                {"date": d, "scheme_code": f, "short_score": perm[f], "fwd_3m": perm[f]}
            )

    real = fama_macbeth_ic(
        [v for _d, v in bt.ic_series(rows, "short_score", "fwd_3m")], 3
    )["mean"]
    leak = fama_macbeth_ic(
        [
            v
            for _d, v in bt.ic_series(
                bt.shift_labels(rows, "fwd_3m"), "short_score", "fwd_3m"
            )
        ],
        3,
    )["mean"]

    assert real > 0.95  # IC ~ 1 when rating == forward return
    assert abs(leak) < 0.5 and abs(leak) < real  # shifting destroys it


def _fund(rate: float, years: int = 6) -> pd.Series:
    idx = pd.date_range("2015-01-01", periods=365 * years, freq="D")
    return pd.Series(
        100 * (1 + rate) ** (np.arange(len(idx)) / 365), index=idx, name="nav"
    )


def test_run_backtest_end_to_end_and_roundtrip(tmp_path):
    rates = [0.02, 0.06, 0.10, 0.14, 0.18, 0.22]
    nav_by_code = {i: _fund(g) for i, g in enumerate(rates)}
    # alternate two sectors so the sector panel has >1 group
    sector_by_code = {
        i: ("Technology" if i % 2 else "Pharma & Healthcare") for i in range(len(rates))
    }

    art = bt.run_backtest(nav_by_code, sector_by_code, n_boot=100, seed=0)

    assert set(art["ratings"]) == {"short", "long", "sector"}
    assert art["n_funds"] == 6 and art["n_rows"] > 0
    for name in ("short", "long"):
        r = art["ratings"][name]
        assert r["mean_ic"] is not None
        assert "p_value" in r and "block_bootstrap_ci" in r
        assert "fdr_significant" in r
    # monotone funds: higher momentum -> higher forward return -> positive IC
    assert art["ratings"]["short"]["mean_ic"] > 0

    p = bt.save_backtest(art, tmp_path / "mf_backtest.json")
    reloaded = bt.load_backtest(p)
    assert reloaded["n_funds"] == 6
