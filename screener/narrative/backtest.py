"""Point-in-time replay backtest for the Stage + Wave narrative engine —
plan 10. Answers one question: does the heuristic beat a naive baseline?
Reuses `analyze_narrative()` for every feature (Phase 3's no-drift
guarantee); nothing here recomputes a metric the live engine already
produces. Validation only (Phases 3-6) until Phase 7's holdout gate; only a
holdout-confirmed component may flip its `calibrated` flag (Phase 8).

Every survivorship-related claim in this module (`survivorship_sensitivity`,
the header's `survivorship_caveat`) is a BOUND, not a measurement, unless
`data/universe_history/` has been populated with dated NSE constituent-list
snapshots (see `screener.data.universe.load_constituents_asof`) — without
those, the universe is today's survivors for the entire backdated window,
by construction survivorship-biased (plan 11 Phase 5 step 38d).
"""

from __future__ import annotations

import json
import logging
import math
import re
import weakref

import numpy as np
import pandas as pd

from ..core.regime_engine import MarketRegimeEngine
from ..indicators.engine import compute_snapshot
from ..paths import atomic_write_json, resolve
from . import analyze_narrative
from .evidence import BEARISH_CHECKS, BULLISH_CHECKS, _CHECK_LABELS

log = logging.getLogger(__name__)

_WAVE_RE = re.compile(r"Likely (impulse|corrective) leg, (up|down)")

# Direction each evidence check is LABELED as (evidence.py) — used to require
# sign-consistent IC before a check earns any fitted weight (Phase 5 step 35):
# a "bullish" check that fires and then the IC panel shows a NEGATIVE mean IC
# is negatively predictive despite its label, and must not be upweighted just
# because abs(ic) is large.
_BULLISH_NAMES = {name for name, _fn in BULLISH_CHECKS}
_BEARISH_NAMES = {name for name, _fn in BEARISH_CHECKS}

# Pre-registered before any measurement run (plan 10 Phase 5). Everything
# else this module reports is EXPLORATORY and gates no decision; promoting
# an exploratory finding requires a new pre-registered run.
PRIMARY_HYPOTHESES = (
    "stage_separation",          # do stage buckets separate forward return?
    "action_within_stage2",      # B2 — the viability bar
    "risk_vs_drawdown",          # does the risk score rank realized drawdown?
)

# Literature-prior NIFTY-500 annual constituent churn — no point-in-time
# constituent history exists to measure this directly (plan 10 Out of
# Scope). A bounding assumption for the survivorship sensitivity, not a
# measurement.
_SURVIVORSHIP_EXIT_RATE_PER_YEAR = 0.03

_LABEL_TO_NAME = {label: name for name, label in _CHECK_LABELS.items()}


# ---------------------------------------------------------------------------
# Phase 3 — point-in-time replay harness
# ---------------------------------------------------------------------------

def _evidence_factors(narrative) -> dict[str, bool]:
    fired = set(narrative.bullish_evidence) | set(narrative.bearish_evidence)
    return {name: (label in fired) for label, name in _LABEL_TO_NAME.items()}


def _wave_kind_direction(narrative) -> tuple[str | None, str | None]:
    m = _WAVE_RE.search(narrative.primary_wave or "")
    return (m.group(1), m.group(2)) if m else (None, None)


def _extension_pct(snapshot: dict) -> float | None:
    """Same formula already duplicated in rating.py/opportunity.py/
    stage_health.py — not a new indicator, just re-derived here since
    NarrativeResult doesn't expose it on the result object."""
    close = snapshot.get("close")
    sma150 = snapshot.get("sma150")
    if close is None or sma150 is None or sma150 != sma150 or not sma150:
        return None
    return (close - sma150) / sma150 * 100.0


def _max_drawdown_pct(entry: float, closes: pd.Series) -> float:
    prices = pd.concat([pd.Series([entry]), closes.reset_index(drop=True)])
    running_max = prices.cummax()
    dd = (prices - running_max) / running_max * 100.0
    return float(dd.min())


def _h(name: str, horizon: int) -> str:
    return f"{name}_h{horizon}"


def _mean(vals) -> float | None:
    vals = [v for v in vals if v is not None]
    return (sum(vals) / len(vals)) if vals else None


def build_dataset(
    histories: dict[str, pd.DataFrame], benchmark: pd.DataFrame, cfg,
    cadence_days: int | None = None,
) -> list[dict]:
    """One record per (symbol, sampled session), point-in-time only.

    `cadence_days` defaults to `exploratory_every_days` (the dense,
    overlapping-window dataset used for exploratory reporting). Callers that
    need the non-overlapping gating dataset must pass
    `cadence_days=int(cfg.narrative_backtest.sample_every_days)` explicitly —
    the two datasets are never the same one reused for both purposes.

    {symbol, date, regime, stage, action, rating, correction_class, wave_kind,
     wave_direction, evidence_factors: {name: bool}, health: {metric: float},
     risk_score, risk_category, opportunity_score, scenario_probs: {name: pct},
     trend_short, extension_pct, extended, breakout_signal,
     fwd_return_pct_hN, bench_return_pct_hN, rel_return_pct_hN, outperformed_hN,
     max_drawdown_pct_hN, cost_adj_rel_return_pct_hN, exit_date_hN,
     nsei_fwd_return_pct_hN, nsei_rel_return_pct_hN}  (N in cfg horizons)

    Sampled off the benchmark's shared calendar (not each symbol's own),
    so every row on a given date is directly comparable cross-sectionally —
    the property Phase 6's Fama-MacBeth inference depends on.
    """
    nb = cfg.narrative_backtest
    horizons = sorted(int(x) for x in nb.horizons)
    primary_h = int(nb.primary_horizon)
    max_h = horizons[-1]
    warmup = int(nb.warmup_bars)
    cadence = int(cadence_days) if cadence_days is not None else int(nb.exploratory_every_days)
    cost_bps = float(nb.cost_bps)
    vol_mult = (
        float(cfg.narrative.health.vol_expansion)
        if cfg.get("narrative") and cfg.narrative.get("health")
        else 1.2
    )

    bench_dates = benchmark.index
    n_bench = len(bench_dates)
    sample_positions = range(warmup, n_bench - max_h - 1, cadence)
    regime_engine = MarketRegimeEngine(cfg)

    raw_rows: list[dict] = []
    for bi in sample_positions:
        date = bench_dates[bi]
        bench_window = benchmark.iloc[: bi + 1]
        bench_entry = float(benchmark.iloc[bi + 1]["open"])
        nsei_fwd = {
            h: float(benchmark.iloc[bi + 1 + h]["close"]) / bench_entry - 1
            for h in horizons
        }
        # Point-in-time: classified off the benchmark window ending AT this
        # sampled date only (no lookahead), same window analyze_narrative
        # sees below — one classification per date, not per symbol, since
        # it depends only on the shared benchmark calendar (step 37).
        try:
            regime_at_date = regime_engine.classify(bench_window).get("trend_regime")
        except Exception:
            regime_at_date = None

        for sym in sorted(histories):
            df = histories[sym]
            pos = df.index.searchsorted(date, side="right") - 1
            if pos < warmup - 1 or pos + 1 >= len(df):
                continue
            if df.index[pos] != date:
                continue  # symbol didn't trade this exact session; skip rather than mismatch dates
            if pos + 1 + max_h >= len(df):
                continue

            window = df.iloc[: pos + 1]
            try:
                snap = compute_snapshot(window, bench_window, cfg)
                narrative = analyze_narrative(sym, window, bench_window, snap, cfg)
            except Exception:
                continue
            if narrative is None:
                continue

            entry = float(df.iloc[pos + 1]["open"])
            wave_kind, wave_direction = _wave_kind_direction(narrative)
            ext_pct = _extension_pct(snap)
            extended_thresh = (
                float(cfg.narrative.health.extended_ext_pct)
                if cfg.get("narrative") and cfg.narrative.get("health")
                else 20.0
            )
            close_ = snap.get("close")
            high_52w = snap.get("high_52w")
            rel_vol = snap.get("rel_volume")

            row = {
                "symbol": sym,
                "date": str(date.date()),
                "regime": regime_at_date,
                "stage": narrative.stage,
                "action": narrative.action,
                "rating": narrative.rating,
                "correction_class": (
                    narrative.correction.get("classification")
                    if narrative.correction
                    else None
                ),
                "wave_kind": wave_kind,
                "wave_direction": wave_direction,
                "evidence_factors": _evidence_factors(narrative),
                "health": dict(narrative.stage_health),
                "risk_score": narrative.risk_score,
                "risk_category": narrative.risk_category,
                "opportunity_score": narrative.opportunity.get("opportunity_score"),
                "scenario_probs": {s["name"]: s["probability"] for s in narrative.scenarios},
                "primary_scenario_prob": (
                    narrative.scenarios[0]["probability"] if narrative.scenarios else None
                ),
                "trend_short": narrative.trend_short,
                "extension_pct": ext_pct,
                "extended": ext_pct is not None and ext_pct > extended_thresh,
                "breakout_signal": bool(
                    close_ is not None
                    and high_52w is not None
                    and close_ > high_52w
                    and (rel_vol or 0) > vol_mult
                ),
            }

            for h in horizons:
                exit_idx = pos + 1 + h
                exit_date = df.index[exit_idx]
                fwd_ret = (float(df.iloc[exit_idx]["close"]) / entry - 1) * 100.0
                closes = df["close"].iloc[pos + 1 : exit_idx + 1]
                row[_h("fwd_return_pct", h)] = round(fwd_ret, 4)
                row[_h("exit_date", h)] = str(exit_date.date())
                row[_h("max_drawdown_pct", h)] = round(_max_drawdown_pct(entry, closes), 4)
                row[_h("nsei_fwd_return_pct", h)] = round(nsei_fwd[h] * 100.0, 4)

            raw_rows.append(row)

    # Second pass: equal-weight universe benchmark return per (date, horizon)
    # — a survivorship fix (both sides of the relative label inherit the same
    # biased pool), not a preference; see plan 10 Phase 3.
    by_date: dict[str, list[dict]] = {}
    for r in raw_rows:
        by_date.setdefault(r["date"], []).append(r)

    for rows_on_date in by_date.values():
        for h in horizons:
            fwd_key = _h("fwd_return_pct", h)
            vals = [r[fwd_key] for r in rows_on_date if r.get(fwd_key) is not None]
            bench_mean = sum(vals) / len(vals) if vals else None
            for r in rows_on_date:
                fwd = r.get(fwd_key)
                r[_h("bench_return_pct", h)] = round(bench_mean, 4) if bench_mean is not None else None
                if fwd is not None and bench_mean is not None:
                    rel = fwd - bench_mean
                    r[_h("rel_return_pct", h)] = round(rel, 4)
                    r[_h("outperformed", h)] = rel > 0
                    r[_h("cost_adj_rel_return_pct", h)] = round(rel - cost_bps / 100.0, 4)
                else:
                    r[_h("rel_return_pct", h)] = None
                    r[_h("outperformed", h)] = None
                    r[_h("cost_adj_rel_return_pct", h)] = None
                nsei_fwd_h = r.get(_h("nsei_fwd_return_pct", h))
                r[_h("nsei_rel_return_pct", h)] = (
                    round(fwd - nsei_fwd_h, 4) if (fwd is not None and nsei_fwd_h is not None) else None
                )
                if h == primary_h:
                    outp = r.get(_h("outperformed", h))
                    r["primary_scenario_outcome"] = None if outp is None else (1 if outp else 0)

    return raw_rows


# ---------------------------------------------------------------------------
# Statistical honesty layer (Phase 6) — used by baselines/edge_report/gate
# ---------------------------------------------------------------------------

def _rows_by_date(rows: list[dict]) -> dict[str, list[dict]]:
    by_date: dict[str, list[dict]] = {}
    for r in rows:
        by_date.setdefault(r["date"], []).append(r)
    return by_date


def _spearman(xs, ys) -> float | None:
    if len(xs) < 3 or len(set(xs)) < 2:
        return None
    from scipy.stats import spearmanr

    corr, _ = spearmanr(xs, ys)
    return float(corr) if corr == corr else None  # NaN check


def newey_west_se(values, lags: int) -> float | None:
    """Newey-West standard error of the mean of a time series — absorbs
    autocorrelation across dates. The primary defense against overlap;
    cross-sectional correlation is absorbed separately by computing
    `values` as one statistic PER DATE before this ever runs (Fama-MacBeth)."""
    x = np.asarray([v for v in values if v is not None], dtype=float)
    t = len(x)
    if t < 2:
        return None
    u = x - x.mean()
    s = float(np.sum(u**2))
    for lag in range(1, lags + 1):
        if lag >= t:
            break
        cov = float(np.sum(u[lag:] * u[:-lag]))
        weight = 1 - lag / (lags + 1)
        s += 2 * weight * cov
    var_mean = max(s, 0.0) / (t**2)
    return math.sqrt(var_mean)


def fama_macbeth(per_date_values, lags: int) -> dict:
    """Mean of a per-date statistic time series, tested with a
    Newey-West-adjusted t-stat. `n_dates` — not the row count — is the
    honest sample size reported alongside every t-stat (plan 10 Phase 6)."""
    vals = [v for v in per_date_values if v is not None and not (isinstance(v, float) and math.isnan(v))]
    n = len(vals)
    if n == 0:
        return {"mean": None, "se": None, "t_stat": None, "p_value": None, "n_dates": 0}
    arr = np.array(vals, dtype=float)
    mean = float(arr.mean())
    se = newey_west_se(arr, lags)
    if se and se > 0:
        from scipy.stats import t as t_dist

        t_stat = mean / se
        p_value = float(2 * (1 - t_dist.cdf(abs(t_stat), df=max(n - 1, 1))))
    else:
        t_stat, p_value = None, None
    return {"mean": mean, "se": se, "t_stat": t_stat, "p_value": p_value, "n_dates": n}


def _fisher_z(rhos) -> list[float]:
    out = []
    for r in rhos:
        if r is None or (isinstance(r, float) and math.isnan(r)):
            continue
        out.append(math.atanh(max(-0.999999, min(0.999999, float(r)))))
    return out


def fisher_z_mean(rhos) -> float | None:
    """Average a list of per-date correlations honestly: correlations are
    not on a linear scale, so a plain mean is biased (more so the further
    from 0). Fisher-z transform each value, average in z-space, transform
    the average back — the standard fix (plan 11 Phase 5 step 36b)."""
    zs = _fisher_z(rhos)
    if not zs:
        return None
    return math.tanh(sum(zs) / len(zs))


def fama_macbeth_ic(per_date_ic, lags: int) -> dict:
    """`fama_macbeth` for a per-date CORRELATION series (an IC or a risk-vs-
    drawdown rank correlation): the Newey-West t-test runs in Fisher-z space
    (correlations aren't linear, so a raw mean/SE there is wrong), and the
    reported `mean` is transformed back to correlation units for
    interpretability. `se`/`t_stat`/`p_value` stay in z-space — the space in
    which the test is actually valid."""
    zs = _fisher_z(per_date_ic)
    result = fama_macbeth(zs, lags)
    if result["mean"] is not None:
        result["mean"] = math.tanh(result["mean"])
    return result


def pooled_t_test(values) -> dict:
    """Naive pooled t-stat over raw rows — deliberately NOT the primary
    method. Kept only so test_backtest_stats.py can show it gets inflated
    by cross-sectional correlation while `fama_macbeth` does not."""
    arr = np.array([v for v in values if v is not None], dtype=float)
    n = len(arr)
    if n < 2:
        return {"t_stat": None, "n": n, "mean": None}
    mean = float(arr.mean())
    sd = float(arr.std(ddof=1))
    se = sd / math.sqrt(n) if sd > 0 else 0.0
    t_stat = mean / se if se > 0 else None
    return {"t_stat": t_stat, "n": n, "mean": mean}


def bh_fdr(pvalues, alpha: float) -> tuple[list[float | None], list[bool]]:
    """Benjamini-Hochberg FDR. `None`/NaN entries pass through unrejected."""
    idx_valid = [i for i, p in enumerate(pvalues) if p is not None and not math.isnan(p)]
    adjusted: list[float | None] = [None] * len(pvalues)
    rejected = [False] * len(pvalues)
    m = len(idx_valid)
    if m == 0:
        return adjusted, rejected
    valid_p = [pvalues[i] for i in idx_valid]
    order = sorted(range(m), key=lambda k: valid_p[k])
    ranked = [valid_p[order[k]] for k in range(m)]
    adj_ranked = [0.0] * m
    prev = 1.0
    for k in range(m - 1, -1, -1):
        rank = k + 1
        val = ranked[k] * m / rank
        prev = min(prev, val)
        adj_ranked[k] = prev
    adj_by_local = [0.0] * m
    for k in range(m):
        adj_by_local[order[k]] = min(adj_ranked[k], 1.0)
    for local_i, global_i in enumerate(idx_valid):
        adjusted[global_i] = adj_by_local[local_i]
        rejected[global_i] = adjusted[global_i] <= alpha
    return adjusted, rejected


def block_bootstrap_ci(series, block_len: int, n_boot: int, seed: int, alpha: float = 0.05):
    """Block-bootstrap CI on the mean of a (per-date) series — block length
    must exceed the horizon so autocorrelation survives resampling."""
    arr = np.array([v for v in series if v is not None], dtype=float)
    n = len(arr)
    if n == 0:
        return (None, None)
    block_len = max(1, min(block_len, n))
    rng = np.random.default_rng(seed)
    n_blocks = int(math.ceil(n / block_len))
    boot_means = []
    for _ in range(n_boot):
        idx = []
        for _b in range(n_blocks):
            start = int(rng.integers(0, max(1, n - block_len + 1)))
            idx.extend(range(start, min(start + block_len, n)))
        sample = arr[idx[:n]]
        boot_means.append(float(sample.mean()))
    lo, hi = np.percentile(boot_means, [100 * alpha / 2, 100 * (1 - alpha / 2)])
    return (float(lo), float(hi))


def survivorship_sensitivity(point_estimate_pct: float | None, years: float) -> dict:
    """Bounding interval, NOT a measurement — plan 10 Out of Scope rules out
    point-in-time universe reconstruction. Assigns the estimated exit-rate
    share of names -50%/-100% instead of their actual return."""
    exit_rate = min(0.5, _SURVIVORSHIP_EXIT_RATE_PER_YEAR * years)
    if point_estimate_pct is None:
        return {"exit_rate_estimate": exit_rate, "low_pct": None, "high_pct": None}
    low = point_estimate_pct * (1 - exit_rate) + exit_rate * -100.0
    high = point_estimate_pct * (1 - exit_rate) + exit_rate * -50.0
    return {
        "exit_rate_estimate": exit_rate,
        "low_pct": round(min(low, high), 4),
        "high_pct": round(max(low, high), 4),
        "note": "bounding sensitivity, not a point-in-time measurement",
    }


def purge_and_split(
    rows: list[dict], cfg=None, *,
    resolved_date_of=None, embargo_days: int | None = None,
    holdout_frac: float | None = None,
) -> tuple[list[dict], list[dict], dict]:
    """Split by DATE (not row): train = earliest `1 - holdout_frac`, holdout
    = trailing `holdout_frac`. Drops every train row whose forward window
    reaches into the embargo — without this the last `primary_horizon` days
    of train share outcome bars with holdout.

    Generalized (plan 11 Phase 0 step 11) so callers outside the
    narrative_backtest cfg namespace (e.g. TQS's walk-forward gate) can
    reuse the same purge algorithm: pass `resolved_date_of` (a
    row -> date-string callable), `embargo_days`, and `holdout_frac`
    explicitly instead of `cfg`. The original `purge_and_split(rows, cfg)`
    call shape is unchanged when those are omitted."""
    if cfg is not None:
        nb = cfg.narrative_backtest
        if resolved_date_of is None:
            primary_h = int(nb.primary_horizon)
            resolved_date_of = lambda r: r.get(_h("exit_date", primary_h))
        if embargo_days is None:
            embargo_days = int(nb.embargo_days)
        if holdout_frac is None:
            holdout_frac = float(nb.holdout_frac)
    assert resolved_date_of is not None and embargo_days is not None \
        and holdout_frac is not None, \
        "purge_and_split needs either cfg or resolved_date_of/embargo_days/holdout_frac"

    dates = sorted({r["date"] for r in rows})
    n_dates = len(dates)
    if n_dates < 2:
        return list(rows), [], {"n_dates": n_dates, "n_train_dates": n_dates, "n_holdout_dates": 0}

    split_idx = max(1, min(n_dates - 1, int(round(n_dates * (1 - holdout_frac)))))
    train_dates = set(dates[:split_idx])
    holdout_dates = set(dates[split_idx:])

    holdout_start = pd.Timestamp(min(holdout_dates))
    embargo_cutoff = holdout_start - pd.Timedelta(days=embargo_days)

    train_rows, holdout_rows = [], []
    n_purged = 0
    for r in rows:
        d = r["date"]
        if d in holdout_dates:
            holdout_rows.append(r)
        elif d in train_dates:
            exit_date_str = resolved_date_of(r)
            exit_date = pd.Timestamp(exit_date_str) if exit_date_str else None
            if exit_date is not None and exit_date > embargo_cutoff:
                n_purged += 1
                continue
            train_rows.append(r)
    return train_rows, holdout_rows, {
        "n_dates": n_dates,
        "n_train_dates": len(train_dates),
        "n_holdout_dates": len(holdout_dates),
        "n_purged": n_purged,
        "holdout_start": str(holdout_start.date()),
        "embargo_cutoff": str(embargo_cutoff.date()),
    }


# ---------------------------------------------------------------------------
# The 3 pre-registered primary hypotheses, as Fama-MacBeth time series
# ---------------------------------------------------------------------------

def _stage_spread_series(rows: list[dict], h: int) -> list[float]:
    series = []
    for _date, rs in sorted(_rows_by_date(rows).items()):
        s2 = _mean(r.get(_h("rel_return_pct", h)) for r in rs if r.get("stage") == 2)
        s4 = _mean(r.get(_h("rel_return_pct", h)) for r in rs if r.get("stage") == 4)
        if s2 is not None and s4 is not None:
            series.append(s2 - s4)
    return series


def _nw_lags_for_cadence(primary_horizon: int, cadence_days: int) -> int:
    """Newey-West lag count derived from the sampling cadence actually used
    to build the rows, not a configured constant: how many cadence-spaced
    samples fit inside one forward-looking primary-horizon window. A
    non-overlapping cadence (cadence >= primary_horizon, e.g. the gating
    dataset) needs no autocorrelation correction (lags=1); a denser
    exploratory cadence needs more."""
    return max(1, math.ceil(primary_horizon / max(int(cadence_days), 1)))


def fm_stage_separation(rows: list[dict], cfg, cadence_days: int | None = None) -> dict:
    nb = cfg.narrative_backtest
    h = int(nb.primary_horizon)
    cadence = int(cadence_days) if cadence_days is not None else int(nb.exploratory_every_days)
    lags = _nw_lags_for_cadence(h, cadence)
    result = fama_macbeth(_stage_spread_series(rows, h), lags)
    result["hypothesis"] = "stage_separation"
    return result


def _action_spread_series(rows: list[dict], h: int) -> list[float]:
    series = []
    for _date, rs in sorted(_rows_by_date(rows).items()):
        stage2 = [r for r in rs if r.get("stage") == 2]
        buy = _mean(r.get(_h("cost_adj_rel_return_pct", h)) for r in stage2 if r.get("action") == "Buy")
        hold = _mean(r.get(_h("cost_adj_rel_return_pct", h)) for r in stage2 if r.get("action") == "Hold")
        if buy is not None and hold is not None:
            series.append(buy - hold)
    return series


def fm_action_within_stage2(rows: list[dict], cfg, cadence_days: int | None = None) -> dict:
    nb = cfg.narrative_backtest
    h = int(nb.primary_horizon)
    cadence = int(cadence_days) if cadence_days is not None else int(nb.exploratory_every_days)
    lags = _nw_lags_for_cadence(h, cadence)
    result = fama_macbeth(_action_spread_series(rows, h), lags)
    result["hypothesis"] = "action_within_stage2"
    return result


def _risk_drawdown_corr_series(rows: list[dict], h: int) -> list[float]:
    series = []
    for _date, rs in sorted(_rows_by_date(rows).items()):
        pairs = [
            (r.get("risk_score"), r.get(_h("max_drawdown_pct", h)))
            for r in rs
            if r.get("risk_score") is not None and r.get(_h("max_drawdown_pct", h)) is not None
        ]
        if len(pairs) >= 5:
            corr = _spearman([p[0] for p in pairs], [p[1] for p in pairs])
            if corr is not None:
                series.append(corr)
    return series


def fm_risk_vs_drawdown(rows: list[dict], cfg, cadence_days: int | None = None) -> dict:
    nb = cfg.narrative_backtest
    h = int(nb.primary_horizon)
    cadence = int(cadence_days) if cadence_days is not None else int(nb.exploratory_every_days)
    lags = _nw_lags_for_cadence(h, cadence)
    # A per-date series of Spearman rhos — combined with Fisher-z, not a
    # plain mean (plan 11 Phase 5 step 36b).
    result = fama_macbeth_ic(_risk_drawdown_corr_series(rows, h), lags)
    result["hypothesis"] = "risk_vs_drawdown"
    return result


# ---------------------------------------------------------------------------
# Phase 4 — baselines and the incremental viability test
# ---------------------------------------------------------------------------

def _pooled_permutation_test_stage2(stage2_rows: list[dict], cost_key: str, cfg) -> dict:
    """DELIBERATELY the old, anti-conservative method: pools every stage-2
    row across all dates into one bag, shuffles `action` freely, and tests
    a 3-way max-min spread over every action verb — not the pre-registered
    Buy-vs-Hold hypothesis. Kept ONLY as `_permutation_test_stage2`'s foil
    (same role `pooled_t_test` plays for `fama_macbeth`): pooling breaks
    apart whatever common per-date shock the rows share, so on data with
    real cross-sectional correlation this over-rejects relative to the
    within-date scheme (plan 11 Phase 5 step 36a)."""
    nb = cfg.narrative_backtest
    runs = int(nb.permutation_runs)
    seed = int(nb.permutation_seed)
    paired = [
        (r.get("action"), r.get(cost_key))
        for r in stage2_rows
        if r.get("action") is not None and r.get(cost_key) is not None
    ]
    if len(paired) < 2:
        return {"observed_spread": None, "p_value": None, "n": len(paired), "seed": seed, "runs": runs}

    def _spread(pairs) -> float:
        groups: dict[str, list[float]] = {}
        for a, v in pairs:
            groups.setdefault(a, []).append(v)
        means = [sum(vs) / len(vs) for vs in groups.values() if vs]
        return (max(means) - min(means)) if len(means) >= 2 else 0.0

    observed = _spread(paired)
    rng = np.random.default_rng(seed)
    acts = [a for a, _ in paired]
    vals = [v for _, v in paired]
    count_ge = sum(
        1 for _ in range(runs) if _spread(list(zip(rng.permutation(acts), vals))) >= observed
    )
    return {
        "observed_spread": round(observed, 4),
        "p_value": round(count_ge / runs, 4),
        "n": len(paired),
        "seed": seed,
        "runs": runs,
    }


def _permutation_test_stage2(stage2_rows: list[dict], cost_key: str, cfg) -> dict:
    """The pre-registered test (plan 11 Phase 5 step 36a): permutes action
    labels WITHIN each date, among that date's own Buy/Hold stage-2 rows
    only — preserving whatever the date's rows share in common (a broad
    market shock, sector rotation, the day's benchmark move) instead of
    breaking it apart the way a pooled shuffle does — and tests the actual
    registered Buy-vs-Hold spread, not a 3-way max-min over every verb.
    The test statistic is the across-dates average of each date's own
    (mean Buy − mean Hold); a date with only one action present, or fewer
    than 2 Buy/Hold rows, contributes nothing (there is nothing to permute
    within it)."""
    nb = cfg.narrative_backtest
    runs = int(nb.permutation_runs)
    seed = int(nb.permutation_seed)

    date_groups: list[list[tuple[str, float]]] = []
    for _date, rs in sorted(_rows_by_date(stage2_rows).items()):
        pairs = [
            (r.get("action"), r.get(cost_key))
            for r in rs
            if r.get("action") in ("Buy", "Hold") and r.get(cost_key) is not None
        ]
        if len(pairs) < 2 or len({a for a, _ in pairs}) < 2:
            continue
        date_groups.append(pairs)

    n_total = sum(len(g) for g in date_groups)
    if not date_groups:
        return {
            "observed_spread": None, "p_value": None,
            "n": n_total, "n_dates": 0, "seed": seed, "runs": runs,
        }

    def _date_spread(pairs) -> float | None:
        buy = [v for a, v in pairs if a == "Buy"]
        hold = [v for a, v in pairs if a == "Hold"]
        if not buy or not hold:
            return None
        return sum(buy) / len(buy) - sum(hold) / len(hold)

    def _stat(groups) -> float | None:
        spreads = [s for s in (_date_spread(g) for g in groups) if s is not None]
        return sum(spreads) / len(spreads) if spreads else None

    observed = _stat(date_groups)
    if observed is None:
        return {
            "observed_spread": None, "p_value": None,
            "n": n_total, "n_dates": len(date_groups), "seed": seed, "runs": runs,
        }

    rng = np.random.default_rng(seed)
    count_ge = 0
    for _ in range(runs):
        permuted = []
        for pairs in date_groups:
            acts = [a for a, _ in pairs]
            vals = [v for _, v in pairs]
            permuted.append(list(zip(rng.permutation(acts), vals)))
        stat = _stat(permuted)
        if stat is not None and stat >= observed:
            count_ge += 1

    return {
        "observed_spread": round(observed, 4),
        "p_value": round(count_ge / runs, 4),
        "n": n_total,
        "n_dates": len(date_groups),
        "seed": seed,
        "runs": runs,
    }


def baselines(rows: list[dict], cfg) -> dict:
    """B0-B3: the incremental, stratified viability test (plan 10 Phase 4).
    `action` is a pure function of `stage` outside Stage 2
    (`rating.py:119-170`), so B2/B2b — restricted to Stage 2 — are the only
    valid version of "does the verb beat the label"."""
    nb = cfg.narrative_backtest
    h = int(nb.primary_horizon)
    rel_key = _h("rel_return_pct", h)
    cost_key = _h("cost_adj_rel_return_pct", h)

    b0 = {"mean_rel_return_pct": _mean(r.get(rel_key) for r in rows), "n": len(rows)}

    b1 = {"by_stage": {}}
    for stage in (1, 2, 3, 4):
        vals = [r.get(rel_key) for r in rows if r.get("stage") == stage and r.get(rel_key) is not None]
        b1["by_stage"][stage] = {"mean_rel_return_pct": _mean(vals), "n": len(vals)}

    stage2_rows = [r for r in rows if r.get("stage") == 2]
    b2 = {"within_stage2_by_action": {}, "n_stage2": len(stage2_rows)}
    for action in ("Buy", "Hold", "Reduce"):
        vals = [
            r.get(cost_key) for r in stage2_rows if r.get("action") == action and r.get(cost_key) is not None
        ]
        b2["within_stage2_by_action"][action] = {"mean_cost_adj_rel_return_pct": _mean(vals), "n": len(vals)}

    b2b = {}
    for modulator in ("trend_short", "extended", "correction_class"):
        buckets = {}
        values = sorted(
            {r.get(modulator) for r in stage2_rows if r.get(modulator) is not None}, key=str
        )
        for val in values:
            vals = [
                r.get(cost_key)
                for r in stage2_rows
                if r.get(modulator) == val and r.get(cost_key) is not None
            ]
            buckets[str(val)] = {"mean_cost_adj_rel_return_pct": _mean(vals), "n": len(vals)}
        b2b[modulator] = buckets

    b3 = _permutation_test_stage2(stage2_rows, cost_key, cfg)

    return {
        "B0_label_sanity": b0,
        "B1_stage_alone": b1,
        "B2_action_within_stage2": b2,
        "B2b_modulators": b2b,
        "B3_permutation": b3,
    }


# ---------------------------------------------------------------------------
# Phase 5 — per-component measurement (read-only; writes/mutates nothing)
# ---------------------------------------------------------------------------

def _wilson_ci_on_dates(rows: list[dict], key: str) -> dict | None:
    from ..core.utils import wilson_interval

    hits, total = 0, 0
    for _date, rs in _rows_by_date(rows).items():
        vals = [r.get(key) for r in rs if r.get(key) is not None]
        if not vals:
            continue
        total += 1
        if (sum(1 for v in vals if v) / len(vals)) > 0.5:
            hits += 1
    if total == 0:
        return None
    p = hits / total
    lo, hi = wilson_interval(p, total)
    return {"p": round(p, 4), "ci": [round(lo, 4), round(hi, 4)], "n_dates": total}


def _family_stage(rows: list[dict], h: int) -> dict:
    rel_key, out_key = _h("rel_return_pct", h), _h("outperformed", h)
    out = {}
    for stage in (1, 2, 3, 4):
        srows = [r for r in rows if r.get("stage") == stage]
        vals = [r.get(rel_key) for r in srows if r.get(rel_key) is not None]
        out[f"stage_{stage}"] = {
            "mean_rel_return_pct": _mean(vals),
            "n": len(vals),
            "wilson_ci_outperformed": _wilson_ci_on_dates(srows, out_key),
        }
    return out


def _family_action_verb(rows: list[dict], h: int) -> dict:
    cost_key = _h("cost_adj_rel_return_pct", h)
    out = {}
    for action in ("Buy", "Hold", "Reduce", "Avoid", "Watchlist", "Wait"):
        vals = [r.get(cost_key) for r in rows if r.get("action") == action and r.get(cost_key) is not None]
        out[action] = {"mean_cost_adj_rel_return_pct": _mean(vals), "n": len(vals)}
    return out


# ---------------------------------------------------------------------------
# Phase 5 step 35 — cross-sectional IC panel: per-date Spearman IC for every
# factor (evidence-check booleans, health metrics, risk/opportunity scores)
# x every horizon. Replaces the pooled (non-per-date) Spearman that used to
# live directly in `_family_evidence_factors` — pooling rows across dates
# double-counts whatever a date's rows share in common, exactly the
# cross-sectional-correlation problem Fama-MacBeth exists to avoid elsewhere
# in this module.
# ---------------------------------------------------------------------------

def _factor_value(row: dict, factor: str):
    """A factor is looked up in whichever of the three families it lives
    in: risk/opportunity scores are top-level fields; evidence checks are
    booleans (coded 0/1 for Spearman); health metrics are already floats."""
    if factor in ("risk_score", "opportunity_score"):
        return row.get(factor)
    ef = row.get("evidence_factors") or {}
    if factor in ef:
        v = ef[factor]
        return None if v is None else (1 if v else 0)
    health = row.get("health") or {}
    if factor in health:
        return health[factor]
    return None


def all_factor_names(rows: list[dict]) -> list[str]:
    names = {name for r in rows for name in (r.get("evidence_factors") or {})}
    names |= {m for r in rows for m in (r.get("health") or {})}
    names |= {"risk_score", "opportunity_score"}
    return sorted(names)


def _factor_ic_series(rows: list[dict], factor: str, h: int) -> list[tuple[str, float]]:
    """Per-date Spearman IC of one factor against the forward relative
    return at horizon h. Requires >=5 cross-sectional observations on a
    date before that date contributes a value at all."""
    rel_key = _h("rel_return_pct", h)
    out = []
    for date, rs in sorted(_rows_by_date(rows).items()):
        pairs = [
            (_factor_value(r, factor), r.get(rel_key))
            for r in rs
            if _factor_value(r, factor) is not None and r.get(rel_key) is not None
        ]
        if len(pairs) < 5:
            continue
        ic = _spearman([p[0] for p in pairs], [p[1] for p in pairs])
        if ic is not None:
            out.append((date, ic))
    return out


def _factor_quantile_spread_series(rows: list[dict], factor: str, h: int) -> list[float]:
    """Per-date Q5-Q1 spread of forward return, sorted by factor value into
    quintiles on that date."""
    rel_key = _h("rel_return_pct", h)
    out = []
    for _date, rs in sorted(_rows_by_date(rows).items()):
        pairs = [
            (_factor_value(r, factor), r.get(rel_key))
            for r in rs
            if _factor_value(r, factor) is not None and r.get(rel_key) is not None
        ]
        if len(pairs) < 5:
            continue
        pairs.sort(key=lambda p: p[0])
        n = len(pairs)
        q = max(1, n // 5)
        q1 = _mean(p[1] for p in pairs[:q])
        q5 = _mean(p[1] for p in pairs[-q:])
        if q1 is not None and q5 is not None:
            out.append(q5 - q1)
    return out


def _rolling_ic(ic_series: list[tuple[str, float]], window_days: int = 365) -> list[dict]:
    """Rolling ~12-month IC: at each sampled date, Fisher-z average of every
    IC value from that date back to `window_days` earlier (inclusive)."""
    dates = [pd.Timestamp(d) for d, _ in ic_series]
    vals = [v for _, v in ic_series]
    out = []
    for i, d in enumerate(dates):
        start = d - pd.Timedelta(days=window_days)
        window_vals = [vals[j] for j in range(i + 1) if dates[j] > start]
        out.append({"date": str(d.date()), "rolling_ic": fisher_z_mean(window_vals)})
    return out


def _ic_by_regime(rows: list[dict], factor: str, h: int, min_dates: int) -> dict:
    by_regime: dict[str | None, list[dict]] = {}
    for r in rows:
        by_regime.setdefault(r.get("regime"), []).append(r)
    out = {}
    for regime, rs in sorted(by_regime.items(), key=lambda kv: str(kv[0])):
        if regime is None:
            continue
        ic_series = [ic for _d, ic in _factor_ic_series(rs, factor, h)]
        if len(ic_series) < min_dates:
            out[regime] = {
                "insufficient_dates": True, "n_dates": len(ic_series),
                "note": f"insufficient dates in regime {regime} (min {min_dates})",
            }
            continue
        out[regime] = {
            "insufficient_dates": False,
            "mean_ic": fisher_z_mean(ic_series),
            "n_dates": len(ic_series),
        }
    return out


def _factor_ic_panel_entry(rows: list[dict], factor: str, h: int, lags: int, min_dates: int) -> dict:
    ic_series = _factor_ic_series(rows, factor, h)
    ic_vals = [v for _d, v in ic_series]
    fm = fama_macbeth_ic(ic_vals, lags)
    ic_ir = None
    if len(ic_vals) >= 2:
        arr = np.array(ic_vals, dtype=float)
        sd = float(arr.std(ddof=1))
        ic_ir = float(arr.mean() / sd) if sd > 0 else None
    q_series = _factor_quantile_spread_series(rows, factor, h)
    q_fm = fama_macbeth(q_series, lags)
    return {
        "mean_ic": fm["mean"],
        "t_stat": fm["t_stat"],
        "p_value": fm["p_value"],
        "n_dates": fm["n_dates"],
        "ic_ir": round(ic_ir, 4) if ic_ir is not None else None,
        "rolling_12m_ic": _rolling_ic(ic_series),
        "quantile_spread_q5_q1": {
            "mean_pct": q_fm["mean"], "t_stat": q_fm["t_stat"],
            "p_value": q_fm["p_value"], "n_dates": q_fm["n_dates"],
        },
        "by_regime": _ic_by_regime(rows, factor, h, min_dates),
    }


def compute_ic_panel(rows: list[dict], cfg, cadence_days: int | None = None) -> dict:
    """The full cross-sectional IC panel (plan 11 Phase 5 step 35): every
    factor x every horizon. EXPLORATORY — feeds `_fit_evidence_weights`
    (which applies its own FDR + sign-consistency gate) but gates no
    production number directly from here."""
    nb = cfg.narrative_backtest
    horizons = sorted(int(x) for x in nb.horizons)
    cadence = int(cadence_days) if cadence_days is not None else int(nb.exploratory_every_days)
    min_dates = int(nb.min_independent_dates)
    factors = all_factor_names(rows)

    panel = {}
    for factor in factors:
        per_horizon = {}
        for h in horizons:
            lags = _nw_lags_for_cadence(h, cadence)
            per_horizon[f"h{h}"] = _factor_ic_panel_entry(rows, factor, h, lags, min_dates)
        panel[factor] = {
            "by_horizon": per_horizon,
            "decay_curve": {f"h{h}": per_horizon[f"h{h}"]["mean_ic"] for h in horizons},
        }
    return panel


def _family_evidence_factors(rows: list[dict], h: int, cadence_days: int) -> dict:
    rel_key, out_key = _h("rel_return_pct", h), _h("outperformed", h)
    names = sorted({name for r in rows for name in (r.get("evidence_factors") or {})})
    lags = _nw_lags_for_cadence(h, cadence_days)
    out = {}
    for name in names:
        fired = [r for r in rows if (r.get("evidence_factors") or {}).get(name) is True]
        not_fired = [r for r in rows if (r.get("evidence_factors") or {}).get(name) is False]
        # Per-date Spearman IC, Fisher-z combined — NOT the pooled Spearman
        # over every row this used to be (plan 11 Phase 5 step 35).
        ic_series = [ic for _d, ic in _factor_ic_series(rows, name, h)]
        fm = fama_macbeth_ic(ic_series, lags)
        out[name] = {
            "ic_spearman": fm["mean"],
            "ic_t_stat": fm["t_stat"],
            "ic_p_value": fm["p_value"],
            "ic_n_dates": fm["n_dates"],
            "mean_when_fired": _mean(r.get(rel_key) for r in fired),
            "mean_when_not_fired": _mean(r.get(rel_key) for r in not_fired),
            "n_fired": len(fired),
            "n_not_fired": len(not_fired),
            "wilson_ci_outperformed_when_fired": _wilson_ci_on_dates(fired, out_key),
        }
    return out


def _family_health_metrics(rows: list[dict], h: int) -> dict:
    rel_key = _h("rel_return_pct", h)
    metric_names = sorted({m for r in rows for m in (r.get("health") or {})})
    out = {}
    for m in metric_names:
        pairs = [
            ((r.get("health") or {}).get(m), r.get(rel_key))
            for r in rows
            if (r.get("health") or {}).get(m) is not None and r.get(rel_key) is not None
        ]
        if len(pairs) < 6:
            out[m] = {"top_tercile_mean": None, "bottom_tercile_mean": None, "spread": None, "n": len(pairs)}
            continue
        pairs.sort(key=lambda p: p[0])
        n = len(pairs)
        cut = max(1, n // 3)
        bottom_mean = _mean(p[1] for p in pairs[:cut])
        top_mean = _mean(p[1] for p in pairs[-cut:])
        spread = (top_mean - bottom_mean) if (top_mean is not None and bottom_mean is not None) else None
        out[m] = {"top_tercile_mean": top_mean, "bottom_tercile_mean": bottom_mean, "spread": spread, "n": n}
    return out


def _family_correction(rows: list[dict], h: int) -> dict:
    out_key = _h("outperformed", h)
    classes = sorted({r.get("correction_class") for r in rows if r.get("correction_class")})
    out = {}
    for c in classes:
        crows = [r for r in rows if r.get("correction_class") == c]
        vals = [r.get(out_key) for r in crows if r.get(out_key) is not None]
        resumption = (sum(1 for v in vals if v) / len(vals)) if vals else None
        out[c] = {"resumption_rate": round(resumption, 4) if resumption is not None else None, "n": len(vals)}
    return out


def _family_breakout(rows: list[dict], h: int) -> dict:
    out_key, rel_key = _h("outperformed", h), _h("rel_return_pct", h)
    hits = [r for r in rows if r.get("breakout_signal")]
    vals = [r.get(out_key) for r in hits if r.get(out_key) is not None]
    hit_rate = (sum(1 for v in vals if v) / len(vals)) if vals else None
    return {
        "hit_rate_outperformed": round(hit_rate, 4) if hit_rate is not None else None,
        "mean_rel_return_pct": _mean(r.get(rel_key) for r in hits),
        "n": len(hits),
    }


def _family_scenarios(rows: list[dict]) -> dict:
    pairs = [
        (r.get("primary_scenario_prob"), r.get("primary_scenario_outcome"))
        for r in rows
        if r.get("primary_scenario_prob") is not None and r.get("primary_scenario_outcome") is not None
    ]
    if not pairs:
        return {"brier_score": None, "n": 0, "reliability_deciles": []}
    brier = _mean(((p / 100.0) - o) ** 2 for p, o in pairs)
    ordered = sorted(pairs, key=lambda x: x[0])
    n = len(ordered)
    deciles = []
    for i in range(10):
        lo, hi = i * n // 10, (i + 1) * n // 10
        chunk = ordered[lo:hi]
        if not chunk:
            continue
        deciles.append(
            {
                "predicted_mean": _mean(p for p, _ in chunk),
                "realized_rate": _mean(o for _, o in chunk),
                "n": len(chunk),
            }
        )
    return {"brier_score": round(brier, 4) if brier is not None else None, "n": len(pairs), "reliability_deciles": deciles}


def _family_risk_score(rows: list[dict], h: int) -> dict:
    dd_key = _h("max_drawdown_pct", h)
    pairs = [
        (r.get("risk_score"), r.get(dd_key))
        for r in rows
        if r.get("risk_score") is not None and r.get(dd_key) is not None
    ]
    return {
        "rank_correlation_vs_drawdown": _spearman([p[0] for p in pairs], [p[1] for p in pairs]),
        "n": len(pairs),
    }


def _family_wave(rows: list[dict], h: int) -> dict:
    rel_key = _h("rel_return_pct", h)
    out = {}
    keys = sorted({(r.get("wave_kind"), r.get("wave_direction")) for r in rows if r.get("wave_kind")})
    for k in keys:
        krows = [r for r in rows if (r.get("wave_kind"), r.get("wave_direction")) == k]
        vals = [r.get(rel_key) for r in krows if r.get(rel_key) is not None]
        out[f"{k[0]}_{k[1]}"] = {"mean_rel_return_pct": _mean(vals), "n": len(vals)}
    return out


_PRIMARY_SERIES_FN = {
    "stage_separation": _stage_spread_series,
    "action_within_stage2": _action_spread_series,
    "risk_vs_drawdown": _risk_drawdown_corr_series,
}
_PRIMARY_IS_CORRELATION = {"risk_vs_drawdown"}


def _regime_breakdown(rows: list[dict], hypothesis: str, h: int, cfg, cadence_days: int) -> dict:
    """Each primary's Fama-MacBeth mean, re-run within each regime bucket
    (plan 11 Phase 5 step 37) instead of only the pooled headline number.
    A thin regime (fewer independent dates than `min_independent_dates`)
    reports that honestly rather than a garbage number from too few
    dates."""
    nb = cfg.narrative_backtest
    min_dates = int(nb.min_independent_dates)
    lags = _nw_lags_for_cadence(h, cadence_days)
    series_fn = _PRIMARY_SERIES_FN[hypothesis]
    is_corr = hypothesis in _PRIMARY_IS_CORRELATION

    regimes = sorted({r.get("regime") for r in rows if r.get("regime") is not None})
    out = {}
    for regime in regimes:
        regime_rows = [r for r in rows if r.get("regime") == regime]
        series = series_fn(regime_rows, h)
        if len(series) < min_dates:
            out[regime] = {
                "insufficient_dates": True, "n_dates": len(series),
                "note": f"insufficient dates in regime {regime} (min {min_dates})",
            }
            continue
        fm = fama_macbeth_ic(series, lags) if is_corr else fama_macbeth(series, lags)
        out[regime] = {**fm, "insufficient_dates": False}
    return out


def edge_report(rows: list[dict], cfg) -> dict:
    """Read-only. Writes no file, mutates no config. 3 pre-registered
    primary hypotheses (FDR-corrected, holdout-gated elsewhere) plus
    EXPLORATORY families (including the cross-sectional IC panel) that
    gate nothing. Each primary additionally ships a block-bootstrap CI, a
    survivorship-sensitivity bound, and a per-regime breakdown (plan 11
    Phase 5 steps 36-37) — none of that changes what gates production
    weights, only what the report is honest about."""
    nb = cfg.narrative_backtest
    h = int(nb.primary_horizon)
    min_resolved = int(nb.min_resolved)
    min_dates = int(nb.min_independent_dates)

    dates = sorted({r["date"] for r in rows})
    n_dates = len(dates)
    header = {
        "resolved_rows": len(rows),
        "n_independent_dates": n_dates,
        "horizons": [int(x) for x in nb.horizons],
        "primary_horizon": h,
        "cadence_days": int(nb.exploratory_every_days),
        "headline_cadence_days": int(nb.sample_every_days),
        "overlap_caveat": (
            "exploratory cadence uses overlapping simulation windows — "
            "effective sample is smaller than the row count"
        ),
        "survivorship_caveat": (
            "universe is current NIFTY-500 constituents unless data/universe_history/ "
            "holds dated constituent snapshots (see load_constituents_asof); delisted "
            "losers are absent from history either way — see survivorship_sensitivity "
            "on primary claims"
        ),
        "primary_hypotheses": list(PRIMARY_HYPOTHESES),
        "fdr_alpha": float(nb.fdr_alpha),
    }

    if len(rows) < min_resolved or n_dates < min_dates:
        return {
            "header": header,
            "insufficient_evidence": True,
            "note": (
                f"insufficient evidence: {len(rows)} rows (min {min_resolved}), "
                f"{n_dates} independent dates (min {min_dates}) — priors retained"
            ),
        }

    # edge_report always runs on the exploratory (dense-cadence) dataset —
    # never the gating dataset — so lags are derived at that cadence.
    exploratory_cadence = int(nb.exploratory_every_days)
    stage_fm = fm_stage_separation(rows, cfg, exploratory_cadence)
    action_fm = fm_action_within_stage2(rows, cfg, exploratory_cadence)
    risk_fm = fm_risk_vs_drawdown(rows, cfg, exploratory_cadence)
    primary_pvals = [stage_fm["p_value"], action_fm["p_value"], risk_fm["p_value"]]
    adjusted, rejected = bh_fdr(primary_pvals, float(nb.fdr_alpha))

    # Block-bootstrap CI (plan 11 Phase 5 step 36c): resample contiguous
    # DATE blocks (not rows) so the serial dependence within a horizon
    # survives resampling — block length strictly exceeds the number of
    # cadence-spaced samples inside one primary_horizon window.
    block_len = _nw_lags_for_cadence(h, exploratory_cadence) + 1
    n_boot = int(nb.bootstrap_blocks)
    boot_seed = int(nb.permutation_seed)
    stage_ci = block_bootstrap_ci(_stage_spread_series(rows, h), block_len, n_boot, boot_seed)
    action_ci = block_bootstrap_ci(_action_spread_series(rows, h), block_len, n_boot, boot_seed)
    risk_ci = block_bootstrap_ci(_risk_drawdown_corr_series(rows, h), block_len, n_boot, boot_seed)

    # Survivorship sensitivity (plan 11 Phase 5 step 36c): a bounding
    # interval, not a measurement (no PIT constituent history exists for
    # most of the universe — see load_constituents_asof). Applied to every
    # primary for uniformity; for risk_vs_drawdown the "point estimate" is
    # a rank correlation, not a return, so the bound is best read as a
    # sensitivity-of-a-sensitivity rather than a return-in-rupees claim.
    years_span = max((pd.Timestamp(dates[-1]) - pd.Timestamp(dates[0])).days / 365.0, 0.1)
    stage_surv = survivorship_sensitivity(stage_fm["mean"], years_span)
    action_surv = survivorship_sensitivity(action_fm["mean"], years_span)
    risk_surv = survivorship_sensitivity(risk_fm["mean"], years_span)

    perm = _permutation_test_stage2(
        [r for r in rows if r.get("stage") == 2], _h("cost_adj_rel_return_pct", h), cfg
    )

    primary_results = {
        "stage_separation": {
            **stage_fm, "p_value_adj": adjusted[0], "significant": rejected[0],
            "block_bootstrap_ci": {"low_pct": stage_ci[0], "high_pct": stage_ci[1]},
            "survivorship_sensitivity": stage_surv,
            "by_regime": _regime_breakdown(rows, "stage_separation", h, cfg, exploratory_cadence),
        },
        "action_within_stage2": {
            **action_fm, "p_value_adj": adjusted[1], "significant": rejected[1],
            "block_bootstrap_ci": {"low_pct": action_ci[0], "high_pct": action_ci[1]},
            "survivorship_sensitivity": action_surv,
            "permutation": perm,
            "by_regime": _regime_breakdown(rows, "action_within_stage2", h, cfg, exploratory_cadence),
        },
        "risk_vs_drawdown": {
            **risk_fm, "p_value_adj": adjusted[2], "significant": rejected[2],
            "block_bootstrap_ci": {"low": risk_ci[0], "high": risk_ci[1]},
            "survivorship_sensitivity": risk_surv,
            "by_regime": _regime_breakdown(rows, "risk_vs_drawdown", h, cfg, exploratory_cadence),
        },
    }

    ic_panel = compute_ic_panel(rows, cfg, exploratory_cadence)
    families = {
        "weinstein_stage": _family_stage(rows, h),
        "action_verb": _family_action_verb(rows, h),
        "evidence_factors": _family_evidence_factors(rows, h, exploratory_cadence),
        "health_metrics": _family_health_metrics(rows, h),
        "correction_classes": _family_correction(rows, h),
        "breakout_rule": _family_breakout(rows, h),
        "scenario_probabilities": _family_scenarios(rows),
        "risk_score": _family_risk_score(rows, h),
        "wave_leg_kind": _family_wave(rows, h),
        "ic_panel": ic_panel,
    }
    n_exploratory = sum(len(v) for v in families.values() if isinstance(v, dict))

    # Deflated-Sharpe-lite / spec-count accounting (plan 11 Phase 5 step
    # 38b): a full deflated-Sharpe-ratio implementation is out of proportion
    # to what this backtest reports (there is no Sharpe ratio here — the
    # primaries are Fama-MacBeth means). The honest minimum instead: record
    # how many specifications this run actually explored (3 pre-registered
    # primaries, gated by FDR + holdout, plus every exploratory factor x
    # horizon cell in the IC panel and the other exploratory families) so a
    # reader can see the multiple-comparisons burden the FDR correction is
    # already absorbing only for the 3 primaries — nothing exploratory here
    # is protected by that correction, and none of it gates production.
    n_ic_panel_specs = len(ic_panel) * len(header["horizons"])
    n_specifications_explored = len(PRIMARY_HYPOTHESES) + n_exploratory + n_ic_panel_specs

    return {
        "header": {
            **header,
            "n_exploratory_results": n_exploratory,
            "n_specifications_explored": n_specifications_explored,
            "multiple_comparisons_note": (
                f"{n_specifications_explored} specifications explored this run "
                f"({len(PRIMARY_HYPOTHESES)} pre-registered primaries, FDR-controlled; "
                f"{n_exploratory + n_ic_panel_specs} exploratory cells, none FDR-controlled "
                "and none gating — read exploratory significance accordingly"
            ),
        },
        "insufficient_evidence": False,
        "primary": primary_results,
        "exploratory": {name: {"label": "EXPLORATORY — not gating", "results": v} for name, v in families.items()},
    }


def render_report(report: dict) -> str:
    lines = []
    h = report["header"]
    lines.append(
        f"Narrative backtest report — {h['resolved_rows']} resolved rows, "
        f"{h['n_independent_dates']} independent dates, horizons {h['horizons']} "
        f"(primary={h['primary_horizon']})"
    )
    lines.append(f"  cadence: exploratory every {h['cadence_days']}d, headline every {h['headline_cadence_days']}d")
    lines.append(f"  {h['overlap_caveat']}")
    lines.append(f"  {h['survivorship_caveat']}")
    if report.get("insufficient_evidence"):
        lines.append(f"  {report['note']}")
        return "\n".join(lines)
    lines.append(
        f"  {len(h['primary_hypotheses'])} primary hypotheses (FDR alpha={h['fdr_alpha']}), "
        f"{h.get('n_exploratory_results', 0)} exploratory results (not gating)"
    )
    lines.append("\nPrimary hypotheses:")
    for name, res in report["primary"].items():
        lines.append(
            f"  {name}: mean={res['mean']}, t={res['t_stat']}, p={res['p_value']}, "
            f"p_adj={res['p_value_adj']}, n_dates={res['n_dates']}, significant={res['significant']}"
        )
    lines.append("\nExploratory families (EXPLORATORY — not gating):")
    for name, block in report["exploratory"].items():
        lines.append(f"  {name}: {json.dumps(block['results'], default=str)}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Phase 7 — holdout gate, fit, and per-component artifact
# ---------------------------------------------------------------------------

def _fit_evidence_weights(
    rows: list[dict], h: int, cadence_days: int, fdr_alpha: float, tau: float = 0.02,
) -> dict:
    """Fit per-factor weights from the cross-sectional IC panel (plan 11
    Phase 5 step 35) — two honesty fixes vs the old pooled-|IC| weighting:

    (a) sign-consistency: a check LABELED bullish (evidence.py's
    BULLISH_CHECKS) must show IC > +tau to earn weight — firing when it
    shouldn't (a negative IC) is disqualifying no matter how large |IC| is,
    the opposite of what weighting by abs(ic) did. Symmetric requirement
    for bearish-labeled checks (IC < -tau). A factor outside the labeled
    evidence checks (no known expected direction) is judged on |IC| > tau
    as before.

    (b) FDR discipline: a factor must clear Benjamini-Hochberg FDR across
    the FULL factor sweep before it is even eligible for a weight — the old
    code let every factor through this gate regardless of significance,
    even though these fitted weights flow straight into evidence.py's
    production scoring.
    """
    names = sorted({name for r in rows for name in (r.get("evidence_factors") or {})})
    lags = _nw_lags_for_cadence(h, cadence_days)

    ic_stats = {}
    for name in names:
        ic_series = [ic for _d, ic in _factor_ic_series(rows, name, h)]
        ic_stats[name] = fama_macbeth_ic(ic_series, lags)

    pvals = [ic_stats[n]["p_value"] for n in names]
    _adjusted, rejected = bh_fdr(pvals, fdr_alpha)
    fdr_rejected = {n: rejected[i] for i, n in enumerate(names)}

    edge_names = []
    for n in names:
        mean_ic = ic_stats[n]["mean"]
        if mean_ic is None or not fdr_rejected[n]:
            continue
        if n in _BULLISH_NAMES:
            if mean_ic <= tau:
                continue
        elif n in _BEARISH_NAMES:
            if mean_ic >= -tau:
                continue
        elif abs(mean_ic) <= tau:
            continue
        edge_names.append(n)

    total_abs = sum(abs(ic_stats[n]["mean"]) for n in edge_names)
    weights = {
        n: (round(abs(ic_stats[n]["mean"]) / total_abs, 4) if total_abs else 0.0)
        for n in edge_names
    }
    train_ic = {n: ic_stats[n]["mean"] for n in names}
    return {"weights": weights, "train_ic": train_ic, "fdr_rejected": fdr_rejected}


def _fit_health_thresholds(rows: list[dict], h: int) -> dict:
    rel_key = _h("rel_return_pct", h)
    metric_names = sorted({m for r in rows for m in (r.get("health") or {})})
    out = {}
    for m in metric_names:
        pairs = [
            ((r.get("health") or {}).get(m), r.get(rel_key))
            for r in rows
            if (r.get("health") or {}).get(m) is not None and r.get(rel_key) is not None
        ]
        if len(pairs) < 6:
            continue
        pairs.sort(key=lambda p: p[0])
        n = len(pairs)
        cut = max(1, n // 3)
        low_cut = pairs[cut - 1][0]
        high_cut = pairs[-cut][0]
        bottom_mean = _mean(p[1] for p in pairs[:cut])
        top_mean = _mean(p[1] for p in pairs[-cut:])
        positive_direction = (top_mean or 0.0) >= (bottom_mean or 0.0)
        out[m] = {"low_cut": low_cut, "high_cut": high_cut, "positive_direction": positive_direction}
    return out


def fit(train_rows: list[dict], cfg, cadence_days: int | None = None) -> dict:
    """Fit on TRAIN only. Never a final adoption — `gate()` decides whether
    each candidate survives the embargoed holdout. `cadence_days` defaults to
    `sample_every_days` — fit/gate operate on the non-overlapping gating
    dataset, not the dense exploratory one."""
    nb = cfg.narrative_backtest
    h = int(nb.primary_horizon)
    cadence = int(cadence_days) if cadence_days is not None else int(nb.sample_every_days)
    action_fm = fm_action_within_stage2(train_rows, cfg, cadence)
    return {
        "evidence": _fit_evidence_weights(train_rows, h, cadence, float(nb.fdr_alpha)),
        "stage_health": _fit_health_thresholds(train_rows, h),
        "action": {
            "train_spread_mean": action_fm["mean"],
            "train_t_stat": action_fm["t_stat"],
            "train_p_value": action_fm["p_value"],
            "n_dates": action_fm["n_dates"],
        },
    }


def _holdout_confirms_weights(weights: dict, rows: list[dict], h: int) -> bool:
    if not weights:
        return False
    rel_key = _h("rel_return_pct", h)
    xs, ys = [], []
    for r in rows:
        if r.get(rel_key) is None:
            continue
        factors = r.get("evidence_factors") or {}
        xs.append(sum(weights.get(n, 0.0) * (1 if factors.get(n) else 0) for n in weights))
        ys.append(r.get(rel_key))
    corr = _spearman(xs, ys)
    return corr is not None and corr > 0.02


def _holdout_confirms_health(health_fit: dict, rows: list[dict], h: int) -> bool:
    if not health_fit:
        return False
    rel_key = _h("rel_return_pct", h)
    confirmed = total = 0
    for m, params in health_fit.items():
        pairs = [
            ((r.get("health") or {}).get(m), r.get(rel_key))
            for r in rows
            if (r.get("health") or {}).get(m) is not None and r.get(rel_key) is not None
        ]
        if len(pairs) < 6:
            continue
        total += 1
        bottom = [p[1] for p in pairs if p[0] <= params["low_cut"]]
        top = [p[1] for p in pairs if p[0] >= params["high_cut"]]
        if not bottom or not top:
            continue
        holds = (_mean(top) >= _mean(bottom)) == params["positive_direction"]
        if holds:
            confirmed += 1
    return total > 0 and (confirmed / total) >= 0.5


def gate(fit_result: dict, holdout_rows: list[dict], cfg, cadence_days: int | None = None) -> dict:
    """Recompute on holdout with the fitted numbers. Adopt only if holdout
    quality >= the incumbent prior (zero spread / no edge) AND the
    component cleared FDR. Per-component — a validated stage classifier
    does not license removing the tag from `action`. `cadence_days`
    defaults to `sample_every_days` (non-overlapping gating cadence)."""
    nb = cfg.narrative_backtest
    alpha = float(nb.fdr_alpha)
    min_dates = int(nb.min_independent_dates)
    h = int(nb.primary_horizon)
    cadence = int(cadence_days) if cadence_days is not None else int(nb.sample_every_days)

    stage_fm = fm_stage_separation(holdout_rows, cfg, cadence)
    action_fm = fm_action_within_stage2(holdout_rows, cfg, cadence)
    risk_fm = fm_risk_vs_drawdown(holdout_rows, cfg, cadence)
    pvals = [stage_fm["p_value"], action_fm["p_value"], risk_fm["p_value"]]
    adjusted, rejected = bh_fdr(pvals, alpha)

    train_action = fit_result.get("action", {})
    action_ok = bool(
        rejected[1]
        and action_fm["n_dates"] >= min_dates
        and action_fm["mean"] is not None
        and action_fm["mean"] > 0
        and (train_action.get("train_spread_mean") or 0) > 0
    )

    evidence_weights = fit_result.get("evidence", {}).get("weights", {})
    evidence_ok = _holdout_confirms_weights(evidence_weights, holdout_rows, h) if evidence_weights else False

    health_fit = fit_result.get("stage_health", {})
    stage_health_ok = _holdout_confirms_health(health_fit, holdout_rows, h) if health_fit else False

    return {
        "per_component_calibrated": {
            "action": action_ok,
            "evidence": bool(evidence_ok),
            "stage_health": bool(stage_health_ok),
        },
        "holdout_diagnostics": {
            "stage_separation": {**stage_fm, "p_value_adj": adjusted[0], "significant": rejected[0]},
            "action_within_stage2": {**action_fm, "p_value_adj": adjusted[1], "significant": rejected[1]},
            "risk_vs_drawdown": {**risk_fm, "p_value_adj": adjusted[2], "significant": rejected[2]},
        },
    }


# ---------------------------------------------------------------------------
# Phase 5 step 38a — parameter-sensitivity sweeps: is a hand-picked
# threshold (RSI band edge, the ADX 25 trend-strength floor, an
# extension-% cap, an ATR% volatility cap, ...) a PLATEAU (the primary
# effect persists across nearby values — the exact number a domain expert
# picked by eye doesn't matter much) or a SPIKE (only the exact chosen
# value shows an effect — fragile, closer to overfitting than a genuine
# threshold)? Read-only, gates nothing.
# ---------------------------------------------------------------------------

def _with_override(cfg, param_path: str, value):
    """A Config identical to `cfg` except one dotted path is overridden —
    e.g. `_with_override(cfg, "momentum.adx_min", 20)`. Built off
    `cfg.as_dict()` (a deep copy), so the original `cfg` is untouched."""
    from ..config import Config

    data = cfg.as_dict()
    parts = param_path.split(".")
    cur = data
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = value
    return Config(data)


def _classify_sensitivity(points: list[dict], alpha: float) -> str:
    """Plateau vs spike verdict over a sweep's per-grid-value
    Fama-MacBeth results: `mean`/`p_value` at each grid value. A grid
    value counts as "showing the effect" only if it is both positive and
    FDR/alpha-significant. `insufficient_data` when fewer than 3 grid
    values produced a usable result at all."""
    usable = [p for p in points if p.get("mean") is not None and p.get("p_value") is not None]
    if len(usable) < 3:
        return "insufficient_data"
    significant = [p for p in usable if p["mean"] > 0 and p["p_value"] < alpha]
    if len(significant) >= max(2, len(usable) - 1):
        return "plateau"
    if len(significant) <= 1:
        return "spike"
    return "mixed"


def parameter_sensitivity_sweep(
    histories: dict[str, pd.DataFrame], benchmark: pd.DataFrame, cfg,
    param_path: str, grid: list, cadence_days: int | None = None,
) -> dict:
    """Rebuild the dataset at each grid value of `param_path` (a dotted
    config path) and refit the `action_within_stage2` primary's
    Fama-MacBeth mean at each — reusing the existing machinery per
    threshold value rather than a new statistical method. Read-only: does
    not gate anything, does not mutate `cfg`."""
    nb = cfg.narrative_backtest
    h = int(nb.primary_horizon)
    cadence = int(cadence_days) if cadence_days is not None else int(nb.exploratory_every_days)
    lags = _nw_lags_for_cadence(h, cadence)

    points = []
    for value in grid:
        swept_cfg = _with_override(cfg, param_path, value)
        rows = build_dataset(histories, benchmark, swept_cfg, cadence_days=cadence)
        fm = fama_macbeth(_action_spread_series(rows, h), lags)
        points.append(
            {"value": value, "mean": fm["mean"], "p_value": fm["p_value"], "n_dates": fm["n_dates"]}
        )

    return {
        "param_path": param_path,
        "grid": list(grid),
        "points": points,
        "verdict": _classify_sensitivity(points, float(nb.fdr_alpha)),
    }


def narrative_backtest_path(cfg):
    return resolve(str(cfg.narrative_backtest.file))


def save_narrative_backtest(artifact: dict, cfg) -> None:
    atomic_write_json(narrative_backtest_path(cfg), artifact)


def load_narrative_backtest(cfg) -> dict | None:
    p = narrative_backtest_path(cfg)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


# WeakKeyDictionary, NOT dict[id(cfg), ...]: id() is only unique while the
# object is alive — a dict keyed by id(cfg) can return another test's (or
# another caller's) stale artifact once the original cfg is garbage
# collected and a new Config happens to get the same id() (observed as
# order-dependent test flakiness). Keying on the object itself, held
# weakly, self-evicts on GC and never collides.
_calibration_cache: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def resolve_calibration(cfg) -> dict | None:
    """The one loader every consumer (evidence.py, rating.py, __init__.py)
    calls — cached per cfg-object-identity for the life of the process.
    Loads the artifact only if its `config_hash` matches the current
    config; a stale hash falls back to priors with a logged warning
    (mirrors calibration.py's stale-artifact handling)."""
    if cfg in _calibration_cache:
        return _calibration_cache[cfg]
    artifact = load_narrative_backtest(cfg)
    if artifact is not None:
        from ..core.utils import config_fingerprint

        if artifact.get("config_hash") != config_fingerprint(cfg):
            log.warning(
                "narrative_backtest.json config_hash is stale (config changed "
                "since the last fit); falling back to literature priors"
            )
            artifact = None
    _calibration_cache[cfg] = artifact
    return artifact


def run_fit_and_gate(rows: list[dict], cfg, harness_path: str = "full_orchestrator") -> dict:
    """Orchestrates Phase 6 (purged split) + Phase 7 (fit, gate, artifact).
    Writes `narrative_backtest.json` only if at least one component's
    holdout gate passed — otherwise "insufficient evidence, priors
    retained" is the (successful) outcome and nothing is written."""
    from ..core.utils import config_fingerprint

    nb = cfg.narrative_backtest
    if len(rows) < int(nb.min_resolved):
        return {"written": False, "note": "insufficient evidence, priors retained", "reason": "min_resolved"}

    train_rows, holdout_rows, split_meta = purge_and_split(rows, cfg)
    if split_meta.get("n_dates", 0) < int(nb.min_independent_dates):
        return {
            "written": False,
            "note": "insufficient evidence, priors retained",
            "reason": "min_independent_dates",
            "split": split_meta,
        }

    fit_result = fit(train_rows, cfg)
    gate_result = gate(fit_result, holdout_rows, cfg)
    flags = gate_result["per_component_calibrated"]

    if not any(flags.values()):
        return {
            "written": False,
            "note": "holdout gate failed for every component — priors retained",
            "fit": fit_result,
            "gate": gate_result,
            "split": split_meta,
        }

    artifact = {
        "config_hash": config_fingerprint(cfg),
        "horizons": [int(x) for x in nb.horizons],
        "primary_horizon": int(nb.primary_horizon),
        "n_train": len(train_rows),
        "n_holdout": len(holdout_rows),
        "n_independent_dates": split_meta.get("n_dates"),
        "train_window_end": split_meta.get("holdout_start"),
        "harness_path": harness_path,
        "per_component_calibrated": flags,
        "fit": fit_result,
        "gate": gate_result,
        "split": split_meta,
    }
    save_narrative_backtest(artifact, cfg)
    return {"written": True, "artifact": artifact}
