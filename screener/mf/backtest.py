"""Point-in-time validation that the 3 MF ratings predict forward NAV return.

Full-parity method, reusing the equity backtest's statistical stack verbatim
(`screener/narrative/backtest.py`): per-rebalance-date rank IC of rating vs
forward return, aggregated Fama-MacBeth with a Newey-West t-stat (Fisher-z space
for correlations), a block-bootstrap CI, a purge-and-split holdout, and BH-FDR
across the three primaries. A leakage check (labels shifted one period) proves
the as-of discipline: every rating at date t is computed from NAV[:t] only.

Cadence is monthly, so a horizon of N months overlaps N rebalance periods ->
Newey-West lags = N (the machinery's autocorrelation defense).
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import pandas as pd

from ..narrative.backtest import (
    _spearman,
    bh_fdr,
    block_bootstrap_ci,
    fama_macbeth_ic,
    purge_and_split,
)
from . import rating as mfr

# rating name -> (forward horizon in months, panel column holding that label)
HORIZON_MONTHS = {"short": 3, "long": 12, "sector": 3}
LABEL_KEY = {"short": "fwd_3m", "long": "fwd_12m", "sector": "fwd_3m"}
EXIT_KEY = {"short": "exit_3m", "long": "exit_12m", "sector": "exit_3m"}
SCORE_KEY = {"short": "short_score", "long": "long_score", "sector": "sector_score"}


def _ret(nav: pd.Series, d0: pd.Timestamp, d1: pd.Timestamp) -> float | None:
    """Fractional return d0 -> d1, or None if either end falls outside the
    fund's actual history (no lookahead past the last bar, no phantom base
    before the first)."""
    if d0 < nav.index[0] or d1 > nav.index[-1]:
        return None
    b, f = nav.asof(d0), nav.asof(d1)
    if pd.isna(b) or pd.isna(f) or b <= 0:
        return None
    return float(f / b - 1)


def build_panel(
    nav_by_code: dict,
    sector_by_code: dict,
    *,
    cadence: str = "ME",
    min_obs: int = 260,
) -> list[dict]:
    """One row per (rebalance-date, fund): as-of rating scores + forward NAV
    returns. Ratings see only NAV up to the rebalance date."""
    if not nav_by_code:
        return []
    gmin = min(s.index[0] for s in nav_by_code.values())
    gmax = max(s.index[-1] for s in nav_by_code.values())
    reb_dates = pd.date_range(gmin, gmax, freq=cadence)

    rows: list[dict] = []
    off = pd.DateOffset(months=1)
    for d0 in reb_dates:
        # --- sector momentum panel, as of d0 (median 3m trailing per sector) ---
        sector_trailing: dict[str, list[float]] = defaultdict(list)
        asof_cache: dict = {}
        for code, nav in nav_by_code.items():
            asof = nav.loc[:d0]
            if len(asof) < min_obs:
                continue
            asof_cache[code] = asof
            r3 = _ret(nav, d0 - pd.DateOffset(months=3), d0)
            sec = sector_by_code.get(code)
            if sec and r3 is not None:
                sector_trailing[sec].append(r3)
        sector_momentum = {
            s: float(pd.Series(v).median()) for s, v in sector_trailing.items() if v
        }

        # --- per-fund rows ---
        for code, asof in asof_cache.items():
            nav = nav_by_code[code]
            sec = sector_by_code.get(code)
            sector_score = (
                mfr.sector_rotation_rating(sec, sector_momentum)["score"]
                if sec and sec in sector_momentum
                else None
            )
            rows.append(
                {
                    "date": str(d0.date()),
                    "scheme_code": code,
                    "sector": sec,
                    "short_score": mfr.short_term_rating(asof)["score"],
                    "long_score": mfr.long_term_rating(asof)["score"],
                    "sector_score": sector_score,
                    "fwd_3m": _ret(nav, d0, d0 + pd.DateOffset(months=3)),
                    "fwd_12m": _ret(nav, d0, d0 + pd.DateOffset(months=12)),
                    "exit_3m": str((d0 + pd.DateOffset(months=3)).date()),
                    "exit_12m": str((d0 + pd.DateOffset(months=12)).date()),
                }
            )
    return rows


def ic_series(
    rows: list[dict], score_key: str, label_key: str
) -> list[tuple[str, float]]:
    """Per-date cross-sectional rank IC of score vs forward return. A date
    contributes only with >=3 funds having both values (spearman needs it)."""
    by_date: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for r in rows:
        s, y = r.get(score_key), r.get(label_key)
        if s is not None and y is not None:
            by_date[r["date"]].append((s, y))
    out = []
    for d in sorted(by_date):
        pairs = by_date[d]
        if len(pairs) >= 3:
            ic = _spearman([p[0] for p in pairs], [p[1] for p in pairs])
            if ic is not None:
                out.append((d, ic))
    return out


def shift_labels(rows: list[dict], label_key: str) -> list[dict]:
    """Give each row the NEXT rebalance's label for the same fund (misaligned
    by one period). If ratings carried no lookahead, IC on these collapses."""
    by_fund: dict = defaultdict(list)
    for r in rows:
        by_fund[r["scheme_code"]].append(r)
    out = []
    for rs in by_fund.values():
        rs = sorted(rs, key=lambda r: r["date"])
        for i in range(len(rs) - 1):
            nr = dict(rs[i])
            nr[label_key] = rs[i + 1][label_key]
            out.append(nr)
    return out


def _validate_one(rows: list[dict], name: str, *, n_boot: int, seed: int) -> dict:
    lags = HORIZON_MONTHS[name]
    score_key, label_key = SCORE_KEY[name], LABEL_KEY[name]

    ic = [v for _d, v in ic_series(rows, score_key, label_key)]
    fm = fama_macbeth_ic(ic, lags)
    lo, hi = block_bootstrap_ci(ic, block_len=lags + 1, n_boot=n_boot, seed=seed)

    leak_ic = [
        v for _d, v in ic_series(shift_labels(rows, label_key), score_key, label_key)
    ]
    leakage = fama_macbeth_ic(leak_ic, lags)["mean"]

    # out-of-sample: split by date with an embargo one horizon wide
    train, holdout, split_meta = purge_and_split(
        rows,
        resolved_date_of=lambda r: r.get(EXIT_KEY[name]),
        embargo_days=lags * 31,
        holdout_frac=0.3,
    )
    holdout_ic = [v for _d, v in ic_series(holdout, score_key, label_key)]
    holdout_mean = fama_macbeth_ic(holdout_ic, lags)["mean"]

    return {
        "horizon_months": lags,
        "mean_ic": fm["mean"],
        "t_stat": fm["t_stat"],
        "p_value": fm["p_value"],
        "n_dates": fm["n_dates"],
        "block_bootstrap_ci": {"low": lo, "high": hi},
        "leakage_ic": leakage,
        "holdout_mean_ic": holdout_mean,
        "split": split_meta,
    }


def run_backtest(
    nav_by_code: dict,
    sector_by_code: dict,
    *,
    cadence: str = "ME",
    n_boot: int = 500,
    seed: int = 0,
    fdr_alpha: float = 0.1,
) -> dict:
    """Validate all three ratings and FDR-control the three p-values."""
    rows = build_panel(nav_by_code, sector_by_code, cadence=cadence)
    names = ["short", "long", "sector"]
    ratings = {
        name: _validate_one(rows, name, n_boot=n_boot, seed=seed) for name in names
    }
    _adj, rejected = bh_fdr([ratings[n]["p_value"] for n in names], fdr_alpha)
    for n, adj, rej in zip(names, _adj, rejected):
        ratings[n]["fdr_p_value"] = adj
        ratings[n]["fdr_significant"] = bool(rej)
    return {
        "method": "per-date rank IC vs forward NAV return; Fama-MacBeth + Newey-West; "
        "block-bootstrap CI; purge-and-split holdout; BH-FDR across 3 primaries",
        "cadence": cadence,
        "n_funds": len(nav_by_code),
        "n_rows": len(rows),
        "fdr_alpha": fdr_alpha,
        "ratings": ratings,
    }


def mf_backtest_path(cfg=None) -> Path:
    return Path("mf_backtest.json")


def save_backtest(artifact: dict, path: str | Path = "mf_backtest.json") -> Path:
    p = Path(path)
    p.write_text(json.dumps(artifact, indent=2, default=str))
    return p


def load_backtest(path: str | Path = "mf_backtest.json") -> dict | None:
    p = Path(path)
    return json.loads(p.read_text()) if p.exists() else None
