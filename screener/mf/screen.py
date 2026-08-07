"""Shared server-side fund-screening engine used by both the CLI and the web
API. Evaluate the Direct-Growth equity universe once (metrics + 3 ratings),
then derive per-screen dynamic filter schemas and apply filters/sorting.

One engine, three screens (short / long / sector) -- no per-screen hand-built
forms. Filter bounds are data-derived here, never hardcoded (contract guard).

Scale note: mfapi has no bulk-history endpoint, so evaluation fetches one NAV
history per fund (threaded, disk-cached 12h). `max_funds` caps the first-run
cost; the cap is reported, never silent.
# ponytail: sequential-per-fund fetch behind a thread pool + disk cache; a bulk
# NAV mirror would remove the fan-out if the universe grows past a few hundred.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from . import metrics as mfm
from . import rating as mfr

# lookback selector -> the trailing-return field it maps to
_LOOKBACK_FIELD = {"1m": "ret_1m_pct", "3m": "ret_3m_pct", "6m": "ret_6m_pct"}

# default sort (field, descending) per screen
SCREEN_SORT = {
    "short": ("ret_3m_pct", True),
    "long": ("cagr_5y_pct", True),
    "sector": ("short_score", True),
}


def load_universe(
    provider,
    refresh: bool = False,
    *,
    sectors_only: bool = False,
    sectors_first: bool = False,
) -> pd.DataFrame:
    """Equity Direct-Growth schemes (the rateable universe -- NAV is total
    return only for Growth plans).

    `sectors_only` keeps just Sectoral/Thematic funds (all the sector screen
    needs). `sectors_first` stably floats them to the front so a `head()` cap
    can't starve the sector panel (the AMFI ordering buries them near the end).
    """
    df = provider.list_schemes(refresh=refresh, direct_growth_only=True)
    df = df[df["asset_class"] == "equity"].reset_index(drop=True)
    if sectors_only:
        df = df[df["sector"].notna()].reset_index(drop=True)
    elif sectors_first:
        df = (
            df.assign(_s=df["sector"].notna())
            .sort_values("_s", ascending=False, kind="stable")
            .drop(columns="_s")
            .reset_index(drop=True)
        )
    return df


def _fetch_navs(provider, codes, refresh: bool = False, workers: int = 8) -> dict:
    def one(code):
        try:
            return code, provider.get_nav_history(code, refresh=refresh)
        except Exception:
            return code, None

    out = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for code, nav in ex.map(one, list(codes)):
            if nav is not None and len(nav) > 30:
                out[code] = nav
    return out


def evaluate_universe(
    provider,
    *,
    screen: str | None = None,
    max_funds: int | None = 250,
    refresh: bool = False,
    workers: int = 8,
) -> dict:
    """Returns {"rows": [...one per fund...], "n_universe": int, "n_evaluated": int,
    "capped": bool}. Each row is a flat dict of metrics + the 3 ratings.

    The sector screen evaluates only Sectoral/Thematic funds (all it needs)."""
    uni = load_universe(provider, refresh=refresh, sectors_only=(screen == "sector"))
    n_universe = len(uni)
    capped = max_funds is not None and n_universe > max_funds
    if capped:
        uni = uni.head(max_funds)

    nav_by_code = _fetch_navs(
        provider, uni["scheme_code"], refresh=refresh, workers=workers
    )

    rows = []
    for _, s in uni.iterrows():
        nav = nav_by_code.get(s["scheme_code"])
        if nav is None:
            continue
        m = mfm.compute_metrics(nav)
        short = mfr.short_term_rating(nav)
        long = mfr.long_term_rating(nav)
        # non-sectoral equity funds carry a pandas NaN sector; NaN is truthy in
        # Python, so coerce to None or it groups as a phantom "nan" sector.
        sector = None if pd.isna(s["sector"]) else s["sector"]
        rows.append(
            {
                "scheme_code": int(s["scheme_code"]),
                "scheme_name": s["scheme_name"],
                "fund_house": s["fund_house"],
                "category": s["category"],
                "sub_category": s["sub_category"],
                "sector": sector,
                **m,
                "short_label": short["label"],
                "short_score": short["score"],
                "short_factors": short["factors"],
                "long_label": long["label"],
                "long_score": long["score"],
                "long_factors": long["factors"],
            }
        )

    _attach_sector_ratings(rows, lookback="3m")
    return {
        "rows": rows,
        "n_universe": n_universe,
        "n_evaluated": len(rows),
        "capped": capped,
    }


def sector_momentum_panel(rows: list[dict], lookback: str = "3m") -> dict:
    """Median trailing return per sector at the given lookback -- the relative-
    momentum panel the sector rating/leaderboard rank on."""
    field = _LOOKBACK_FIELD[lookback]
    by_sector: dict[str, list[float]] = {}
    for r in rows:
        sec, v = r.get("sector"), r.get(field)
        if sec and v is not None:
            by_sector.setdefault(sec, []).append(v)
    return {s: float(pd.Series(v).median()) for s, v in by_sector.items() if v}


def _attach_sector_ratings(rows: list[dict], lookback: str = "3m") -> None:
    panel = sector_momentum_panel(rows, lookback)
    for r in rows:
        sec = r.get("sector")
        rating = mfr.sector_rotation_rating(sec, panel) if sec else None
        r["sector_label"] = rating["label"] if rating else None
        r["sector_score"] = rating["score"] if rating else None
        r["sector_factors"] = rating["factors"] if rating else None


def sector_leaderboard(rows: list[dict], lookback: str = "3m") -> list[dict]:
    """Sectors ranked by relative momentum, with trend + rank (level-1 view of
    the rotation screen)."""
    panel = sector_momentum_panel(rows, lookback)
    ranked = mfr.rank_sectors(panel)
    # relative strength vs cross-sector median; accelerating = short lookback > long
    fast = sector_momentum_panel(rows, "1m")
    slow = sector_momentum_panel(rows, "6m")
    med = float(pd.Series(list(panel.values())).median()) if panel else 0.0
    for r in ranked:
        s = r["sector"]
        r["rel_strength"] = round(r["momentum"] - med, 2)
        r["accelerating"] = bool(fast.get(s, 0.0) > slow.get(s, 0.0))
        r["n_funds"] = sum(1 for x in rows if x.get("sector") == s)
    return ranked


# ---- dynamic filter schema (server-driven) --------------------------------


def _range(rows, field, param_id, step, label, help_, permissive="min"):
    """A range filter. `param_id` is the query-param name apply_filters reads
    (e.g. 'min_3m_return'); bounds are derived from `field` in the live data.
    `permissive` picks the default that keeps every row ('min' for a >= floor,
    'max' for a <= cap)."""
    vals = [r[field] for r in rows if r.get(field) is not None]
    lo = round(min(vals), 2) if vals else 0.0
    hi = round(max(vals), 2) if vals else 0.0
    return {
        "id": param_id,
        "field": field,
        "label": label,
        "type": "range",
        "min": lo,
        "max": hi,
        "step": step,
        "default": hi if permissive == "max" else lo,
        "help": help_,
    }


def _multiselect(rows, field, id_, label, help_):
    opts = sorted({r[field] for r in rows if r.get(field)})
    return {
        "id": id_,
        "label": label,
        "type": "multiselect",
        "options": opts,
        "default": [],
        "help": help_,
    }


def filter_schema(screen: str, rows: list[dict]) -> list[dict]:
    """Per-screen filter definitions with data-derived bounds/options. Each
    filter's `id` is the query-param name; the UI renders controls generically
    and round-trips the value back under that id."""
    fh = _multiselect(rows, "fund_house", "fund_house", "Fund house", "Filter by AMC")
    cat = _multiselect(rows, "category", "category", "Category", "AMFI category")
    search = {
        "id": "q",
        "label": "Search by name",
        "type": "search",
        "default": "",
        "help": "Match scheme name",
    }

    def track(default):
        return {
            **_range(
                rows,
                "track_record_years",
                "min_track_record",
                0.5,
                "Min track record (years)",
                "Minimum years of NAV history",
            ),
            "default": default,
        }

    if screen == "short":
        return [
            cat,
            {
                "id": "rating",
                "label": "Short-term rating",
                "type": "multiselect",
                "options": mfr._SHORT_LABELS,
                "default": [],
                "help": "Rating bucket",
            },
            _range(
                rows,
                "ret_3m_pct",
                "min_3m_return",
                1.0,
                "3-month return ≥",
                "Minimum 3-month return",
            ),
            _range(
                rows,
                "ret_6m_pct",
                "min_6m_return",
                1.0,
                "6-month return ≥",
                "Minimum 6-month return",
            ),
            {
                "id": "uptrend_only",
                "label": "Uptrend only",
                "type": "toggle",
                "default": False,
                "help": "NAV above short MA and rising",
            },
            _range(
                rows,
                "vol_pct",
                "max_volatility",
                1.0,
                "Max volatility ≤",
                "Cap annualized volatility",
                permissive="max",
            ),
            _range(
                rows,
                "max_drawdown_pct",
                "min_drawdown",
                1.0,
                "Max drawdown ≥ (less negative)",
                "Exclude funds far below peak",
            ),
            track(1.0),
            fh,
            search,
        ]
    if screen == "long":
        return [
            cat,
            {
                "id": "rating",
                "label": "Long-term rating",
                "type": "multiselect",
                "options": mfr._LONG_LABELS,
                "default": [],
                "help": "Rating bucket",
            },
            _range(
                rows,
                "cagr_5y_pct",
                "min_5y_cagr",
                1.0,
                "5-year CAGR ≥",
                "Minimum 5-year CAGR",
            ),
            _range(
                rows,
                "cagr_3y_pct",
                "min_3y_cagr",
                1.0,
                "3-year CAGR ≥",
                "Minimum 3-year CAGR",
            ),
            _range(
                rows,
                "rolling_1y_consistency_pct",
                "min_consistency",
                1.0,
                "Rolling-return consistency ≥",
                "% of 1y windows positive",
            ),
            _range(
                rows,
                "max_drawdown_pct",
                "min_drawdown",
                1.0,
                "Max drawdown ≥ (less negative)",
                "Downside protection",
            ),
            _range(
                rows, "sortino", "min_sortino", 0.1, "Sortino ≥", "Risk-adjusted return"
            ),
            track(3.0),
            fh,
            search,
        ]
    # sector — leaderboard controls (client-side) + drill-down filters
    return [
        {
            "id": "lookback",
            "label": "Momentum lookback",
            "type": "single-select",
            "options": ["1m", "3m", "6m"],
            "default": "3m",
            "help": "Drives the ranking",
        },
        {
            "id": "top_sectors",
            "label": "Top-N sectors",
            "type": "range",
            "min": 1,
            "max": 10,
            "step": 1,
            "default": 5,
            "help": "Leaders only",
        },
        {
            "id": "outperforming_only",
            "label": "Outperforming market only",
            "type": "toggle",
            "default": False,
            "help": "Relative strength > 0",
        },
        {
            "id": "accelerating_only",
            "label": "Accelerating only",
            "type": "toggle",
            "default": False,
            "help": "Short lookback momentum > long",
        },
        track(1.0),
        fh,
        search,
    ]


# ---- apply filters --------------------------------------------------------


def _gte(row, field, params, key):
    v = params.get(key)
    return v is None or (row.get(field) is not None and row[field] >= float(v))


def apply_filters(
    rows: list[dict], screen: str, params: dict
) -> tuple[list[dict], int]:
    """Filter + sort rows for a screen. Returns (rows, total_before_limit)."""
    out = []
    for r in rows:
        if not _gte(r, "track_record_years", params, "min_track_record"):
            continue
        cats = params.get("category")
        if cats and r.get("category") not in cats:
            continue
        fhs = params.get("fund_house")
        if fhs and r.get("fund_house") not in fhs:
            continue
        q = (params.get("q") or "").strip().lower()
        if q and q not in str(r.get("scheme_name", "")).lower():
            continue
        sec = params.get("sector")  # sector-screen drill-down
        if sec and r.get("sector") != sec:
            continue

        if screen == "short":
            labs = params.get("short_label")
            if labs and r.get("short_label") not in labs:
                continue
            if not _gte(r, "ret_3m_pct", params, "min_3m_return"):
                continue
            if not _gte(r, "ret_6m_pct", params, "min_6m_return"):
                continue
            if (
                params.get("uptrend_only")
                and (r.get("short_factors") or {}).get("uptrend", 0) < 1.0
            ):
                continue
            mv = params.get("max_volatility")
            if mv is not None and (
                r.get("vol_pct") is None or r["vol_pct"] > float(mv)
            ):
                continue
            if not _gte(r, "max_drawdown_pct", params, "min_drawdown"):
                continue
        elif screen == "long":
            labs = params.get("long_label")
            if labs and r.get("long_label") not in labs:
                continue
            if not _gte(r, "cagr_5y_pct", params, "min_5y_cagr"):
                continue
            if not _gte(r, "cagr_3y_pct", params, "min_3y_cagr"):
                continue
            if not _gte(r, "rolling_1y_consistency_pct", params, "min_consistency"):
                continue
            if not _gte(r, "max_drawdown_pct", params, "min_drawdown"):
                continue
            if not _gte(r, "sortino", params, "min_sortino"):
                continue
        out.append(r)

    field, desc = SCREEN_SORT.get(screen, ("short_score", True))
    sort_by = params.get("sort") or field
    out.sort(key=lambda r: (r.get(sort_by) is None, r.get(sort_by) or 0), reverse=desc)
    total = len(out)
    limit = params.get("limit")
    if limit:
        out = out[: int(limit)]
    return out, total
