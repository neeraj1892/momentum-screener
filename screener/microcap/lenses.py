"""Dual-horizon micro-cap lens engine (plan 12 Phase 2): twelve named
lenses — five short-horizon (trading) lenses and six long-horizon
investor-persona lenses plus a shared capital/liquidity pair — regrouped
into two composites the same way `recoanalyzer/decision.py` regroups the
analyzer's `overall` score onto a conviction/timing split.

Why this module exists. A single micro-cap score answers two different
questions at once and therefore answers neither well: "should a trader act
on this today" and "should an investor own this business at all" pull in
opposite directions for a name that is, say, in Stage 2 (short-term go) but
carries a promoter pledge (long-term no). So the same already-computed
inputs are regrouped onto two axes:

  short_term_composite — should a TRADER act today: market regime, stage,
                          technicals, index-vs-benchmark relative strength,
                          liquidity (low ADTV is a penalty here).
  long_term_composite  — should an INVESTOR own this at all: six investor-
                          persona lenses (Jhunjhunwala, Buffett, Kacholia,
                          Bakshi, Greenblatt, Cassel) plus capital
                          efficiency and liquidity — sign-flipped for the
                          long book, where illiquidity is Cassel-style
                          "size down", not a penalty.

...and resolved into one of the platform's existing retail verbs by
`resolve_microcap_call`, an ordered, first-match-wins matrix copying
`recoanalyzer/decision.py::resolve_call`'s shape.

Everything here is a PURE function of its arguments plus config: no
provider, no file I/O, no clock, no mutation of the `Config` passed in, and
no import of `yfinance` or any provider/engine module — enforced by
`tests/test_microcap_lenses.py`'s purity test. Phase 3's `screen_microcaps`
is the only place that ever calls a provider or computes ROCE/PEG/pledge
vetoes/etc.; it hands this module plain dicts, and this module never
fetches anything itself. There is deliberately no `Lens`/`Persona` class
hierarchy — each "investor" is a named pure function plus a named-check
table, copying `narrative/evidence.py`'s `BULLISH_CHECKS`/`CHECK_WEIGHTS`
pattern (plan §0.3: no such abstraction exists in this codebase, and none
should be invented here).

NOT CALIBRATED. Every weight and threshold in this module is a declared
prior, never validated on a holdout — `microcap.calibrated` is `false` in
`config.yaml` and every caller must keep presenting these scores as such.
"""

from __future__ import annotations

from ..core.utils import clamp as _clamp, honest_scale as _rescale
from ..recoanalyzer.decision import CALL_ORDER

# ---------------------------------------------------------------------------
# Declared-prior thresholds. Not backtested — see the module docstring's
# NOT CALIBRATED paragraph. Numbers either come straight from the plan
# (`_BUFFETT_OCF_PAT_MIN`, `_BAKSHI_INTEREST_COVERAGE_MIN`,
# `_BAKSHI_OCF_PAT_MIN`) or are literature priors of the same magnitude as
# an existing calibrated-adjacent config value cited alongside them.
# ---------------------------------------------------------------------------

_ROCE_MIN = 0.15  # same magnitude as compounders.roe_min
_BUFFETT_ROE_MIN = 0.15
_BUFFETT_MAX_DE_PCT = 50.0
_BUFFETT_OCF_PAT_MIN = 0.8  # plan 12 Phase 2 explicit figure
_BAKSHI_INTEREST_COVERAGE_MIN = 3.0  # plan 12 Phase 2 explicit figure
_BAKSHI_OCF_PAT_MIN = 0.5  # plan 12 Phase 2 explicit earnings-quality red-flag figure
_BAKSHI_PEG_MAX = 1.5
_PE_EXPENSIVE_PCTL = 85.0  # matches decision.py::valuation_discipline_score's top tier
_GREENBLATT_PE_MAX = 20.0  # ~5% earnings yield
_CASSEL_PROMOTER_MIN_PCT = 30.0

# ---------------------------------------------------------------------------
# Shared named-check-table machinery, copying `narrative/evidence.py`'s
# BULLISH_CHECKS/CHECK_WEIGHTS/_CHECK_LABELS pattern (`:27-138`) and its
# largest-remainder share apportionment (`_attach_shares`, `:213`), adapted
# so a lens can also report *which inputs were too thin to check at all*
# rather than only pass/fail.
# ---------------------------------------------------------------------------


def _tier(score: float | None) -> str:
    if score is None:
        return "NO DATA"
    if score >= 70:
        return "PASS"
    if score >= 40:
        return "MIXED"
    return "FAIL"


def _shares(names: list[str], weights: dict[str, float]) -> dict[str, int]:
    """Largest-remainder apportionment so displayed shares sum to exactly
    100 — copies `evidence.py:213` (`_attach_shares`)."""
    total = sum(weights[n] for n in names)
    if not names or not total:
        return {n: 0 for n in names}
    exact = {n: weights[n] / total * 100 for n in names}
    floors = {n: int(exact[n]) for n in names}
    remainder = 100 - sum(floors.values())
    ordered = sorted(names, key=lambda n: (exact[n] - floors[n]), reverse=True)
    for n in ordered[:remainder]:
        floors[n] += 1
    return floors


def _run_checks(
    order: list[str],
    results: dict[str, bool],
    weights: dict[str, float],
    labels: dict[str, str],
    computable: set[str],
) -> tuple[float | None, list[dict], list[str]]:
    """(score 0-100 | None, checks, reasons) over only the checks whose
    inputs were actually present (`computable`) — the missing ones simply
    don't appear in the table, rather than being scored as a fail. `None`
    when nothing at all was computable, so the caller (and the composite's
    `_redistribute`) can tell "scored zero" apart from "could not score"."""
    live = [n for n in order if n in computable]
    if not live:
        return None, [], []
    total_w = sum(weights[n] for n in live)
    passed_w = sum(weights[n] for n in live if results.get(n))
    fraction = passed_w / total_w if total_w else 0.0
    score = round(_clamp(fraction * 100), 1)
    shares = _shares(live, weights)
    checks = [
        {
            "name": n,
            "label": labels[n],
            "passed": bool(results.get(n)),
            "weight": weights[n],
            "share": shares[n],
        }
        for n in live
    ]
    reasons = [f"{labels[n]}: {'yes' if results.get(n) else 'no'}." for n in live]
    return score, checks, reasons


def _missing_reason(lens_label: str, missing: list[str]) -> str | None:
    """The generic honesty note every lens (other than Bakshi's specifically
    worded one — see `lens_bakshi`) appends when part of its input was
    absent: never silently pass as if data were sufficient."""
    if not missing:
        return None
    return f"{lens_label} lens partially blind: missing {', '.join(missing)}."


# ---------------------------------------------------------------------------
# Lens 1: capital
# ---------------------------------------------------------------------------

_CAPITAL_ORDER = ["roce_level", "roce_trend_ok"]
_CAPITAL_WEIGHTS = {"roce_level": 0.6, "roce_trend_ok": 0.4}
_CAPITAL_LABELS = {
    "roce_level": f"ROCE at/above {_ROCE_MIN * 100:.0f}%",
    "roce_trend_ok": "ROCE trend rising or flat (not deteriorating)",
}


def lens_capital(inputs: dict, cfg) -> dict:
    """Capital efficiency: ROCE level + trend from `fundamentals/derived.py
    ::roce`. Sizing itself is Phase 3's job (`decision.py::size_for_call`)
    — this lens only judges whether the capital already deployed is
    earning its keep.

    `inputs`: {"roce": float|None (fraction, e.g. 0.18),
               "roce_trend": "rising"|"falling"|"flat"|"unknown"|None}."""
    roce_v = inputs.get("roce")
    roce_trend = inputs.get("roce_trend")
    missing: list[str] = []
    results: dict[str, bool] = {}
    computable: set[str] = set()

    if roce_v is not None:
        results["roce_level"] = roce_v >= _ROCE_MIN
        computable.add("roce_level")
    else:
        missing.append("roce")

    if roce_trend not in (None, "unknown"):
        results["roce_trend_ok"] = roce_trend in ("rising", "flat")
        computable.add("roce_trend_ok")
    else:
        missing.append("roce_trend")

    score, checks, reasons = _run_checks(
        _CAPITAL_ORDER, results, _CAPITAL_WEIGHTS, _CAPITAL_LABELS, computable
    )
    note = _missing_reason("Capital", missing)
    if note:
        reasons.append(note)
    return {
        "score": score,
        "verdict": _tier(score),
        "reasons": reasons,
        "checks": checks,
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Lens 2: liquidity (sign flips by horizon)
# ---------------------------------------------------------------------------


def lens_liquidity(inputs: dict, cfg, hclass: str) -> dict:
    """Sign flips by horizon (plan §0.4): for `hclass == "short"` low ADTV
    vs `cfg.microcap.min_adtv_crore` is a tradability penalty; for
    `hclass == "long"` illiquidity is Cassel-style "size down" framing, so
    the check table for "long" drops the ADTV check entirely rather than
    scoring it inverted — only the delivery-trend check (genuine
    accumulation vs. thin/manipulated volume) contributes to the score.

    `inputs`: {"adtv_crore": float|None,
               "delivery_pct_trend": "rising"|"falling"|"flat"|"unknown"|None}."""
    floor = float(cfg.microcap.min_adtv_crore)
    adtv = inputs.get("adtv_crore")
    d_trend = inputs.get("delivery_pct_trend")
    missing: list[str] = []
    results: dict[str, bool] = {}
    computable: set[str] = set()
    weights = {"delivery_trend_healthy": 1.0 if hclass == "long" else 0.3}
    labels = {
        "adtv_adequate": f"ADTV at/above the Rs {floor:.1f} Cr/day tradability floor",
        "delivery_trend_healthy": "delivery % trend rising or flat",
    }

    if hclass == "short":
        weights["adtv_adequate"] = 0.7
        if adtv is not None:
            results["adtv_adequate"] = adtv >= floor
            computable.add("adtv_adequate")
        else:
            missing.append("adtv_crore")

    if d_trend not in (None, "unknown"):
        results["delivery_trend_healthy"] = d_trend in ("rising", "flat")
        computable.add("delivery_trend_healthy")
    else:
        missing.append("delivery_pct_trend")

    order = (
        ["adtv_adequate", "delivery_trend_healthy"]
        if hclass == "short"
        else ["delivery_trend_healthy"]
    )
    score, checks, reasons = _run_checks(order, results, weights, labels, computable)

    if adtv is not None and adtv < floor:
        if hclass == "long":
            reasons.append(
                f"ADTV Rs {adtv:.2f} Cr/day is below the short-book floor "
                f"(Rs {floor:.1f} Cr) — illiquidity premium — size down, not a "
                f"reason to avoid, for the long book."
            )
        else:
            reasons.append(
                f"ADTV Rs {adtv:.2f} Cr/day is below the tradability floor "
                f"(Rs {floor:.1f} Cr) — thin trading risk for a short-horizon entry."
            )

    note = _missing_reason("Liquidity", missing)
    if note:
        reasons.append(note)
    return {
        "score": score,
        "verdict": _tier(score),
        "reasons": reasons,
        "checks": checks,
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Lens 3: market_trend (short-horizon only)
# ---------------------------------------------------------------------------

_TREND_ORDER = ["trend_bullish", "vol_not_high", "breadth_healthy"]
_TREND_WEIGHTS = {"trend_bullish": 0.4, "vol_not_high": 0.3, "breadth_healthy": 0.3}
_TREND_LABELS = {
    "trend_bullish": "market trend regime is Bull or Strong Bull",
    "vol_not_high": "volatility regime is not High Volatility",
    "breadth_healthy": "breadth (% of names above their 200-EMA) is >= 50%",
}
_BULLISH_TREND_REGIMES = ("Strong Bull", "Bull")


def lens_market_trend(inputs: dict, cfg) -> dict:
    """Short-horizon only (plan §0.4): the regime a trader is entering
    into, read straight from `regime.py::assess_regime`'s already-computed
    `trend_regime`/`vol_regime`/`breadth_pct` — no new indicator.

    `inputs`: {"trend_regime": str|None, "vol_regime": str|None,
               "breadth_pct": float|None}."""
    trend_regime = inputs.get("trend_regime")
    vol_regime = inputs.get("vol_regime")
    breadth = inputs.get("breadth_pct")
    missing: list[str] = []
    results: dict[str, bool] = {}
    computable: set[str] = set()

    if trend_regime is not None:
        results["trend_bullish"] = trend_regime in _BULLISH_TREND_REGIMES
        computable.add("trend_bullish")
    else:
        missing.append("trend_regime")

    if vol_regime is not None:
        results["vol_not_high"] = vol_regime != "High Volatility"
        computable.add("vol_not_high")
    else:
        missing.append("vol_regime")

    if breadth is not None:
        results["breadth_healthy"] = breadth >= 50.0
        computable.add("breadth_healthy")
    else:
        missing.append("breadth_pct")

    score, checks, reasons = _run_checks(
        _TREND_ORDER, results, _TREND_WEIGHTS, _TREND_LABELS, computable
    )
    note = _missing_reason("Market trend", missing)
    if note:
        reasons.append(note)
    return {
        "score": score,
        "verdict": _tier(score),
        "reasons": reasons,
        "checks": checks,
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Lens 4: index_performance
# ---------------------------------------------------------------------------

_INDEX_ORDER = ["rs_positive_short", "rs_positive_medium", "rs_positive_long"]
_INDEX_WEIGHTS = {
    "rs_positive_short": 0.3,
    "rs_positive_medium": 0.3,
    "rs_positive_long": 0.4,
}
_INDEX_LABELS = {
    "rs_positive_short": "micro-cap index RS vs benchmark positive over 21 sessions",
    "rs_positive_medium": "micro-cap index RS vs benchmark positive over 63 sessions",
    "rs_positive_long": "micro-cap index RS vs benchmark positive over 126 sessions",
}


def lens_index_performance(inputs: dict, cfg) -> dict:
    """The micro-cap INDEX's own relative strength vs the main benchmark
    (Phase 1's `MICROCAP_INDEX_TICKERS`, fetched by Phase 3, never here)
    over the existing `(21, 63, 126)` window tuple — never the symbol's own
    RS, which `lens_technicals` already covers.

    `inputs`: {"index_rs_21d": float|None, "index_rs_63d": float|None,
               "index_rs_126d": float|None} — percentage-point RS vs
               benchmark for each window."""
    missing: list[str] = []
    results: dict[str, bool] = {}
    computable: set[str] = set()
    for name, key in (
        ("rs_positive_short", "index_rs_21d"),
        ("rs_positive_medium", "index_rs_63d"),
        ("rs_positive_long", "index_rs_126d"),
    ):
        val = inputs.get(key)
        if val is not None:
            results[name] = val > 0
            computable.add(name)
        else:
            missing.append(key)

    score, checks, reasons = _run_checks(
        _INDEX_ORDER, results, _INDEX_WEIGHTS, _INDEX_LABELS, computable
    )
    note = _missing_reason("Index performance", missing)
    if note:
        reasons.append(note)
    return {
        "score": score,
        "verdict": _tier(score),
        "reasons": reasons,
        "checks": checks,
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Lens 5: stage
# ---------------------------------------------------------------------------

_STAGE_ORDER = ["stage_2", "stage_health_ok"]
_STAGE_WEIGHTS = {"stage_2": 0.5, "stage_health_ok": 0.5}
_STAGE_LABELS = {
    "stage_2": "Stage 2 (Advancing) — the go zone for a short-horizon entry",
    "stage_health_ok": "stage health score >= 50",
}


def lens_stage(inputs: dict, cfg) -> dict:
    """Stage 2 = go for the short horizon (plan §0.4), from `stage.py::
    classify_stage`/`classify_maturity` and `narrative/stage_health.py::
    stage_health` — no new computation.

    `inputs`: {"stage": int|None, "maturity_label": str|None,
               "stage_health_score": float|None}."""
    stage = inputs.get("stage")
    maturity_label = inputs.get("maturity_label")
    health = inputs.get("stage_health_score")
    missing: list[str] = []
    results: dict[str, bool] = {}
    computable: set[str] = set()

    if stage is not None:
        results["stage_2"] = stage == 2
        computable.add("stage_2")
    else:
        missing.append("stage")

    if health is not None:
        results["stage_health_ok"] = health >= 50.0
        computable.add("stage_health_ok")
    else:
        missing.append("stage_health_score")

    score, checks, reasons = _run_checks(
        _STAGE_ORDER, results, _STAGE_WEIGHTS, _STAGE_LABELS, computable
    )
    if maturity_label:
        reasons.append(f"Maturity: {maturity_label}.")
    note = _missing_reason("Stage", missing)
    if note:
        reasons.append(note)
    return {
        "score": score,
        "verdict": _tier(score),
        "reasons": reasons,
        "checks": checks,
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Lens 6: technicals
# ---------------------------------------------------------------------------

_TECH_ORDER = ["trend_strong", "momentum_strong", "volume_confirms", "rs_strong"]
_TECH_WEIGHTS = {n: 0.25 for n in _TECH_ORDER}
_TECH_LABELS = {
    "trend_strong": "trend component >= 60/100",
    "momentum_strong": "momentum component >= 60/100",
    "volume_confirms": "volume component >= 60/100",
    "rs_strong": "relative-strength component >= 60/100",
}
_TECH_KEYS = {
    "trend_strong": "trend",
    "momentum_strong": "momentum",
    "volume_confirms": "volume",
    "rs_strong": "relative_strength",
}


def lens_technicals(inputs: dict, cfg) -> dict:
    """Reuses `scoring/scorer.py::composite_score`'s own trend/momentum/
    volume/relative_strength components (already 0-100) rather than
    recomputing any indicator.

    `inputs`: {"trend": float|None, "momentum": float|None,
               "volume": float|None, "relative_strength": float|None}."""
    missing: list[str] = []
    results: dict[str, bool] = {}
    computable: set[str] = set()

    for name, key in _TECH_KEYS.items():
        val = inputs.get(key)
        if val is not None:
            results[name] = val >= 60.0
            computable.add(name)
        else:
            missing.append(key)

    score, checks, reasons = _run_checks(
        _TECH_ORDER, results, _TECH_WEIGHTS, _TECH_LABELS, computable
    )
    note = _missing_reason("Technicals", missing)
    if note:
        reasons.append(note)
    return {
        "score": score,
        "verdict": _tier(score),
        "reasons": reasons,
        "checks": checks,
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Lens 7: jhunjhunwala
# ---------------------------------------------------------------------------

_JJ_ORDER = ["durability_passed", "no_valuation_overreach", "pe_not_expensive"]
_JJ_WEIGHTS = {
    "durability_passed": 0.45,
    "no_valuation_overreach": 0.35,
    "pe_not_expensive": 0.20,
}
_JJ_LABELS = {
    "durability_passed": "multi-year quality-durability screen passes",
    "no_valuation_overreach": "no valuation flag (target doesn't imply a PE beyond own history)",
    "pe_not_expensive": f"today's PE sits below the {_PE_EXPENSIVE_PCTL:.0f}th percentile of its own history",
}


def lens_jhunjhunwala(inputs: dict, cfg) -> dict:
    """Conviction framing: multi-year durability
    (`compounder.py::quality_durability_score` result passed in) plus the
    same valuation-discipline idea `recoanalyzer/decision.py:131-186` uses
    for a target implying a PE beyond a stock's own trading history —
    reimplemented here rather than imported, to keep this module decoupled
    from `recoanalyzer`.

    `inputs`: {"quality": dict|None (quality_durability_score's return),
               "valuation_flag": str|None,
               "pe_percentile_own_history": {"percentile": float, ...}|None}."""
    quality = inputs.get("quality")
    valuation_flag = inputs.get("valuation_flag")
    pe_pctl = (inputs.get("pe_percentile_own_history") or {}).get("percentile")
    missing: list[str] = []
    results: dict[str, bool] = {}
    computable: set[str] = set()

    if quality is not None:
        results["durability_passed"] = bool(quality.get("passed"))
        computable.add("durability_passed")
    else:
        missing.append("quality_durability")

    # "no flag" is itself a known state (not missing data) — always computable.
    results["no_valuation_overreach"] = not bool(valuation_flag)
    computable.add("no_valuation_overreach")

    if pe_pctl is not None:
        results["pe_not_expensive"] = pe_pctl < _PE_EXPENSIVE_PCTL
        computable.add("pe_not_expensive")
    else:
        missing.append("pe_percentile_own_history")

    score, checks, reasons = _run_checks(
        _JJ_ORDER, results, _JJ_WEIGHTS, _JJ_LABELS, computable
    )
    reasons.append(
        "Conviction basis: multi-year record available."
        if quality is not None
        else "Conviction basis: single-period only — fewer than 3 years of "
        "annual financials, so durability could not be judged."
    )
    note = _missing_reason("Jhunjhunwala", missing)
    if note:
        reasons.append(note)
    return {
        "score": score,
        "verdict": _tier(score),
        "reasons": reasons,
        "checks": checks,
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Lens 8: buffett
# ---------------------------------------------------------------------------

_BUFFETT_ORDER = ["roe_high", "low_leverage", "cash_earnings", "margin_stable_or_rising"]
_BUFFETT_WEIGHTS = {
    "roe_high": 0.3,
    "low_leverage": 0.25,
    "cash_earnings": 0.25,
    "margin_stable_or_rising": 0.2,
}
_BUFFETT_LABELS = {
    "roe_high": f"ROE at/above {_BUFFETT_ROE_MIN * 100:.0f}%",
    "low_leverage": f"debt/equity at/below {_BUFFETT_MAX_DE_PCT:.0f}%",
    "cash_earnings": f"OCF/PAT at/above {_BUFFETT_OCF_PAT_MIN:.1f}x (profits are cash, not paper)",
    "margin_stable_or_rising": "net margin trend flat or rising",
}


def lens_buffett(inputs: dict, cfg) -> dict:
    """ROE, leverage, cash-quality-of-earnings, margin stability — the
    textbook Buffett quality checklist, from already-computed fields
    (`fund["roe"]`, `debt_to_equity_pct`, `derived.py::ocf_pat_ratio`,
    `derived.py::revenue_margin_trend`'s `margin_trend`).

    `inputs`: {"roe": float|None (fraction), "debt_to_equity_pct": float|None,
               "ocf_pat_ratio": float|None,
               "margin_trend": "rising"|"falling"|"flat"|"unknown"|None}."""
    roe_v = inputs.get("roe")
    de_pct = inputs.get("debt_to_equity_pct")
    ocf_pat = inputs.get("ocf_pat_ratio")
    margin_trend = inputs.get("margin_trend")
    missing: list[str] = []
    results: dict[str, bool] = {}
    computable: set[str] = set()

    if roe_v is not None:
        results["roe_high"] = roe_v >= _BUFFETT_ROE_MIN
        computable.add("roe_high")
    else:
        missing.append("roe")

    if de_pct is not None:
        results["low_leverage"] = de_pct <= _BUFFETT_MAX_DE_PCT
        computable.add("low_leverage")
    else:
        missing.append("debt_to_equity_pct")

    if ocf_pat is not None:
        results["cash_earnings"] = ocf_pat >= _BUFFETT_OCF_PAT_MIN
        computable.add("cash_earnings")
    else:
        missing.append("ocf_pat_ratio")

    if margin_trend not in (None, "unknown"):
        results["margin_stable_or_rising"] = margin_trend in ("flat", "rising")
        computable.add("margin_stable_or_rising")
    else:
        missing.append("margin_trend")

    score, checks, reasons = _run_checks(
        _BUFFETT_ORDER, results, _BUFFETT_WEIGHTS, _BUFFETT_LABELS, computable
    )
    note = _missing_reason("Buffett", missing)
    if note:
        reasons.append(note)
    return {
        "score": score,
        "verdict": _tier(score),
        "reasons": reasons,
        "checks": checks,
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Lens 9: kacholia
# ---------------------------------------------------------------------------

_KACHOLIA_ORDER = [
    "revenue_accelerating",
    "margin_improving",
    "earnings_beat",
    "institutional_interest_rising",
    "small_enough_to_hunt",
]
_KACHOLIA_WEIGHTS = {
    "revenue_accelerating": 0.25,
    "margin_improving": 0.2,
    "earnings_beat": 0.25,
    "institutional_interest_rising": 0.15,
    "small_enough_to_hunt": 0.15,
}
_KACHOLIA_LABELS = {
    "revenue_accelerating": "revenue trend rising",
    "margin_improving": "margin trend rising",
    "earnings_beat": "latest earnings surprise positive",
    "institutional_interest_rising": "institutional holding present and rising",
    "small_enough_to_hunt": "cap tier is micro or small — his hunting ground",
}


def lens_kacholia(inputs: dict, cfg) -> dict:
    """Revenue growth + acceleration, earnings surprise, rising
    institutional interest, and small enough to be his hunting ground.

    `inputs`: {"revenue_trend": str|None, "margin_trend": str|None,
               "earnings_surprise_pct": float|None,
               "institutional_holding_pct": float|None,
               "institutional_holding_rising": bool|None,
               "cap_tier": "micro"|"small"|"mid_or_larger"|None}."""
    revenue_trend = inputs.get("revenue_trend")
    margin_trend = inputs.get("margin_trend")
    surprise_pct = inputs.get("earnings_surprise_pct")
    inst_pct = inputs.get("institutional_holding_pct")
    inst_rising = inputs.get("institutional_holding_rising")
    cap_tier = inputs.get("cap_tier")
    missing: list[str] = []
    results: dict[str, bool] = {}
    computable: set[str] = set()

    if revenue_trend not in (None, "unknown"):
        results["revenue_accelerating"] = revenue_trend == "rising"
        computable.add("revenue_accelerating")
    else:
        missing.append("revenue_trend")

    if margin_trend not in (None, "unknown"):
        results["margin_improving"] = margin_trend == "rising"
        computable.add("margin_improving")
    else:
        missing.append("margin_trend")

    if surprise_pct is not None:
        results["earnings_beat"] = surprise_pct > 0
        computable.add("earnings_beat")
    else:
        missing.append("earnings_surprise_pct")

    if inst_rising is not None:
        results["institutional_interest_rising"] = bool(inst_rising)
        computable.add("institutional_interest_rising")
    else:
        missing.append("institutional_holding_rising")

    if cap_tier is not None:
        results["small_enough_to_hunt"] = cap_tier in ("micro", "small")
        computable.add("small_enough_to_hunt")
    else:
        missing.append("cap_tier")

    score, checks, reasons = _run_checks(
        _KACHOLIA_ORDER, results, _KACHOLIA_WEIGHTS, _KACHOLIA_LABELS, computable
    )
    note = _missing_reason("Kacholia", missing)
    if note:
        reasons.append(note)
    return {
        "score": score,
        "verdict": _tier(score),
        "reasons": reasons,
        "checks": checks,
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Lens 10: bakshi (the deep one)
# ---------------------------------------------------------------------------

_BAKSHI_ORDER = [
    "no_pledge_veto",
    "interest_coverage_ok",
    "net_debt_not_rising",
    "earnings_quality_ok",
    "peg_reasonable",
    "pe_not_stretched",
    "roce_sustained",
]
_BAKSHI_WEIGHTS = {
    "no_pledge_veto": 0.35,
    "interest_coverage_ok": 0.15,
    "net_debt_not_rising": 0.15,
    "earnings_quality_ok": 0.15,
    "peg_reasonable": 0.10,
    "pe_not_stretched": 0.05,
    "roce_sustained": 0.05,
}
_BAKSHI_LABELS = {
    "no_pledge_veto": "no promoter pledge veto triggered",
    "interest_coverage_ok": f"interest coverage at/above {_BAKSHI_INTEREST_COVERAGE_MIN:.0f}x",
    "net_debt_not_rising": "net debt trend not rising",
    "earnings_quality_ok": f"OCF/PAT at/above {_BAKSHI_OCF_PAT_MIN:.1f}x (earnings quality)",
    "peg_reasonable": f"PEG at/below {_BAKSHI_PEG_MAX:.1f} (quality at a reasonable price)",
    "pe_not_stretched": f"today's PE below the {_PE_EXPENSIVE_PCTL:.0f}th percentile of its own history",
    "roce_sustained": f"ROCE at/above {_ROCE_MIN * 100:.0f}% and sustained across years",
}


def lens_bakshi(inputs: dict, cfg) -> dict:
    """The deep lens (plan 12 Phase 2 explicitly asks for extra depth
    here). Two sub-blocks, both surfaced in `reasons`:

      torpedo avoidance (his dominant public theme) — pledge veto (a
        triggered veto forces this lens's verdict to AVOID no matter what
        the rest of the checks say), interest coverage, net-debt
        direction, earnings-quality (OCF/PAT);
      quality at a reasonable price (QARP) — PEG, PE vs. own history,
        sustained ROCE.

    `inputs`: {"shareholding_row": dict|None — the raw `load_shareholding()`
               row for this symbol, or None if `shareholding.csv` doesn't
               cover it / doesn't exist at all. Used only to tell "checked,
               no pledge" apart from "never checked" — never inferred from
               `pledge_veto_reason` alone, since an absent file and a clean
               pledge reading both leave that at None.
               "pledge_veto_reason": str|None — `shareholding.py::
               pledge_veto()`'s own return value, computed by the caller
               (Phase 3), never recomputed here.
               "interest_coverage": float|None, "net_debt_trend": str|None,
               "ocf_pat_ratio": float|None, "peg_ratio": float|None,
               "pe_percentile_own_history": dict|None, "roce": float|None,
               "roce_sustained": bool|None}.

    When `shareholding_row` is None, `missing` carries
    `"promoter_pledge_data"` and `reasons` carries the exact string
    "Bakshi lens partially blind: no shareholding.csv" — never a silent
    pass on the torpedo-avoidance check that matters most to this lens."""
    row = inputs.get("shareholding_row")
    pledge_reason = inputs.get("pledge_veto_reason")
    interest_cov = inputs.get("interest_coverage")
    net_debt_trend = inputs.get("net_debt_trend")
    ocf_pat = inputs.get("ocf_pat_ratio")
    peg = inputs.get("peg_ratio")
    pe_pctl = (inputs.get("pe_percentile_own_history") or {}).get("percentile")
    roce_v = inputs.get("roce")
    roce_sustained = inputs.get("roce_sustained")

    missing: list[str] = []
    results: dict[str, bool] = {}
    computable: set[str] = set()

    if row is not None:
        results["no_pledge_veto"] = pledge_reason is None
        computable.add("no_pledge_veto")
    else:
        missing.append("promoter_pledge_data")

    if interest_cov is not None:
        results["interest_coverage_ok"] = interest_cov >= _BAKSHI_INTEREST_COVERAGE_MIN
        computable.add("interest_coverage_ok")
    else:
        missing.append("interest_coverage")

    if net_debt_trend not in (None, "unknown"):
        results["net_debt_not_rising"] = net_debt_trend != "rising"
        computable.add("net_debt_not_rising")
    else:
        missing.append("net_debt_trend")

    if ocf_pat is not None:
        results["earnings_quality_ok"] = ocf_pat >= _BAKSHI_OCF_PAT_MIN
        computable.add("earnings_quality_ok")
    else:
        missing.append("ocf_pat_ratio")

    if peg is not None:
        results["peg_reasonable"] = peg <= _BAKSHI_PEG_MAX
        computable.add("peg_reasonable")
    else:
        missing.append("peg_ratio")

    if pe_pctl is not None:
        results["pe_not_stretched"] = pe_pctl < _PE_EXPENSIVE_PCTL
        computable.add("pe_not_stretched")
    else:
        missing.append("pe_percentile_own_history")

    if roce_v is not None and roce_sustained is not None:
        results["roce_sustained"] = roce_v >= _ROCE_MIN and bool(roce_sustained)
        computable.add("roce_sustained")
    elif roce_v is None:
        missing.append("roce")
    else:
        missing.append("roce_sustained")

    score, checks, reasons = _run_checks(
        _BAKSHI_ORDER, results, _BAKSHI_WEIGHTS, _BAKSHI_LABELS, computable
    )

    if row is None:
        reasons.insert(0, "Bakshi lens partially blind: no shareholding.csv")
    other_missing = [m for m in missing if m != "promoter_pledge_data"]
    note = _missing_reason("Bakshi", other_missing)
    if note:
        reasons.append(note)

    if pledge_reason:
        # Torpedo-avoidance veto wins over everything else, including its
        # own QARP checks — copying resolve_call's "no score can override
        # this" precedent (decision.py:405-410) at the lens level.
        return {
            "score": 5.0,
            "verdict": "AVOID",
            "reasons": [f"Torpedo-avoidance veto: {pledge_reason}"] + reasons,
            "checks": checks,
            "missing": missing,
        }

    return {
        "score": score,
        "verdict": _tier(score),
        "reasons": reasons,
        "checks": checks,
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Lens 11: greenblatt (Magic-Formula proxy — no EV/EBIT data, plan §0.3)
# ---------------------------------------------------------------------------

_GB_ORDER = ["roce_strong", "earnings_yield_attractive"]
_GB_WEIGHTS = {"roce_strong": 0.5, "earnings_yield_attractive": 0.5}
_GB_LABELS = {
    "roce_strong": f"ROCE at/above {_ROCE_MIN * 100:.0f}%",
    "earnings_yield_attractive": f"PE at/below {_GREENBLATT_PE_MAX:.0f}x (1/PE earnings-yield proxy)",
}


def lens_greenblatt(inputs: dict, cfg) -> dict:
    """Magic-Formula PROXY: ranks by `derived.py::roce` and the `1/PE`
    earnings-yield proxy in place of the textbook EBIT/EV, because this
    provider fetches no enterprise-value field at all (plan §0.3). Every
    verdict and reason says so explicitly — never presented as the real
    Magic Formula. The actual cross-sectional RANK (this lens only scores
    one symbol at a time) is Phase 3's job.

    `inputs`: {"roce": float|None, "pe": float|None}."""
    roce_v = inputs.get("roce")
    pe = inputs.get("pe")
    missing: list[str] = []
    results: dict[str, bool] = {}
    computable: set[str] = set()

    if roce_v is not None:
        results["roce_strong"] = roce_v >= _ROCE_MIN
        computable.add("roce_strong")
    else:
        missing.append("roce")

    if pe is not None and pe > 0:
        results["earnings_yield_attractive"] = pe <= _GREENBLATT_PE_MAX
        computable.add("earnings_yield_attractive")
    else:
        missing.append("pe")

    score, checks, reasons = _run_checks(
        _GB_ORDER, results, _GB_WEIGHTS, _GB_LABELS, computable
    )
    reasons.append(
        "Magic-Formula proxy (no EV/EBIT data): ranks ROCE and the 1/PE "
        "earnings-yield proxy in place of the textbook EBIT/EV."
    )
    note = _missing_reason("Greenblatt", missing)
    if note:
        reasons.append(note)
    verdict = f"{_tier(score)} — proxy (no EV/EBIT data)."
    return {
        "score": score,
        "verdict": verdict,
        "reasons": reasons,
        "checks": checks,
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Lens 12: cassel (requires cap tier == micro)
# ---------------------------------------------------------------------------

_CASSEL_ORDER = ["promoter_holding_ok", "revenue_trend_up"]
_CASSEL_WEIGHTS = {"promoter_holding_ok": 0.4, "revenue_trend_up": 0.6}
_CASSEL_LABELS = {
    "promoter_holding_ok": f"promoter holding at/above {_CASSEL_PROMOTER_MIN_PCT:.0f}% (skin in the game)",
    "revenue_trend_up": "multi-year revenue trend rising",
}


def lens_cassel(inputs: dict, cfg) -> dict:
    """Requires cap tier == micro — Cassel's edge is specifically in names
    this small, so the lens does not degrade to a generic small/mid score;
    it declines to score at all outside the Microcap 250. When it does
    apply, it explicitly frames low ADTV as acceptable ONLY for the long
    book (sized down, never avoided) — the same illiquidity-as-edge idea
    `lens_liquidity` encodes for `hclass == "long"`.

    `inputs`: {"cap_tier": "micro"|"small"|"mid_or_larger"|None,
               "promoter_pct": float|None,
               "revenue_trend_multi_year": "rising"|"falling"|"flat"|"unknown"|None,
               "adtv_crore": float|None (informational only, not scored here)}."""
    cap_tier = inputs.get("cap_tier")
    if cap_tier is None:
        return {
            "score": None,
            "verdict": "NO DATA",
            "reasons": [
                "Cap tier unknown — Cassel's lens cannot even check whether "
                "it applies."
            ],
            "checks": [],
            "missing": ["cap_tier"],
        }
    if cap_tier != "micro":
        return {
            "score": None,
            "verdict": "N/A",
            "reasons": [
                f"Cassel lens requires cap tier == micro; this symbol is "
                f"tier '{cap_tier}' — not applicable."
            ],
            "checks": [],
            "missing": [],
        }

    promoter_pct = inputs.get("promoter_pct")
    revenue_trend = inputs.get("revenue_trend_multi_year")
    adtv = inputs.get("adtv_crore")
    missing: list[str] = []
    results: dict[str, bool] = {}
    computable: set[str] = set()

    if promoter_pct is not None:
        results["promoter_holding_ok"] = promoter_pct >= _CASSEL_PROMOTER_MIN_PCT
        computable.add("promoter_holding_ok")
    else:
        missing.append("promoter_pct")

    if revenue_trend not in (None, "unknown"):
        results["revenue_trend_up"] = revenue_trend == "rising"
        computable.add("revenue_trend_up")
    else:
        missing.append("revenue_trend_multi_year")

    score, checks, reasons = _run_checks(
        _CASSEL_ORDER, results, _CASSEL_WEIGHTS, _CASSEL_LABELS, computable
    )
    reasons.append(
        "Low ADTV is acceptable for the long book only — Cassel's "
        "illiquidity-as-edge framing, sized down rather than avoided."
        + (f" (ADTV Rs {adtv:.2f} Cr/day)" if adtv is not None else "")
    )
    note = _missing_reason("Cassel", missing)
    if note:
        reasons.append(note)
    return {
        "score": score,
        "verdict": _tier(score),
        "reasons": reasons,
        "checks": checks,
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Composites
# ---------------------------------------------------------------------------

_SHORT_LENSES = ("market_trend", "stage", "technicals", "index_performance", "liquidity")
_LONG_LENSES = (
    "jhunjhunwala",
    "buffett",
    "kacholia",
    "bakshi",
    "greenblatt",
    "cassel",
    "capital",
    "liquidity",
)


def _redistribute(
    weights: dict[str, float], present: dict[str, float | None]
) -> tuple[float, dict[str, float]]:
    """Weighted mean over only the lenses that actually produced a score,
    with the missing ones' weight spread proportionally across the rest —
    copies `recoanalyzer/decision.py::_redistribute`'s honesty rule
    (`:114`: missing components lose their vote, NEVER a neutral-50 fill).
    Reimplemented locally (not imported) to keep this module decoupled
    from `recoanalyzer`, and extended to also return the normalized
    weights actually used, so a caller (or a test) can see the proportional
    re-spread rather than just its effect on the mean."""
    live = {k: v for k, v in present.items() if v is not None}
    if not live:
        return 0.0, {}
    total_w = sum(weights[k] for k in live)
    if total_w <= 0:
        return 0.0, {}
    used = {k: weights[k] / total_w for k in live}
    mean = sum(live[k] * used[k] for k in live)
    return mean, used


def short_term_composite(
    lens_results: dict[str, dict], cfg
) -> tuple[float, list[str], dict[str, float]]:
    """(score, reasons, weights_used) for the trader's axis: market_trend,
    stage, technicals, index_performance, liquidity. Weights come from
    `cfg.microcap.short_weights`. `score` is rescaled through
    `honest_scale` so a display value never reads as a false-certain 0 or
    100 (`core/utils.py:9`)."""
    weights = {k: float(v) for k, v in cfg.microcap.short_weights.as_dict().items()}
    present = {name: (lens_results.get(name) or {}).get("score") for name in _SHORT_LENSES}
    mean, weights_used = _redistribute(weights, present)
    score = round(_rescale(mean / 100.0), 1)
    missing = [n for n in _SHORT_LENSES if present.get(n) is None]
    reasons = [
        f"Short-term composite drew on {len(weights_used)}/{len(_SHORT_LENSES)} lenses"
        + (f"; missing: {', '.join(missing)}." if missing else ".")
    ]
    for name in _SHORT_LENSES:
        res = lens_results.get(name)
        if res and res.get("score") is not None:
            reasons.append(f"{name}: {res.get('verdict')}.")
    return score, reasons, weights_used


def long_term_composite(
    lens_results: dict[str, dict], cfg
) -> tuple[float, list[str], dict[str, float]]:
    """(score, reasons, weights_used) for the investor's axis: the six
    persona lenses plus capital and liquidity (sign-flipped long-book
    framing — see `lens_liquidity`). Weights come from
    `cfg.microcap.long_weights`."""
    weights = {k: float(v) for k, v in cfg.microcap.long_weights.as_dict().items()}
    present = {name: (lens_results.get(name) or {}).get("score") for name in _LONG_LENSES}
    mean, weights_used = _redistribute(weights, present)
    score = round(_rescale(mean / 100.0), 1)
    missing = [n for n in _LONG_LENSES if present.get(n) is None]
    reasons = [
        f"Long-term composite drew on {len(weights_used)}/{len(_LONG_LENSES)} lenses"
        + (f"; missing: {', '.join(missing)}." if missing else ".")
    ]
    for name in _LONG_LENSES:
        res = lens_results.get(name)
        if res and res.get("score") is not None:
            reasons.append(f"{name}: {res.get('verdict')}.")
    return score, reasons, weights_used


# ---------------------------------------------------------------------------
# Verdict ladder
# ---------------------------------------------------------------------------

_CALL_STRONG_SHORT = 70.0
_CALL_STRONG_LONG = 60.0
_CALL_LONG_CONVICTION = 70.0
_CALL_WEAK_SHORT = 50.0
_CALL_WATCH_LONG = 60.0


def resolve_microcap_call(
    short_score: float | None, long_score: float | None, vetoes: list[str], cfg
) -> dict:
    """The ordered, first-match-wins micro-cap call matrix — copies
    `recoanalyzer/decision.py::resolve_call`'s shape (`:363-509`): a flat
    if/elif ladder with declared precedence, closing with an assert,
    deliberately NOT a dict dispatch or a second scoring blend, so the
    reason for any call is a single readable branch.

    `vetoes` is a plain list of strings (same loosely-typed convention as
    `decision.py`'s own `vetoes` param), matched by substring so Phase 3
    can assemble it from whatever already-computed veto text it has: a
    promoter-pledge veto string containing "pledge", an untradeable-
    liquidity veto for the short book containing "untradeable", and a
    cap-tier-unknown note containing "cap tier unknown". The first two
    block outright (AVOID); the third is surfaced as a caveat on whatever
    call the score ladder produces, per the plan's "cap-sensitive lenses
    get skipped and that fact stated, not hidden" — it does not itself
    block a call, since a cap-tier-agnostic lens (e.g. market_trend) may
    still have plenty to say.

    Verbs are a subset of `CALL_ORDER` (imported read-only from
    `recoanalyzer.decision` — that module is itself pure, so this is not an
    engine/provider import) — no new verb is minted here.

    Output: {call, call_headline, call_reason, short_score, long_score,
    horizon_agreement}."""
    vetoes = list(vetoes or [])
    pledge_vetoes = [v for v in vetoes if "pledge" in v.lower()]
    liquidity_vetoes = [v for v in vetoes if "untradeable" in v.lower()]
    cap_unknown_vetoes = [v for v in vetoes if "cap tier unknown" in v.lower()]

    short_ok = short_score is not None
    long_ok = long_score is not None
    horizon_agreement = None
    if short_ok and long_ok:
        short_strong = short_score >= _CALL_STRONG_SHORT
        long_strong = long_score >= _CALL_STRONG_LONG
        short_weak = short_score < _CALL_WEAK_SHORT
        long_weak = long_score < _CALL_WEAK_SHORT
        if short_strong and long_strong:
            horizon_agreement = "agree"
        elif short_weak and long_weak:
            horizon_agreement = "agree"
        else:
            horizon_agreement = "disagree"

    out = {
        "call": "",
        "call_headline": "",
        "call_reason": "",
        "short_score": short_score,
        "long_score": long_score,
        "horizon_agreement": horizon_agreement,
    }

    if pledge_vetoes:
        out["call"] = "AVOID"
        out["call_reason"] = (
            f"Promoter pledge risk blocks any call: {'; '.join(pledge_vetoes)}."
        )
        out["call_headline"] = "Promoter pledge risk rules this out."
    elif liquidity_vetoes:
        out["call"] = "AVOID"
        out["call_reason"] = (
            f"Too illiquid to trade on the short book: {'; '.join(liquidity_vetoes)}."
        )
        out["call_headline"] = "Too illiquid to trade safely."
    elif not short_ok and not long_ok:
        out["call"] = "SKIP"
        out["call_reason"] = "Neither horizon could be scored — too little data to call."
        out["call_headline"] = "Not enough data to call."
    elif long_ok and long_score >= _CALL_LONG_CONVICTION and (
        not short_ok or short_score < _CALL_WEAK_SHORT
    ):
        out["call"] = "BUY IN PARTS"
        out["call_reason"] = (
            f"Long-horizon lenses are strong (score {long_score:.0f}/100) but the "
            f"short-term picture is weak or unscored — build the position "
            f"gradually rather than all at once."
        )
        out["call_headline"] = "Strong long-term case, awkward near-term picture."
    elif (
        short_ok
        and short_score >= _CALL_STRONG_SHORT
        and long_ok
        and long_score >= _CALL_STRONG_LONG
    ):
        out["call"] = "BUY NOW"
        out["call_reason"] = (
            f"Both horizons agree: short-term score {short_score:.0f}/100, "
            f"long-term score {long_score:.0f}/100."
        )
        out["call_headline"] = "Both horizons agree — this looks buyable now."
    elif short_ok and short_score >= _CALL_STRONG_SHORT:
        out["call"] = "WATCH"
        out["call_reason"] = (
            f"Short-term score is strong ({short_score:.0f}/100) but the "
            f"long-term case isn't established yet — worth watching, not "
            f"committing the core book."
        )
        out["call_headline"] = "Short-term looks good, long-term case unproven."
    elif long_ok and long_score >= _CALL_WATCH_LONG:
        out["call"] = "WATCH"
        out["call_reason"] = (
            f"Long-term case is reasonable ({long_score:.0f}/100) but today's "
            f"price action doesn't confirm it yet."
        )
        out["call_headline"] = "Reasonable business, no confirmation yet."
    else:
        out["call"] = "SKIP"
        short_txt = f"{short_score:.0f}" if short_ok else "n/a"
        long_txt = f"{long_score:.0f}" if long_ok else "n/a"
        out["call_reason"] = (
            f"Neither horizon makes a clear case (short {short_txt}, long "
            f"{long_txt}) — nothing to act on."
        )
        out["call_headline"] = "Neither horizon makes a clear case."

    assert out["call_headline"], f"no call_headline for {out['call']}"
    assert out["call"] in CALL_ORDER, f"{out['call']} not in CALL_ORDER"
    if cap_unknown_vetoes and out["call"] != "AVOID":
        out["call_reason"] += (
            f" Cap tier is unknown for at least one input, so cap-sensitive "
            f"lenses (Cassel, the market-cap fallback tier check) were "
            f"skipped rather than guessed: {'; '.join(cap_unknown_vetoes)}."
        )
    return out
