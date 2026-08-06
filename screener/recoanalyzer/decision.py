"""Recommendation decision layer: the conviction/timing split and the single
retail-language `call` (specs/recommendation-analyzer-revamp.md).

Why this module exists. The analyzer's `overall` score answers two different
questions at once and therefore answers neither well: 45% of its weight is
price action (technical/momentum/volume/RS) and 23% is business quality
(fundamentals/earnings). A long-term investor reading it cannot see whether
the BUSINESS is worth owning; a retail reader cannot see whether TODAY is the
day to act. Worse, the two labels derived from it — `health` (7 values) and
`verdict` (8 values) — routinely disagree ("Improved" + "Wait for Pullback").

So the same already-computed components are regrouped onto two axes:

  conviction — should this be OWNED at all, at the horizon the call implies.
               Deliberately slow: multi-year durability, cash quality of
               earnings, leverage trend, valuation discipline, liquidity.
  timing     — should you act TODAY, at THIS price. Deliberately fast:
               trend, momentum, volume, relative strength, buy-zone
               proximity, regime fit.

...and resolved into one verb by an ordered, first-match-wins matrix. The
horizon decides which axis leads (`long_weights` / `short_weights`), which is
what stops a multi-year holding being downgraded for the crime of having gone
up — see `_blocking_vetoes`.

Everything here is a PURE function of its arguments plus config: no provider,
no file I/O, no clock, no mutation of the `Config` passed in. That is what
makes the call reproducible and unit-testable without a market data stub.
Nothing in here imports `engine.py` (would be a cycle).

NOT CALIBRATED. Every weight and threshold is a declared prior read from
`reco_analyzer.decision`, never validated on a holdout — `decision.calibrated`
is `false` and callers must propagate that as `call_calibrated`.
"""

from __future__ import annotations

from ..core.utils import clamp as _clamp

# Ordered most- to least-urgent for a reader scanning top to bottom. The UI
# groups by this order; `HOLD` and everything after it is low-urgency and may
# be collapsed to a count.
CALL_ORDER = [
    "SELL",
    "BOOK PARTIAL",
    "BUY NOW",
    "BUY IN PARTS",
    "REVIEW",
    "WAIT",
    "HOLD",
    "WATCH",
    "BOOKED",
    "AVOID",
    "SKIP",
]

BUY_SIDE_CALLS = ("BUY NOW", "BUY IN PARTS")

# monitor.py's position verdicts -> this module's call vocabulary. `monitor`
# owns the exit rulebook for the whole platform (plan 11 steps 25/26 split it
# into "trading" and "core" books); this is a relabelling of its output for a
# retail reader, never a second opinion on it.
_POSITION_VERDICT_CALLS = {
    "EXIT": "SELL",
    "BOOK": "BOOK PARTIAL",
    "BOOK HALF": "BOOK PARTIAL",
    "REDUCE": "BOOK PARTIAL",
    "HOLD": "HOLD",
    "WARN": "HOLD",
    "MOVE STOP TO ENTRY": "HOLD",
}

# Risk vetoes that describe a fast move having gone too far, rather than
# something being wrong with the business. For a multi-year holding these are
# not reasons to avoid: `strategies/compounder.py` already skips
# `filters/risk.py::risk_vetoes` wholesale for exactly this reason ("a
# multi-year compounder can look extended or overbought by momentum standards
# for years at a stretch without that being the red flag it would be for a
# swing trade"). Matched as substrings against the veto text those functions
# emit.
_MOMENTUM_ONLY_VETO_MARKERS = ("extended", "parabolic", "rsi", "gap")


def _decision_cfg(cfg):
    return cfg.reco_analyzer.decision


def horizon_class(rec_type: str, effective_horizon_days: int | None, cfg) -> str:
    """"long" when the call's own stated horizon reaches
    `decision.long_horizon_days`, or when the call TYPE is inherently a
    long-horizon one ("accumulate"/"long term") regardless of any stated
    timeframe. "short" otherwise.

    The type check is not redundant with the day count: an "accumulate" call
    with no stated horizon falls back to `max_age_days["accumulate"]` (120
    days), which would classify as "short" and hand the decision to momentum —
    the opposite of what "accumulate" means."""
    d = _decision_cfg(cfg)
    if str(rec_type) in ("accumulate", "long term"):
        return "long"
    if effective_horizon_days is not None and effective_horizon_days >= int(
        d.long_horizon_days
    ):
        return "long"
    return "short"


def _horizon_weights(hclass: str, cfg) -> tuple[float, float]:
    d = _decision_cfg(cfg)
    w = d.long_weights if hclass == "long" else d.short_weights
    return float(w.conviction), float(w.timing)


def _redistribute(weights: dict[str, float], present: dict[str, float]) -> float:
    """Weighted mean over only the components we actually measured, with the
    missing ones' weight spread proportionally across the rest.

    This is the honesty mechanism: filling an absent component with a neutral
    50 would let a name with no multi-year record score identically to a
    verified compounder. Redistributing instead means an absent component
    neither helps nor hurts — it just stops having a vote."""
    live = {k: v for k, v in present.items() if v is not None}
    if not live:
        return 0.0
    total_w = sum(weights[k] for k in live)
    if total_w <= 0:
        return 0.0
    return sum(live[k] * weights[k] for k in live) / total_w


def valuation_discipline_score(valuation: dict | None, cfg) -> float | None:
    """0-100: how defensible today's price and the call's TARGET are, on the
    stock's own history and its growth rate. Higher = more disciplined.

    Returns None when the provider gave us nothing to judge valuation with, so
    the caller redistributes its weight rather than asserting a neutral 50.

    The heaviest single penalty is `valuation_flag` — the target implying a
    multiple above this stock's own ~90th-percentile historical PE proxy. That
    is the "what does your target actually assume, and has this name ever
    traded there" check, and it belongs on the conviction axis: paying beyond
    any multiple a business has ever commanded is a valuation error, not a
    timing one."""
    if not valuation:
        return None
    peg = valuation.get("peg")
    pe_sector = valuation.get("pe_vs_sector") or {}
    own = valuation.get("pe_percentile_own_history") or {}
    pctl = own.get("percentile")
    flag = valuation.get("valuation_flag")
    if peg is None and not pe_sector and pctl is None and not flag:
        return None

    score = 50.0
    if peg is not None:
        if peg <= 1.0:
            score += 20
        elif peg <= 1.5:
            score += 10
        elif peg <= 2.0:
            score += 0
        elif peg <= 3.0:
            score -= 10
        else:
            score -= 20
    vs_sector = pe_sector.get("vs_sector_pct")
    if vs_sector is not None:
        if vs_sector <= -20:
            score += 15
        elif vs_sector < 0:
            score += 8
        elif vs_sector <= 25:
            score -= 5
        else:
            score -= 15
    if pctl is not None:
        if pctl < 30:
            score += 15
        elif pctl < 60:
            score += 5
        elif pctl < 85:
            score -= 5
        else:
            score -= 15
    if flag:
        score -= 25
    return round(_clamp(score), 1)


def cash_quality_score(ocf_pat_ratio: float | None, cfg) -> float | None:
    """0-100 from operating cash flow / profit-after-tax, anchored on the
    configured floor: at `compounders.ocf_pat_min` the reading is exactly
    neutral, above it profits are converting to cash, below it they aren't.
    None when the ratio is unavailable (redistributed, not defaulted)."""
    if ocf_pat_ratio is None:
        return None
    fc = cfg.get("compounders")
    floor = float(fc.ocf_pat_min) if fc else 0.7
    return round(_clamp(50 + (ocf_pat_ratio - floor) * 100), 1)


def conviction_score(
    quality: dict | None,
    durability: float | None,
    f_score: float | None,
    e_score: float | None,
    valuation: dict | None,
    ocf_pat_ratio: float | None,
    liq_score: float | None,
    cfg,
) -> tuple[float, str, list[str]]:
    """(score 0-100, basis, reasons) — "is this worth owning at all".

    `basis` is `"multi-year"` only when `quality` is non-None, i.e. when
    `quality_durability_score` actually had >= 3 years of annual financials to
    work with. Otherwise `"single-period"`: the durability component had no
    vote and its weight went to the others. This distinction is the whole
    point — an unverifiable name must not read like a verified one."""
    d = _decision_cfg(cfg)
    weights = {k: float(v) for k, v in d.conviction_weights.as_dict().items()}
    val_score = valuation_discipline_score(valuation, cfg)
    cash_score = cash_quality_score(ocf_pat_ratio, cfg)
    present = {
        "durability": durability if quality is not None else None,
        "fundamentals": f_score,
        "valuation": val_score,
        "earnings": e_score,
        "cash_quality": cash_score,
        "liquidity": liq_score,
    }
    score = _redistribute(weights, present)
    basis = "multi-year" if quality is not None else "single-period"

    reasons: list[str] = []
    if quality is not None:
        passed = "clears" if quality.get("passed") else "fails"
        reasons.append(
            f"Multi-year record {passed} the durability bar "
            f"(durability {durability:.0f}/100): "
            + "; ".join(quality.get("reasons", [])[:3])
        )
    else:
        reasons.append(
            "No multi-year record available — fewer than 3 years of annual "
            "financials from this provider, so durability could not be judged "
            "at all and its weight went to the other components. This call is "
            "graded on a single period only."
        )
    if f_score is not None:
        reasons.append(f"Business quality scores {f_score:.0f}/100 on current fundamentals.")
    if val_score is not None:
        bits = []
        if (valuation or {}).get("peg") is not None:
            bits.append(f"PEG {valuation['peg']:.2f}")
        own = (valuation or {}).get("pe_percentile_own_history") or {}
        if own.get("percentile") is not None:
            bits.append(
                f"today's PE sits at the {own['percentile']:.0f}th percentile of its "
                f"own history (proxy over {own.get('n', 0)} sessions)"
            )
        sec = (valuation or {}).get("pe_vs_sector") or {}
        if sec.get("vs_sector_pct") is not None:
            bits.append(
                f"{sec['vs_sector_pct']:+.0f}% vs the sector median PE "
                f"across {sec.get('n_peers', 0)} peers"
            )
        reasons.append(
            f"Valuation discipline {val_score:.0f}/100"
            + (f" — {', '.join(bits)}." if bits else ".")
        )
        if (valuation or {}).get("valuation_flag"):
            reasons.append(f"Valuation warning: {valuation['valuation_flag']}.")
    else:
        reasons.append(
            "Valuation could not be assessed — no usable PE, EPS or peer data, "
            "so it had no vote in this score."
        )
    if cash_score is not None:
        reasons.append(
            f"Profits are converting to cash at {ocf_pat_ratio:.2f}x "
            f"(operating cash flow / profit after tax)."
        )
    return round(_clamp(score), 1), basis, reasons


def timing_score(
    t_score: float,
    m_score: float,
    v_score: float,
    rs_score: float,
    in_zone: bool,
    dist_from_zone_pct: float,
    compat: float,
    cfg,
) -> tuple[float, list[str]]:
    """(score 0-100, reasons) — "should you act today, at this price".

    Every input is already computed by the engine for the `overall` score;
    this only reweights them so price-timing stands alone instead of being
    averaged into a business judgement."""
    d = _decision_cfg(cfg)
    weights = {k: float(v) for k, v in d.timing_weights.as_dict().items()}
    if in_zone:
        zone = 100.0
        zone_reason = "Price is inside the original buy zone."
    elif dist_from_zone_pct < 0:
        zone = _clamp(85 - abs(dist_from_zone_pct) * 2)
        zone_reason = (
            f"Price is {abs(dist_from_zone_pct):.1f}% BELOW the buy zone — cheaper "
            f"than the call assumed, which is either an opportunity or a warning."
        )
    else:
        zone = _clamp(70 - dist_from_zone_pct * 5)
        zone_reason = (
            f"Price is {dist_from_zone_pct:.1f}% ABOVE the buy zone — entering here "
            f"means paying up versus the original level."
        )
    present = {
        "technical": t_score,
        "momentum": m_score,
        "relative_strength": rs_score,
        "buy_zone": zone,
        "volume": v_score,
        "market_compatibility": compat,
    }
    score = _redistribute(weights, present)
    reasons = [
        zone_reason,
        f"Chart trend scores {t_score:.0f}/100 and recent strength {m_score:.0f}/100.",
        f"Fit with the current market regime is {compat:.0f}/100.",
    ]
    return round(_clamp(score), 1), reasons


def map_position_verdict(monitor_verdict: str) -> str:
    """monitor.py's verdict -> a call. Unknown verdicts fall back to HOLD:
    for something already owned, the safe default is "do nothing", never a
    fabricated buy or sell."""
    return _POSITION_VERDICT_CALLS.get(str(monitor_verdict).upper(), "HOLD")


def _blocking_vetoes(vetoes: list[str], hclass: str) -> tuple[list[str], list[str]]:
    """(blocking, waived) — splits risk vetoes into those that should stop a
    call and those that only describe a fast move.

    For `hclass == "long"` the momentum-only vetoes are WAIVED, not silently
    dropped: they are returned separately so the reason string can still
    report them as context. This is the operational core of the long-horizon
    lens — a holding meant to be owned for years must not be rejected because
    momentum standards call it "extended"."""
    if hclass != "long":
        return list(vetoes), []
    blocking, waived = [], []
    for v in vetoes:
        low = str(v).lower()
        if any(marker in low for marker in _MOMENTUM_ONLY_VETO_MARKERS):
            waived.append(v)
        else:
            blocking.append(v)
    return blocking, waived


def resolve_call(
    *,
    conviction: float,
    timing: float,
    hclass: str,
    cfg,
    conviction_veto: str | None = None,
    position_call: tuple[str, str] | None = None,
    health: str = "Neutral",
    expired: bool = False,
    vetoes: list[str] | None = None,
    in_zone: bool = False,
    zone_hi: float | None = None,
    gain_pct: float = 0.0,
) -> dict:
    """The ordered, first-match-wins call matrix. Returns
    {call, call_reason, decision_score, wait_for_price, waived_vetoes}.

    Written as a flat if/elif ladder with declared precedence, matching the
    `health` ladder in engine.py — deliberately NOT a dict dispatch or a
    second scoring blend, so the reason for any call is a single readable
    branch."""
    d = _decision_cfg(cfg)
    w_conv, w_time = _horizon_weights(hclass, cfg)
    decision_score = round(w_conv * conviction + w_time * timing, 1)
    blocking, waived = _blocking_vetoes(list(vetoes or []), hclass)
    horizon_phrase = (
        "a long-horizon call, so the business matters more than today's price"
        if hclass == "long"
        else "a short-horizon call, so today's price action carries most of the weight"
    )
    out = {
        "decision_score": decision_score,
        "wait_for_price": None,
        "waived_vetoes": waived,
        # `call_headline` is the Tier-1 clause: short and NUMBER-FREE. A reader
        # who only reacts to buy/sell/hold must not be handed "conviction
        # 66/100, timing 86/100" as their primary cue — that is what
        # `call_reason` (below, and shown under "Why?") is for.
        "call_headline": "",
    }

    if conviction_veto:
        out["call"] = "SKIP"
        out["call_reason"] = (
            f"Not ownable at any price: {conviction_veto} No score can override this."
        )
        out["call_headline"] = "Not worth owning at any price."
    elif position_call is not None:
        out["call"], out["call_reason"] = position_call
        out["call_headline"] = "You already own this."
    elif health == "Already achieved target":
        out["call"] = "BOOKED"
        out["call_reason"] = (
            "The target has already been reached, so there's nothing left to act on "
            "in this call."
        )
        out["call_headline"] = "Target already reached."
    elif expired and hclass == "long":
        out["call"] = "REVIEW"
        out["call_reason"] = (
            "This long-term call has run past its stated timeframe. A long thesis "
            "going stale means re-checking whether it still holds — not throwing it "
            "away — so treat this as a re-underwrite, not a discard."
        )
        out["call_headline"] = "Past its stated timeframe — worth re-checking."
    elif expired:
        out["call"] = "SKIP"
        out["call_reason"] = (
            "This call is past the shelf life for its type — too stale to act on now."
        )
        out["call_headline"] = "Too old to act on."
    elif blocking:
        out["call"] = "AVOID"
        out["call_reason"] = f"Risk flags stand in the way: {'; '.join(blocking)}."
        out["call_headline"] = "Risk flags stand in the way."
    elif conviction < float(d.min_conviction):
        out["call"] = "SKIP"
        out["call_reason"] = (
            f"The business doesn't clear the ownership bar (conviction "
            f"{conviction:.0f}/100, need {float(d.min_conviction):.0f}) — no entry "
            f"price makes a weak business worth owning."
        )
        out["call_headline"] = "The business isn't strong enough to own."
    elif decision_score >= float(d.buy_now) and in_zone:
        out["call"] = "BUY NOW"
        out["call_reason"] = (
            f"Business and price agree right now: conviction {conviction:.0f}/100, "
            f"timing {timing:.0f}/100, and the price is still inside the buy zone. "
            f"This is {horizon_phrase}."
        )
        out["call_headline"] = "Good business, and the price is still right."
    elif (
        conviction >= float(d.high_conviction)
        and hclass == "long"
        and not in_zone
    ):
        out["call"] = "BUY IN PARTS"
        out["call_reason"] = (
            f"Strong business (conviction {conviction:.0f}/100) but the price isn't at "
            f"a clean entry ({gain_pct:+.1f}% versus the original entry). For a holding "
            f"meant to be kept for years, buying gradually in "
            f"{int(d.tranche_count)} parts beats waiting for a perfect price that may "
            f"never come."
        )
        out["call_headline"] = (
            "Strong business, awkward price — spread the buying out."
        )
    elif conviction >= float(d.wait_conviction) and timing < float(d.wait_timing):
        out["call"] = "WAIT"
        out["wait_for_price"] = round(zone_hi, 2) if zone_hi is not None else None
        price_bit = (
            f" Wait for ₹{out['wait_for_price']:,.2f} or below."
            if out["wait_for_price"] is not None
            else ""
        )
        out["call_reason"] = (
            f"Good business (conviction {conviction:.0f}/100) at a bad moment "
            f"(timing {timing:.0f}/100) — worth owning, just not at this price."
            f"{price_bit}"
        )
        out["call_headline"] = "Worth owning, but not at this price."
    elif decision_score >= float(d.watch):
        out["call"] = "WATCH"
        out["call_reason"] = (
            f"Not strong enough to act on (score {decision_score:.0f}/100) but not weak "
            f"enough to discard — keep it on the list and re-check after the next "
            f"analysis."
        )
        out["call_headline"] = "Nothing to do yet — keep an eye on it."
    else:
        out["call"] = "SKIP"
        out["call_reason"] = (
            f"Neither the business nor the price makes a case here (conviction "
            f"{conviction:.0f}/100, timing {timing:.0f}/100) — nothing to do."
        )
        out["call_headline"] = "Neither the business nor the price makes a case."

    assert out["call_headline"], f"no call_headline for {out['call']}"
    if waived and out["call"] not in ("SKIP", "AVOID"):
        out["call_reason"] += (
            f" Momentum flags were noted but not treated as blockers for a "
            f"long-horizon call: {'; '.join(waived)}."
        )
    return out


def capital_for_call(hclass: str, cfg) -> float:
    """Which pool sizes this position (spec Q1). A long-horizon call is sized
    off the CORE book, a short-horizon one off the TRADING book — the same
    two-book split plan 11 step 25 established for `positions.yaml`.

    `_capital_for_book("core")` returns 0.0 when `core_capital` is unset, which
    is the shipped default. Falling through to the whole pool in that case is
    deliberate: the alternative is telling the user to buy zero shares of a
    high-conviction name purely because they never split their capital."""
    from ..core.risk import _capital_for_book

    cfg_risk = cfg.risk_engine
    if hclass == "long":
        core = _capital_for_book(cfg_risk, "core")
        return core if core > 0 else float(cfg_risk.capital)
    return _capital_for_book(cfg_risk, "trading")


def size_for_call(
    call: str, hclass: str, current_price: float, stop: float, cfg
) -> dict | None:
    """Share count and rupee value for a buy-side call, or None for every
    other call (nothing to size).

    Reuses `core/risk.py::size_position` — the same fixed-fractional sizing the
    main pipeline applies — so the analyzer cannot drift into a second sizing
    model. `tranches`/`qty_per_tranche` are added for BUY IN PARTS; no trigger
    schedule is attached (spec Q6)."""
    if call not in BUY_SIDE_CALLS:
        return None
    from ..core.risk import size_position

    d = _decision_cfg(cfg)
    cfg_risk = cfg.risk_engine
    sized = size_position(
        current_price,
        stop,
        capital=capital_for_call(hclass, cfg),
        risk_pct=float(cfg_risk.risk_per_position_pct),
        max_position_pct=float(cfg_risk.max_position_pct),
    )
    sized["book"] = "core" if hclass == "long" else "trading"
    if call == "BUY IN PARTS":
        tranches = max(int(d.tranche_count), 1)
        sized["tranches"] = tranches
        sized["qty_per_tranche"] = sized["qty"] // tranches
    return sized


def build_changed(
    history: list[dict] | None, call: str, conviction: float, as_of: str
) -> dict | None:
    """What moved since the last analysis, or None on a first run / no change.

    Reads the stored timeline snapshots (`repository.record_snapshot`) rather
    than any wall clock: `since` is a previous snapshot's own `as_of` date, so
    the feed is deterministic across a test run. Snapshots written before this
    feature carry no `call` key — those are treated as "no comparable prior",
    not as a change to `None`.

    `driver` names whichever axis actually moved more, so the reader gets a
    cause rather than just a transition."""
    prior = None
    for h in reversed(list(history or [])):
        if h.get("as_of") != as_of and h.get("call"):
            prior = h
            break
    if prior is None or prior.get("call") == call:
        return None
    prev_conv = prior.get("conviction")
    conv_delta = (
        conviction - float(prev_conv) if isinstance(prev_conv, (int, float)) else None
    )
    if conv_delta is None:
        driver = "the price and the business were re-scored against fresh market data"
    elif abs(conv_delta) >= 5:
        driver = (
            f"the business score moved {conv_delta:+.0f} points "
            f"({float(prev_conv):.0f} to {conviction:.0f})"
        )
    else:
        driver = "the business score barely moved — this was a change in price/timing"
    return {
        "from": prior.get("call"),
        "to": call,
        "since": prior.get("as_of"),
        "driver": driver,
    }
