"""Micro-cap universe membership + cap-tier classification (plan 12 Phase 1).

Cap tier is membership-first: a symbol in NSE's own Nifty Microcap 250 list
is a micro-cap by NSE's semi-annual ranking — authoritative and offline-
capable. `market_cap` (yfinance's raw `info['marketCap']`, one field, unit
unverified per plan §0.3) is only the FALLBACK basis for symbols outside
that fixed-size-250 list. See `classify_cap_tier` for the resolution order;
it never guesses a tier when neither signal is available.

`market_cap_crore` conversion assumes yfinance's `marketCap` for an NSE
(`.NS`) ticker is returned unscaled in INR (Yahoo Finance's documented
convention: full market cap in the exchange's local currency) — divided by
1e7 to get crore. This is a stated assumption, not independently verified
against a live yfinance fetch (see MICROCAP_INDEX_TICKERS docstring below
for why: this sandbox's network path cannot complete a TLS handshake to
Yahoo at all).

MICROCAP_INDEX_TICKERS candidates were NOT live-verified: every attempt to
call `YFinanceProvider.get_index_ohlcv` in this sandbox — including for the
already-in-production benchmark ticker `^NSEI` — failed with the same
`CertificateVerifyError` ("unable to get local issuer certificate"), which
confirms the failure is this environment's outbound TLS/CA setup, not a
404 on any specific ticker. Candidates are therefore the two named in the
plan, kept in most-likely-to-work order; whoever runs this next in an
environment with working yfinance access should re-run the check and
update this docstring with the ticker that actually resolved (same
discipline as `sector_intelligence.py`'s `^CNXFINANCE` 404 note). Both
tickers are only ever consumed via `get_index_ohlcv`, whose caller already
degrades a fetch failure to "drop this one signal" rather than raising
(see `sector_intelligence.fetch_sector_returns`) — Phase 3 wires that up;
this module only declares the candidates.
"""

from __future__ import annotations

from ..data.marketcap_scraper import get_market_cap_crore
from ..data.universe import load_broad_listed_universe, load_microcap_constituents
from ..sector_intelligence import WINDOWS as _INDEX_RS_WINDOWS


def _module_safe(fn, *args, **kwargs):
    """Never-fatal call wrapper (module-level twin of screen_microcaps's local
    `_safe`) — one symbol's fetch/parse failure returns None, never raises."""
    try:
        return fn(*args, **kwargs)
    except Exception:
        return None


def _resolve_market_cap(provider, sym: str, fund: dict | None = None) -> float | None:
    """Market cap in raw INR (yfinance's unit, so `classify_cap_tier`'s /1e7
    contract is unchanged): screener.in (cached, reliable — Rs crore * 1e7)
    preferred, yfinance's frequently-None `marketCap` as the fallback. None
    when neither source has it."""
    sc = _module_safe(get_market_cap_crore, sym)
    if sc is not None:
        return sc * 1e7
    if fund is None:
        fund = _module_safe(provider.get_fundamentals, sym) or {}
    return fund.get("market_cap")


def _micro_prefilter(provider, cfg, candidates, membership):
    """Gate a broad listed universe (~2400) BEFORE the OHLCV fetch loop, so we
    never fetch prices for the whole exchange.

    Two cohorts are kept:
      * genuine micro-caps — yfinance `marketCap` (cached 48h) is the cheap
        first pass; names it prices <= 1.5x the micro ceiling are CONFIRMED with
        the cached screener.in cap and kept if confirmed <= `micro_cap_max_crore`;
      * every Nifty Microcap 250 `membership` symbol in the pool, kept
        unconditionally, so `classify_cap_tier` can relabel the members priced
        above the micro ceiling (TMB, KTKBANK, ...) into the curated "small"
        tier this screen was designed around.

    Broad NON-member small-caps are deliberately NOT kept — that keeps the
    "small" list the Microcap-250 cohort it has always been, not the whole
    exchange's small band. Never fatal per symbol. Returns (universe_df, stats)."""
    micro_max = float(cfg.microcap.micro_cap_max_crore)
    buffer = micro_max * 1.5  # headroom for yfinance staleness/imprecision
    stats = {
        "candidates": int(len(candidates)),
        "no_yf_marketcap": 0,
        "yf_rejected_large": 0,
        "screener_rejected": 0,
        "kept": 0,
        "members_kept": 0,
    }
    kept_syms: list[str] = []
    for row in candidates.itertuples(index=False):
        sym = row.symbol
        if sym in membership:
            # Curated Microcap-250 cohort — keep regardless of cap so the tier
            # split downstream can populate both "micro" and "small".
            kept_syms.append(sym)
            stats["members_kept"] += 1
            continue
        fund = _module_safe(provider.get_fundamentals, sym) or {}
        yf = fund.get("market_cap")
        yf_crore = yf / 1e7 if yf else None
        if yf_crore is None:
            # ponytail: drop non-members with no yfinance marketCap rather than
            # screener-confirming all ~2400 (impolite/slow). Upgrade path:
            # a bhavcopy-derived full-universe market cap if one appears.
            stats["no_yf_marketcap"] += 1
            continue
        if yf_crore > buffer:
            stats["yf_rejected_large"] += 1
            continue
        sc = _module_safe(get_market_cap_crore, sym)
        confirmed = sc if sc is not None else yf_crore
        if confirmed <= micro_max:
            kept_syms.append(sym)
            stats["kept"] += 1
        else:
            stats["screener_rejected"] += 1
    universe = candidates[candidates["symbol"].isin(kept_syms)].reset_index(drop=True)
    return universe, stats


# Candidate Yahoo tickers for the Nifty Microcap 250 index's own price
# series (for index-vs-benchmark RS, Phase 2's `lens_index_performance`).
# NOT live-verified in this environment — see module docstring.
MICROCAP_INDEX_TICKERS: tuple[str, ...] = (
    "NIFTY_MICROCAP250.NS",
    "^CNXSC",  # Nifty Smallcap — fallback tier signal if the microcap index itself 404s
)


def microcap_membership(refresh: bool = True) -> frozenset[str]:
    """Symbol set of the current Nifty Microcap 250 (via
    `load_microcap_constituents`), memoised per call site — callers should
    compute this ONCE per run and pass it around rather than reloading it
    per symbol (see plan 12 Phase 3)."""
    df = load_microcap_constituents(refresh=refresh)
    return frozenset(df["symbol"])


def classify_cap_tier(
    symbol: str, market_cap: float | None, membership: frozenset[str], cfg
) -> dict:
    """Pure function: never guesses a tier when neither signal is available,
    and never trusts NSE's "Microcap 250" index NAME over an actual market
    cap when the two disagree.

    NSE's Microcap 250 is rank 251-500 by market cap across the broader
    universe — in practice this routinely includes names well above what
    most Indian retail/brokerage taxonomies call "micro-cap" (confirmed in
    production use: the screen was surfacing what read as small-caps). So
    membership alone is no longer sufficient to call a symbol "micro" —
    it's a hard ceiling on `cfg.microcap.micro_cap_max_crore` that decides,
    whenever a market cap is available to check it against:

      1. `symbol in membership` AND `market_cap` present:
         - `market_cap_crore <= micro_cap_max_crore` -> tier="micro",
           basis="index_membership" (the index and the ceiling agree).
         - otherwise -> tier is RELABELED to whatever the ceiling says
           ("small" or "mid_or_larger"), basis="market_cap_relabel" — the
           index's own "micro" label is overridden, not just flagged.
      2. `symbol in membership` AND `market_cap` is None: cannot check the
         ceiling, so the index's own read is kept but marked unconfirmed
         (basis="index_membership_unconfirmed") rather than either trusted
         silently or discarded.
      3. not a member, `market_cap` present: threshold-classify against
         `micro_cap_max_crore` / `small_cap_max_crore`, basis="market_cap".
      4. neither signal available: tier=None, basis=None, explicit note.

    `agrees` (when computable) records whether the index's "micro" label
    and the ceiling concur — a disagreement is what now drives the
    relabel in case 1, not just a surfaced note.
    """
    micro_max = float(cfg.microcap.micro_cap_max_crore)
    small_max = float(cfg.microcap.small_cap_max_crore)
    market_cap_crore = float(market_cap) / 1e7 if market_cap is not None else None

    if market_cap_crore is None:
        threshold_tier = None
    elif market_cap_crore <= micro_max:
        threshold_tier = "micro"
    elif market_cap_crore <= small_max:
        threshold_tier = "small"
    else:
        threshold_tier = "mid_or_larger"

    is_member = symbol in membership

    if is_member and threshold_tier is None:
        return {
            "tier": "micro",
            "basis": "index_membership_unconfirmed",
            "market_cap_crore": None,
            "agrees": None,
            "note": (
                f"{symbol} is a Microcap 250 member but has no market cap "
                f"to confirm against the Rs {micro_max:,.0f} Cr ceiling — "
                "tier taken from index membership alone, unconfirmed"
            ),
        }

    if is_member and threshold_tier == "micro":
        return {
            "tier": "micro",
            "basis": "index_membership",
            "market_cap_crore": market_cap_crore,
            "agrees": True,
            "note": None,
        }

    if is_member:
        # Member, but priced above the true-microcap ceiling: the index's
        # rank-251-500 "Microcap 250" name does not guarantee a market cap
        # under the ceiling a genuine micro-cap screen wants, so the actual
        # number relabels the tier rather than the index name winning.
        return {
            "tier": threshold_tier,
            "basis": "market_cap_relabel",
            "market_cap_crore": market_cap_crore,
            "agrees": False,
            "note": (
                f"{symbol} is a Microcap 250 member but its market cap "
                f"(Rs {market_cap_crore:,.0f} Cr) is above the Rs "
                f"{micro_max:,.0f} Cr micro-cap ceiling — relabeled "
                f"'{threshold_tier}', index name overridden by the actual number"
            ),
        }

    if market_cap_crore is not None:
        return {
            "tier": threshold_tier,
            "basis": "market_cap",
            "market_cap_crore": market_cap_crore,
            "agrees": None,
            "note": None,
        }

    return {
        "tier": None,
        "basis": None,
        "market_cap_crore": None,
        "agrees": None,
        "note": f"{symbol}: not in Microcap 250 and no market cap available — tier unknown",
    }


# ---------------------------------------------------------------------------
# Phase 3: screen orchestration.
#
# `screen_microcaps` is the single shared function a future CLI/API surface
# (Phase 4) must both call — copying `strategies/compounder.py::
# screen_compounders`'s discipline (compounder.py:141-149) so the two
# surfaces can never drift apart. Universe, benchmark fetch + as_of pinning,
# the sequential per-symbol fetch loop, and the tradability gate all copy
# `pipeline.py::run_scan` (`:183-246`) and `strategies/momentum.py:38-52`'s
# rejection shape — see the plan's Phase 3 section for the exact citations.
# ---------------------------------------------------------------------------

# Same min-peer-count convention as `reco_analyzer.min_sector_peers` (its
# default, 3) — avoids a self-referential "sector median" over 1-2 names.
# Not read from config: this screen's own cohort is small enough that a
# dedicated microcap.min_sector_peers key would be one more knob for a
# number this module already borrows verbatim.
_MIN_SECTOR_PEERS = 3

MICROCAP_DISCLAIMER = (
    "Micro-caps carry elevated manipulation, liquidity, and circuit-filter "
    "risk that large/mid-caps mostly don't. Every lens score here is NOT "
    "CALIBRATED — a declared prior, never validated on a holdout (plan 12 "
    "§0.3), and this screen has no backtest behind it at all. Promoter/"
    "pledge data may be entirely absent: shareholding.csv is a manual file, "
    "dormant until provided, and the Bakshi and Cassel lenses say so "
    "explicitly rather than guessing."
)


def _inst_rising(sh_row: dict | None) -> bool | None:
    """Institutional (FII+DII) holding rising vs the prior quarter, from the
    screener.in shareholding.csv enrichment. None when the row is absent or
    either quarter is missing -- never a guessed False (lens_kacholia treats
    None as a missing input, not a fail)."""
    if not sh_row:
        return None
    now, prev = sh_row.get("inst_pct"), sh_row.get("inst_pct_prev")
    if now is None or prev is None:
        return None
    return now > prev


def _microcap_index_rs(fetch_fn, benchmark, lookback_days: int) -> dict:
    """The micro-cap INDEX's own relative strength vs the benchmark, over
    the same (21, 63, 126) window tuple `sector_intelligence.py` uses —
    never the per-symbol RS, which `lens_technicals`/`compute_snapshot`
    already cover. Tries each `MICROCAP_INDEX_TICKERS` candidate in order
    and degrades to `None` on every window if all of them fail, rather than
    raising — same never-fatal discipline as
    `sector_intelligence.fetch_sector_returns` (see this module's docstring
    for why none of these tickers are live-verified in this sandbox)."""
    bench_close = benchmark["close"]
    out: dict = {f"index_rs_{w}d": None for w in _INDEX_RS_WINDOWS}
    out["ticker"] = None
    out["note"] = None
    for ticker in MICROCAP_INDEX_TICKERS:
        try:
            df = fetch_fn(ticker, lookback_days)
        except Exception as exc:
            out["note"] = f"{ticker} fetch failed: {exc}"
            continue
        if df is None or df.empty:
            out["note"] = f"{ticker} returned no data"
            continue
        close = df["close"]
        got_any = False
        for w in _INDEX_RS_WINDOWS:
            if len(close) <= w or len(bench_close) <= w:
                continue
            idx_ret = float(close.iloc[-1] / close.iloc[-w - 1] - 1)
            bench_ret = float(bench_close.iloc[-1] / bench_close.iloc[-w - 1] - 1)
            out[f"index_rs_{w}d"] = round((idx_ret - bench_ret) * 100, 2)
            got_any = True
        if got_any:
            out["ticker"] = ticker
            out["note"] = None
            return out
        out["note"] = f"{ticker} returned data but too short for any RS window"
    if out["note"] is None:
        out["note"] = "no micro-cap index ticker candidate returned usable data"
    return out


def screen_microcaps(provider, cfg, symbols: list[str] | None = None) -> dict:
    """Dual-horizon micro-cap screen — the single function both a future
    CLI command and web endpoint must call (Phase 4), so the two surfaces
    can never drift (copies `screen_compounders`'s discipline).

    Live-only, NOT CALIBRATED (`cfg.microcap.calibrated` is `false`): the
    universe comes straight from `load_microcap_constituents`, never
    `cli._universe_asof` — there is no dated micro-cap history in
    `data/universe_history/` to make a point-in-time cut honest, and this
    screen ships no backtest that would need one (plan 12 Phase 3 step a).

    Sequence: fetch the benchmark and pin every symbol's history to its
    last completed session (`pipeline.py::_align_to_as_of`); sequential
    per-symbol OHLCV fetch with a tradability gate on the microcap config's
    OWN (deliberately looser) floors, never `cfg.universe.*`; a cheap pass
    (snapshot/stage/stage-health/basic fundamentals/cap tier) over every
    tradability survivor; TWO independent shortlists (`cfg.microcap.
    shortlist_size` each), split by `classify_cap_tier`'s market-cap-
    enforced tier BEFORE ranking -- confirmed-"micro" survivors and the
    "small"-relabeled ones (Microcap 250 members priced above the ceiling,
    NSE's index name overridden by the actual number) never compete for
    the same slots, so the more numerous relabeled names can't crowd out
    genuine micro-caps; a deep pass (derived fundamentals, valuation,
    quality-durability, shareholding/pledge) for shortlisted symbols ONLY
    (`recoanalyzer/engine.py:123-128`'s cost discipline); the twelve
    Phase-2 lenses, both composites, and `resolve_microcap_call` per
    shortlisted symbol; sizing for buy-side calls off a stage-playbook
    stop. One symbol's exception is caught and recorded, never fatal to
    the run (same discipline as every other fetch loop in this codebase).

    Returns `{..., "micro": {"shortlisted": int, "results": [...]},
    "small": {"shortlisted": int, "results": [...]},
    "excluded_other_tier_count": int, ...}` -- two separate result lists,
    not one flat list, so a surface can render "Micro-caps" and "Small-
    caps (from the Microcap 250 list)" as genuinely separate sections."""
    from ..core.dataquality import check_ohlcv
    from ..data.universe import passes_tradability
    from ..fundamentals.derived import compute_derived_fundamentals
    from ..fundamentals.engine import earnings_surprise, quarterly_earnings_summary
    from ..fundamentals.valuation import (
        implied_exit_pe,
        peg_ratio,
        pe_percentile,
        pe_vs_sector_median,
    )
    from ..indicators.engine import compute_snapshot
    from ..narrative.stage_health import stage_health
    from ..pipeline import _align_to_as_of
    from ..recoanalyzer.decision import BUY_SIDE_CALLS, size_for_call
    from ..regime import assess_regime
    from ..scoring.scorer import composite_score
    from ..shareholding import (
        DEFAULT_PLEDGE_VETO_THRESHOLD_PCT,
        load_shareholding,
        pledge_veto,
    )
    from ..stage import classify_stage
    from ..strategies.compounder import (
        durability_score,
        ocf_pat_check,
        quality_durability_score,
    )
    from . import lenses as L

    def _safe(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:
            return None

    mc = cfg.microcap
    # Same live/offline toggle the main universe loader uses -- this screen
    # has no `microcap.refresh_constituents` key of its own; reusing
    # `universe.refresh_constituents` avoids a second, functionally
    # identical config knob (tests already override this one to keep
    # themselves offline).
    refresh = bool(cfg.universe.refresh_constituents)

    # Universe source (reversible via `microcap.universe_source`): the Nifty
    # Microcap 250 turned out to be all small-caps by real market cap, so the
    # default is now the BROAD current NSE listed EQ universe (~2400),
    # gated to true micro-caps below. `niftymicrocap250` keeps the old
    # curated-list behaviour for a like-for-like comparison.
    source = str(getattr(mc, "universe_source", "broad_listed"))
    if source == "broad_listed":
        candidates = load_broad_listed_universe(refresh=refresh)
    else:
        candidates = load_microcap_constituents(refresh=refresh)
    if symbols:
        wanted = {s.upper() for s in symbols}
        candidates = candidates[candidates["symbol"].isin(wanted)].reset_index(
            drop=True
        )

    # Gate the broad pool before fetching any prices: keep genuine micro-caps
    # (real market cap <= ceiling) PLUS the Nifty Microcap 250 members, so the
    # curated "small" tier (members priced above the micro ceiling -- TMB,
    # KTKBANK, ...) is still populated. Skipped for explicit `symbols` (caller
    # chose them) and for the already-curated niftymicrocap250 source.
    membership = microcap_membership(refresh=refresh)
    prefilter_stats = None
    if source == "broad_listed" and not symbols:
        universe, prefilter_stats = _micro_prefilter(
            provider, cfg, candidates, membership
        )
    else:
        universe = candidates

    benchmark = provider.get_benchmark_ohlcv(int(mc.lookback_days))
    as_of = benchmark.index[-1]

    regime = assess_regime(benchmark, cfg)
    index_rs = _microcap_index_rs(
        provider.get_index_ohlcv, benchmark, int(mc.lookback_days)
    )

    survivors: dict[str, dict] = {}
    rejected: list[dict] = []
    errors: list[dict] = []

    for urow in universe.itertuples(index=False):
        sym = urow.symbol
        try:
            df = provider.get_ohlcv(sym, int(mc.lookback_days))
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc), "stage": "fetch"})
            continue
        dq = check_ohlcv(df)
        if dq:
            errors.append(
                {"symbol": sym, "error": "; ".join(dq), "stage": "data_quality"}
            )
            continue
        df, stale = _align_to_as_of(df, as_of)
        if stale is not None:
            errors.append({"symbol": sym, "error": stale, "stage": "stale_history"})
            continue
        ok, reason = passes_tradability(
            df, float(mc.min_price), float(mc.min_adtv_crore), int(mc.max_circuit_days)
        )
        if not ok:
            rejected.append(
                {
                    "symbol": sym,
                    "status": "rejected",
                    "stage": "tradability",
                    "reasons": [reason],
                }
            )
            continue
        survivors[sym] = {"df": df, "industry": urow.industry}

    # --- cheap pass: every tradability survivor -----------------------------
    cheap: dict[str, dict] = {}
    industry_pes: dict[str, list[float]] = {}
    for sym, info in survivors.items():
        df = info["df"]
        try:
            snapshot = compute_snapshot(df, benchmark, cfg)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc), "stage": "snapshot"})
            continue
        stage_info = _safe(classify_stage, df, snapshot, cfg)
        health = _safe(
            stage_health,
            stage_info["stage"] if stage_info else None,
            snapshot,
            None,
            {},
            cfg,
        )
        fund = _safe(provider.get_fundamentals, sym) or {}
        # Prefer screener.in's reliable market cap over yfinance's frequently-
        # None marketCap so classify_cap_tier can enforce the micro ceiling
        # (both cached, so this re-resolve after the pre-gate is cheap).
        cap_tier = classify_cap_tier(
            sym, _resolve_market_cap(provider, sym, fund), membership, cfg
        )
        # Cheap (no network) technical+fundamental proxy, reused both to
        # rank the shortlist and, for shortlisted symbols, as
        # `lens_technicals`'s inputs -- not the real short_term_composite
        # (plan 12 Phase 3 step e names this a pre-lens ranking proxy only).
        composite = _safe(composite_score, df, snapshot, fund, info["industry"], cfg)
        pe = fund.get("pe")
        if pe is not None:
            industry_pes.setdefault(info["industry"], []).append(pe)
        cheap[sym] = {
            "industry": info["industry"],
            "snapshot": snapshot,
            "stage": stage_info,
            "health": health,
            "fund": fund,
            "cap_tier": cap_tier,
            "composite": composite,
        }

    def _rank_key(sym: str) -> float:
        composite = cheap[sym]["composite"]
        return composite["total"] if composite else float("-inf")

    # Split by the (now market-cap-enforced) tier BEFORE shortlisting, not
    # after -- a shared, tier-agnostic shortlist let the more numerous
    # relabeled-"small" names (see classify_cap_tier) crowd out genuine
    # micro-caps entirely. Two independent shortlists, each up to
    # `shortlist_size`, so a "Micro-caps" list and a "Small-caps (Microcap
    # 250 members priced above the ceiling)" list are both populated on
    # their own merits, never one starving the other.
    micro_syms = [s for s in cheap if cheap[s]["cap_tier"].get("tier") == "micro"]
    small_syms = [s for s in cheap if cheap[s]["cap_tier"].get("tier") == "small"]
    other_tier_count = len(cheap) - len(micro_syms) - len(small_syms)

    shortlist_size = int(mc.shortlist_size)
    micro_shortlisted = sorted(micro_syms, key=_rank_key, reverse=True)[:shortlist_size]
    small_shortlisted = sorted(small_syms, key=_rank_key, reverse=True)[:shortlist_size]

    shareholding = load_shareholding()
    pledge_threshold = float(
        cfg.get("shareholding", {}).get(
            "pledge_veto_threshold_pct", DEFAULT_PLEDGE_VETO_THRESHOLD_PCT
        )
    )
    long_days = int(cfg.data.get("long_lookback_days", 2500))

    def _score_symbol(sym: str) -> dict:
        c = cheap[sym]
        snapshot, stage_info, fund, cap_tier = (
            c["snapshot"],
            c["stage"],
            c["fund"],
            c["cap_tier"],
        )
        composite = c["composite"]

        # --- deep pass: shortlist-only (recoanalyzer/engine.py:123-128's
        # cost discipline -- ~6 extra yfinance calls/symbol). Each
        # enrichment call is independently guarded (`_safe`, copying
        # recoanalyzer/engine.py:503-531's fallback-on-failure convention)
        # so one failed fetch never drops the others or the whole symbol.
        qf = _safe(provider.get_quarterly_financials, sym)
        derived = _safe(compute_derived_fundamentals, provider, sym, qf) or {}
        margin_trend = derived.get("revenue_margin_trend") or {}
        _safe(quarterly_earnings_summary, qf)  # informational; not a lens input
        surprise = _safe(earnings_surprise, qf)

        long_df = _safe(provider.get_ohlcv, sym, long_days)
        trailing_eps, current_pe = fund.get("eps"), fund.get("pe")
        pe_pctl = _safe(pe_percentile, long_df, trailing_eps, current_pe)
        # This screen checks no analyst recommendation, so there is no
        # target price to feed `implied_exit_pe` -- called for parity with
        # the plan's valuation-helper list, but always degrades to None
        # here; kept as a documented no-op rather than fabricating a target.
        _safe(implied_exit_pe, None, trailing_eps)
        peg = _safe(peg_ratio, current_pe, fund.get("eps_growth"))
        peers = [p for p in industry_pes.get(c["industry"], []) if p != current_pe]
        pe_sector = (
            _safe(pe_vs_sector_median, current_pe, peers)
            if len(peers) >= _MIN_SECTOR_PEERS
            else None
        )

        financials = _safe(provider.get_annual_financials, sym)
        quality = _safe(quality_durability_score, financials, cfg)
        durability = durability_score(quality) if quality is not None else None
        # Informational only: the lenses use derived.py's quarterly-cashflow
        # OCF/PAT ratio (see lens_buffett/lens_bakshi docstrings), not this
        # compounder-local one -- called for parity with the plan's list.
        _safe(ocf_pat_check, fund, financials, cfg)

        sh_row = shareholding.get(sym)
        pledge_reason = pledge_veto(sh_row, pledge_threshold)
        delivery = _safe(provider.get_delivery_data, sym)
        delivery_trend = delivery.get("trend") if delivery else None
        # No multi-year ROCE series exists (derived.py::roce returns only
        # the latest quarter), so "sustained" is approximated from the
        # multi-year ROE-consistency screen already computed above --
        # documented proxy, not a fabricated independent reading.
        roce_sustained = bool(quality.get("passed")) if quality is not None else None

        # --- lens inputs (see lenses.py's own docstrings for exact keys) ---
        # roce_trend: derived.py::roce is a single point, so the multi-year
        # direction comes from the screener.in shareholding.csv enrichment
        # (shareholding_scraper.py) when present; None (missing) otherwise.
        capital_inputs = {
            "roce": derived.get("roce"),
            "roce_trend": (sh_row or {}).get("roce_trend"),
        }
        liquidity_inputs = {
            "adtv_crore": snapshot.get("adtv_crore"),
            "delivery_pct_trend": delivery_trend,
        }
        market_trend_inputs = {
            "trend_regime": regime.get("trend_regime"),
            "vol_regime": regime.get("vol_regime"),
            "breadth_pct": regime.get("breadth_pct"),
        }
        stage_inputs = {
            "stage": stage_info["stage"] if stage_info else None,
            "maturity_label": stage_info["maturity_label"] if stage_info else None,
            "stage_health_score": (c["health"] or {}).get("stage_health"),
        }
        technicals_inputs = dict(composite["components"]) if composite else {}
        jj_inputs = {
            "quality": quality,
            "valuation_flag": None,
            "pe_percentile_own_history": pe_pctl,
        }
        buffett_inputs = {
            "roe": fund.get("roe"),
            "debt_to_equity_pct": fund.get("debt_to_equity_pct"),
            "ocf_pat_ratio": derived.get("ocf_pat_ratio"),
            "margin_trend": margin_trend.get("margin_trend"),
        }
        kacholia_inputs = {
            "revenue_trend": margin_trend.get("revenue_trend"),
            "margin_trend": margin_trend.get("margin_trend"),
            "earnings_surprise_pct": (surprise or {}).get("surprise_pct"),
            "institutional_holding_pct": fund.get("institutional_holding"),
            # "rising" from the screener.in shareholding.csv enrichment: FII+DII
            # this quarter vs last (shareholding_scraper.py's inst_pct /
            # inst_pct_prev). None (missing) when the CSV lacks this symbol or
            # either quarter -- lens_kacholia reports that as a missing input,
            # never a silent "not rising" fail.
            "institutional_holding_rising": _inst_rising(sh_row),
            "cap_tier": cap_tier.get("tier"),
        }
        bakshi_inputs = {
            "shareholding_row": sh_row,
            "pledge_veto_reason": pledge_reason,
            "interest_coverage": derived.get("interest_coverage"),
            "net_debt_trend": derived.get("net_debt_trend"),
            "ocf_pat_ratio": derived.get("ocf_pat_ratio"),
            "peg_ratio": peg,
            "pe_percentile_own_history": pe_pctl,
            "roce": derived.get("roce"),
            "roce_sustained": roce_sustained,
        }
        greenblatt_inputs = {"roce": derived.get("roce"), "pe": current_pe}
        cassel_inputs = {
            "cap_tier": cap_tier.get("tier"),
            "promoter_pct": (sh_row or {}).get("promoter_pct"),
            "revenue_trend_multi_year": margin_trend.get("revenue_trend"),
            "adtv_crore": snapshot.get("adtv_crore"),
        }

        # Liquidity sign-flips by horizon (lenses.py::lens_liquidity), so it
        # is computed once per horizon and fed into the matching composite
        # under the same "liquidity" key both composites expect.
        liquidity_short = L.lens_liquidity(liquidity_inputs, cfg, "short")
        liquidity_long = L.lens_liquidity(liquidity_inputs, cfg, "long")
        lenses_out = {
            "capital": L.lens_capital(capital_inputs, cfg),
            "liquidity_short": liquidity_short,
            "liquidity_long": liquidity_long,
            "market_trend": L.lens_market_trend(market_trend_inputs, cfg),
            "index_performance": L.lens_index_performance(index_rs, cfg),
            "stage": L.lens_stage(stage_inputs, cfg),
            "technicals": L.lens_technicals(technicals_inputs, cfg),
            "jhunjhunwala": L.lens_jhunjhunwala(jj_inputs, cfg),
            "buffett": L.lens_buffett(buffett_inputs, cfg),
            "kacholia": L.lens_kacholia(kacholia_inputs, cfg),
            "bakshi": L.lens_bakshi(bakshi_inputs, cfg),
            "greenblatt": L.lens_greenblatt(greenblatt_inputs, cfg),
            "cassel": L.lens_cassel(cassel_inputs, cfg),
        }

        short_results = {
            "market_trend": lenses_out["market_trend"],
            "stage": lenses_out["stage"],
            "technicals": lenses_out["technicals"],
            "index_performance": lenses_out["index_performance"],
            "liquidity": liquidity_short,
        }
        long_results = {
            "jhunjhunwala": lenses_out["jhunjhunwala"],
            "buffett": lenses_out["buffett"],
            "kacholia": lenses_out["kacholia"],
            "bakshi": lenses_out["bakshi"],
            "greenblatt": lenses_out["greenblatt"],
            "cassel": lenses_out["cassel"],
            "capital": lenses_out["capital"],
            "liquidity": liquidity_long,
        }
        short_score, _short_reasons, _ = L.short_term_composite(short_results, cfg)
        long_score, _long_reasons, _ = L.long_term_composite(long_results, cfg)

        vetoes: list[str] = []
        if pledge_reason:
            vetoes.append(pledge_reason)
        if cap_tier.get("tier") is None:
            vetoes.append(
                f"cap tier unknown for {sym} — Cassel and the market-cap "
                "fallback check skipped"
            )
        adtv = snapshot.get("adtv_crore")
        if adtv is not None and adtv < float(mc.min_adtv_crore):
            vetoes.append(
                f"untradeable ADTV Rs {adtv:.2f} Cr/day below the short-book "
                f"floor Rs {float(mc.min_adtv_crore):.1f} Cr"
            )

        call_result = L.resolve_microcap_call(short_score, long_score, vetoes, cfg)

        # --- sizing: buy-side calls only, stop from the stage playbook -----
        # (`STAGE_PLAYBOOK[2]`'s own exit rule: "trail the stop below the
        # rising 150-day line"). No stop is invented when the symbol isn't
        # in a genuine Stage 2 -- sizing is simply skipped for that call.
        size_info = None
        if call_result["call"] in BUY_SIDE_CALLS:
            current_price = snapshot.get("close")
            stop = None
            if stage_info and stage_info.get("stage") == 2:
                sma150 = snapshot.get("sma150")
                if sma150 is not None and sma150 == sma150:
                    stop = round(float(sma150), 2)
            if current_price is not None and stop is not None and stop < current_price:
                # BUY IN PARTS is this codebase's long-horizon accumulation
                # verb (decision.py's own BUY IN PARTS branch fires only for
                # hclass=="long"); BUY NOW requires both horizons strong, so
                # today's-price urgency sizes it off the trading book.
                hclass = "long" if call_result["call"] == "BUY IN PARTS" else "short"
                size_info = size_for_call(
                    call_result["call"], hclass, current_price, stop, cfg
                )

        missing = sorted(
            {m for res in lenses_out.values() for m in res.get("missing", [])}
        )

        return {
            "symbol": sym,
            "cap_tier": cap_tier,
            "stage": stage_info,
            "quality": quality,
            "durability_score": durability,
            "pe_vs_sector": pe_sector,
            "lenses": lenses_out,
            "short_score": short_score,
            "long_score": long_score,
            "call": call_result["call"],
            "call_headline": call_result["call_headline"],
            "call_reason": call_result["call_reason"],
            "horizon_agreement": call_result["horizon_agreement"],
            "size": size_info,
            "missing": missing,
        }

    micro_results = [_score_symbol(s) for s in micro_shortlisted]
    small_results = [_score_symbol(s) for s in small_shortlisted]

    liquidity_pruned = sum(
        1 for r in rejected if any("ADTV" in reason for reason in r["reasons"])
    )

    return {
        "as_of": str(as_of.date()),
        "regime": regime,
        "index_rs": index_rs,
        "universe_source": source,
        # Broad-universe micro-cap gate stats (None for niftymicrocap250 or an
        # explicit-symbols run): how the ~2400 listed names were narrowed to
        # true micro-caps. `universe_size` below is the gated count.
        "micro_prefilter": prefilter_stats,
        "universe_size": len(universe),
        "tradable": len(survivors),
        # How many micro-cap candidates the (deliberately low) liquidity floor
        # pruned -- micro-caps are legitimately illiquid, so this is surfaced,
        # not hidden.
        "liquidity_pruned": liquidity_pruned,
        # `excluded_other_tier_count`: survivors whose (market-cap-enforced)
        # tier came out None or "mid_or_larger" -- neither a true micro-cap
        # nor a relabeled small-cap, so they appear in neither list below
        # rather than being silently dropped with no trace.
        "excluded_other_tier_count": other_tier_count,
        "micro": {"shortlisted": len(micro_shortlisted), "results": micro_results},
        "small": {"shortlisted": len(small_shortlisted), "results": small_results},
        "rejected_count": len(rejected),
        "errors": errors,
        "calibrated": False,
        "disclaimer": MICROCAP_DISCLAIMER,
    }
