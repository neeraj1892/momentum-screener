"""Decision layer: conviction/timing split and the single retail call
(specs/recommendation-analyzer-revamp.md).

Pure-function tests — no provider, no market data stub needed. Everything
here is a function of its arguments plus config, which is the property that
makes the call reproducible.
"""

import pytest

from screener.config import load_config
from screener.recoanalyzer.decision import (
    BUY_SIDE_CALLS,
    CALL_ORDER,
    build_changed,
    capital_for_call,
    cash_quality_score,
    conviction_score,
    horizon_class,
    map_position_verdict,
    resolve_call,
    size_for_call,
    timing_score,
    valuation_discipline_score,
)


@pytest.fixture
def dcfg():
    return load_config(overrides={"universe": {"refresh_constituents": False}})


def _quality(passed=True):
    """Shape `quality_durability_score` returns for a name with >= 3 years of
    annual financials — the only thing that earns a "multi-year" basis."""
    return {
        "passed": passed,
        "reasons": ["ROE >=15% in 4/4 years", "revenue CAGR +18.0%/yr"],
        "roe_years_ok": 4,
        "roe_std": 0.02,
        "revenue_cagr_pct": 18.0,
        "profit_cagr_pct": 22.0,
    }


def _call(dcfg, **kw):
    """resolve_call with neutral-but-actionable defaults, so each test states
    only the one condition it is exercising."""
    base = dict(
        conviction=70.0,
        timing=70.0,
        hclass="short",
        cfg=dcfg,
        in_zone=True,
        zone_hi=100.0,
    )
    base.update(kw)
    return resolve_call(**base)


# ------------------------------------------------------------------ horizon ---


def test_horizon_class_uses_call_type_not_only_the_day_count(dcfg):
    """An "accumulate" call with no stated horizon falls back to
    max_age_days["accumulate"] (120d), which would read as short-horizon and
    hand the decision to momentum — the opposite of what accumulate means. The
    call TYPE has to override the day count."""
    assert horizon_class("accumulate", 120, dcfg) == "long"
    assert horizon_class("long term", 90, dcfg) == "long"
    assert horizon_class("buy", 90, dcfg) == "short"
    assert horizon_class("swing", 30, dcfg) == "short"
    # a stated horizon long enough on its own still counts, whatever the type
    assert horizon_class("buy", 400, dcfg) == "long"


def test_horizon_weights_flip_which_axis_leads(dcfg):
    """Same axes, opposite emphasis: a strong business at a bad price must
    score better on a long horizon than on a short one, and vice versa."""
    long_res = _call(dcfg, conviction=90.0, timing=30.0, hclass="long")
    short_res = _call(dcfg, conviction=90.0, timing=30.0, hclass="short")
    assert long_res["decision_score"] > short_res["decision_score"]


# --------------------------------------------------------------- conviction ---


def test_conviction_basis_is_multi_year_only_with_real_annual_financials(dcfg):
    score, basis, reasons = conviction_score(
        _quality(), 80.0, 70.0, 60.0, {"peg": 1.1}, 1.1, 90.0, dcfg
    )
    assert basis == "multi-year"
    assert any("Multi-year record" in r for r in reasons)
    assert 0 <= score <= 100


def test_conviction_basis_degrades_and_redistributes_durability_weight(dcfg):
    """The honesty mechanism: with no multi-year record, durability gets no
    vote and its 0.30 goes proportionally to the components we DID measure.
    Filling it with a neutral 50 instead would let an unverifiable name score
    identically to a verified compounder — assert it does not."""
    args = (70.0, 60.0, {"peg": 1.1}, 1.1, 90.0, dcfg)
    thin, basis, reasons = conviction_score(None, None, *args)
    assert basis == "single-period"
    assert any("No multi-year record" in r for r in reasons)

    # a verified, high-durability name must outscore the same name unverified
    verified, vbasis, _ = conviction_score(_quality(), 95.0, *args)
    assert vbasis == "multi-year"
    assert verified > thin

    # ...and the redistribution is proportional, not a neutral fill: with every
    # surviving component above 50, dropping durability must not drag the
    # score toward 50.
    neutral_filled = conviction_score(_quality(), 50.0, *args)[0]
    assert thin > neutral_filled


def test_conviction_ignores_a_component_it_could_not_measure(dcfg):
    """None inputs must not be silently scored as zero — that would punish a
    name for its provider's gaps."""
    with_val = conviction_score(None, None, 70.0, 60.0, {"peg": 1.1}, None, 90.0, dcfg)[0]
    no_val = conviction_score(None, None, 70.0, 60.0, None, None, 90.0, dcfg)[0]
    assert with_val > 0 and no_val > 0
    # dropping a >50 component lowers the mean but nowhere near a zero-fill
    assert abs(with_val - no_val) < 20


def test_valuation_discipline_penalises_a_target_beyond_own_history(dcfg):
    """The Jhunjhunwala check: a target implying a multiple this stock has
    never traded at is a valuation error, and must cost more than any other
    single valuation input."""
    clean = valuation_discipline_score(
        {"peg": 1.0, "pe_percentile_own_history": {"percentile": 20.0, "n": 900}}, dcfg
    )
    flagged = valuation_discipline_score(
        {
            "peg": 1.0,
            "pe_percentile_own_history": {"percentile": 20.0, "n": 900},
            "valuation_flag": "target implies a 55.0x PE — above this stock's own ~90th",
        },
        dcfg,
    )
    assert clean > flagged
    assert clean - flagged >= 25


def test_valuation_discipline_is_none_when_nothing_is_knowable(dcfg):
    assert valuation_discipline_score(None, dcfg) is None
    assert valuation_discipline_score({}, dcfg) is None
    assert valuation_discipline_score({"current_pe": 20.0}, dcfg) is None


def test_cash_quality_is_neutral_at_the_configured_floor(dcfg):
    floor = float(dcfg.compounders.ocf_pat_min)
    assert cash_quality_score(floor, dcfg) == pytest.approx(50.0, abs=0.1)
    assert cash_quality_score(floor + 0.3, dcfg) > 50
    assert cash_quality_score(floor - 0.3, dcfg) < 50
    assert cash_quality_score(None, dcfg) is None


# ------------------------------------------------------------------- timing ---


def test_timing_rewards_being_in_the_zone_over_chasing(dcfg):
    in_zone, _ = timing_score(80, 75, 60, 70, True, 0.0, 85, dcfg)
    above, _ = timing_score(80, 75, 60, 70, False, 8.0, 85, dcfg)
    below, _ = timing_score(80, 75, 60, 70, False, -4.0, 85, dcfg)
    assert in_zone > below > above


# ------------------------------------------------------- the horizon gate ----


def test_momentum_extension_blocks_a_swing_call_but_not_a_long_term_one(dcfg):
    """The single most important behaviour in this feature. Identical inputs,
    only the horizon differs: "extended" is a real reason to avoid a swing
    entry and NOT a reason to avoid a multi-year holding, which can look
    extended by momentum standards for years (the same rationale
    strategies/compounder.py already applies when it skips risk_vetoes)."""
    veto = ["extended 25.0% above 50 EMA (max 20%)"]
    short = _call(dcfg, hclass="short", vetoes=veto, conviction=80.0, timing=80.0)
    long = _call(dcfg, hclass="long", vetoes=veto, conviction=80.0, timing=80.0)

    assert short["call"] == "AVOID"
    assert long["call"] != "AVOID"
    # waived, not hidden — the flag still has to be reported as context
    assert long["waived_vetoes"] == veto
    assert "not treated as blockers" in long["call_reason"]


def test_a_non_momentum_veto_still_blocks_a_long_horizon_call(dcfg):
    """The waiver is narrow: broken support is a business/structure problem,
    not a "it went up too fast" problem, and must still block."""
    res = _call(
        dcfg,
        hclass="long",
        vetoes=["sitting on weak/undefined support"],
        conviction=80.0,
    )
    assert res["call"] == "AVOID"
    assert res["waived_vetoes"] == []


def test_expiry_is_a_review_for_long_horizon_and_a_skip_for_short(dcfg):
    """A long thesis going stale means re-underwrite it, not discard it."""
    assert _call(dcfg, hclass="long", expired=True)["call"] == "REVIEW"
    assert _call(dcfg, hclass="short", expired=True)["call"] == "SKIP"


# ------------------------------------------------------------ the matrix -----


def test_conviction_veto_wins_over_every_score(dcfg):
    """Rule 1: a pledged promoter or an untradeable book isn't a cheaper
    opportunity — it's not ownable, and no score may override that."""
    res = _call(
        dcfg,
        conviction=0.0,
        timing=100.0,
        conviction_veto="promoter pledge at 31.0% of holding.",
        in_zone=True,
    )
    assert res["call"] == "SKIP"
    assert "No score can override" in res["call_reason"]


def test_a_held_position_short_circuits_the_whole_buy_side_matrix(dcfg):
    """Rule 2: whatever the score says, something already owned gets the
    position rulebook's answer — never a buy call."""
    res = _call(
        dcfg,
        conviction=95.0,
        timing=95.0,
        in_zone=True,
        position_call=("SELL", "You already hold this. Position rulebook says EXIT."),
    )
    assert res["call"] == "SELL"
    assert res["call"] not in BUY_SIDE_CALLS


def test_already_achieved_target_is_booked(dcfg):
    res = _call(dcfg, health="Already achieved target")
    assert res["call"] == "BOOKED"


def test_below_min_conviction_is_a_skip_at_any_price(dcfg):
    floor = float(dcfg.reco_analyzer.decision.min_conviction)
    res = _call(dcfg, conviction=floor - 1, timing=100.0, in_zone=True)
    assert res["call"] == "SKIP"
    assert "no entry price makes a weak business worth owning" in res["call_reason"]


def test_buy_now_needs_both_the_score_and_the_zone(dcfg):
    d = dcfg.reco_analyzer.decision
    assert _call(dcfg, conviction=90.0, timing=90.0, in_zone=True)["call"] == "BUY NOW"
    # same score, out of zone -> not a BUY NOW
    assert _call(dcfg, conviction=90.0, timing=90.0, in_zone=False)["call"] != "BUY NOW"
    assert float(d.buy_now) > 0


def test_high_conviction_out_of_zone_long_horizon_buys_in_parts(dcfg):
    """The conviction investor's answer to a price that never comes back:
    buy gradually rather than wait forever."""
    res = _call(
        dcfg,
        conviction=85.0,
        timing=40.0,
        hclass="long",
        in_zone=False,
        gain_pct=22.0,
    )
    assert res["call"] == "BUY IN PARTS"
    assert str(int(dcfg.reco_analyzer.decision.tranche_count)) in res["call_reason"]


def test_wait_always_carries_a_price_to_wait_for(dcfg):
    """"Wait for a dip" is unactionable. A WAIT must name a number."""
    res = _call(dcfg, conviction=65.0, timing=30.0, in_zone=False, zone_hi=1712.0)
    assert res["call"] == "WAIT"
    assert res["wait_for_price"] == 1712.0
    assert "1,712" in res["call_reason"]


def test_middling_scores_land_on_watch_and_weak_ones_on_skip(dcfg):
    d = dcfg.reco_analyzer.decision
    watch = _call(dcfg, conviction=55.0, timing=58.0, in_zone=False)
    assert watch["call"] == "WATCH"
    assert watch["decision_score"] >= float(d.watch)

    weak = _call(dcfg, conviction=46.0, timing=20.0, in_zone=False)
    assert weak["call"] == "SKIP"


def test_every_call_the_matrix_emits_is_in_the_declared_order(dcfg):
    """CALL_ORDER drives the UI grouping — a call missing from it would render
    nowhere."""
    emitted = {
        _call(dcfg, conviction=0.0, conviction_veto="x")["call"],
        _call(dcfg, position_call=("HOLD", "held"))["call"],
        _call(dcfg, health="Already achieved target")["call"],
        _call(dcfg, hclass="long", expired=True)["call"],
        _call(dcfg, expired=True)["call"],
        _call(dcfg, vetoes=["sitting on weak/undefined support"])["call"],
        _call(dcfg, conviction=10.0)["call"],
        _call(dcfg, conviction=90.0, timing=90.0, in_zone=True)["call"],
        _call(dcfg, conviction=85.0, timing=40.0, hclass="long", in_zone=False)["call"],
        _call(dcfg, conviction=65.0, timing=30.0, in_zone=False)["call"],
        _call(dcfg, conviction=55.0, timing=58.0, in_zone=False)["call"],
    }
    assert emitted <= set(CALL_ORDER)
    assert len(emitted) >= 8  # the branches are genuinely distinct, not aliases


# ------------------------------------------------------------------ sizing ---


def test_only_buy_side_calls_are_sized(dcfg):
    for call in CALL_ORDER:
        sized = size_for_call(call, "short", 500.0, 470.0, dcfg)
        if call in BUY_SIDE_CALLS:
            assert sized is not None and sized["qty"] > 0, call
        else:
            assert sized is None, call


def test_buy_in_parts_splits_the_position_into_tranches(dcfg):
    sized = size_for_call("BUY IN PARTS", "long", 500.0, 470.0, dcfg)
    tranches = int(dcfg.reco_analyzer.decision.tranche_count)
    assert sized["tranches"] == tranches
    assert sized["qty_per_tranche"] == sized["qty"] // tranches
    assert sized["book"] == "core"


def test_long_horizon_sizing_falls_back_to_the_whole_pool_when_core_is_unset(dcfg):
    """core_capital ships unset, so _capital_for_book("core") returns 0.0.
    Sizing off that would tell the user to buy zero shares of their highest
    conviction name purely because they never split their capital."""
    assert float(dcfg.risk_engine.get("core_capital") or 0.0) == 0.0
    assert capital_for_call("long", dcfg) == float(dcfg.risk_engine.capital)
    sized = size_for_call("BUY NOW", "long", 500.0, 470.0, dcfg)
    assert sized["qty"] > 0


def test_an_explicit_core_pool_is_used_when_the_user_sets_one():
    cfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "risk_engine": {"core_capital": 250000, "trading_capital": 750000},
        }
    )
    assert capital_for_call("long", cfg) == 250000.0
    assert capital_for_call("short", cfg) == 750000.0


# -------------------------------------------------------- position mapping ---


def test_position_verdicts_map_onto_retail_verbs_without_inventing_a_rulebook():
    assert map_position_verdict("EXIT") == "SELL"
    assert map_position_verdict("BOOK HALF") == "BOOK PARTIAL"
    assert map_position_verdict("BOOK") == "BOOK PARTIAL"
    assert map_position_verdict("REDUCE") == "BOOK PARTIAL"
    assert map_position_verdict("HOLD") == "HOLD"
    assert map_position_verdict("WARN") == "HOLD"
    assert map_position_verdict("MOVE STOP TO ENTRY") == "HOLD"
    # an unknown verdict must degrade to "do nothing", never to a buy or sell
    assert map_position_verdict("SOMETHING NEW") == "HOLD"


# ----------------------------------------------------------- changed feed ----


def test_changed_is_none_on_a_first_run_and_when_nothing_moved():
    assert build_changed(None, "BUY NOW", 70.0, "2026-08-05") is None
    assert build_changed([], "BUY NOW", 70.0, "2026-08-05") is None
    same = [{"as_of": "2026-08-01", "call": "BUY NOW", "conviction": 70.0}]
    assert build_changed(same, "BUY NOW", 70.0, "2026-08-05") is None


def test_changed_reports_the_transition_and_names_the_driver():
    hist = [{"as_of": "2026-08-01", "call": "WAIT", "conviction": 62.0}]
    moved = build_changed(hist, "BUY NOW", 80.0, "2026-08-05")
    assert moved["from"] == "WAIT" and moved["to"] == "BUY NOW"
    assert moved["since"] == "2026-08-01"
    assert "business score moved +18" in moved["driver"]

    # conviction flat -> the change came from price/timing, and says so
    price_led = build_changed(hist, "BUY NOW", 63.0, "2026-08-05")
    assert "change in price/timing" in price_led["driver"]


def test_changed_skips_snapshots_written_before_this_feature_existed():
    """Pre-existing timelines have no `call` key. Those are "no comparable
    prior", not a change from None."""
    legacy = [{"as_of": "2026-07-01", "overall": 71.0, "verdict": "Buy"}]
    assert build_changed(legacy, "BUY NOW", 70.0, "2026-08-05") is None


def test_changed_ignores_a_same_day_rerun_of_the_same_snapshot():
    """record_snapshot replaces same-as_of entries, but a re-analysis within
    one session can still see its own snapshot in history — it must not diff
    against itself."""
    hist = [
        {"as_of": "2026-08-01", "call": "WAIT", "conviction": 60.0},
        {"as_of": "2026-08-05", "call": "BUY NOW", "conviction": 80.0},
    ]
    res = build_changed(hist, "BUY NOW", 80.0, "2026-08-05")
    assert res["from"] == "WAIT" and res["since"] == "2026-08-01"


def test_every_branch_emits_a_short_number_free_headline(dcfg):
    """Tier 1 shows `call_headline`, not `call_reason`. A reader who only
    reacts to buy/sell/hold must never be handed "conviction 66/100, timing
    86/100" as their primary cue — that belongs under "Why?". Every branch of
    the matrix has to supply one, and none of them may carry a score."""
    branches = [
        dict(conviction=0.0, conviction_veto="promoter pledge at 31%."),
        dict(position_call=("SELL", "held")),
        dict(health="Already achieved target"),
        dict(hclass="long", expired=True),
        dict(expired=True),
        dict(vetoes=["sitting on weak/undefined support"]),
        dict(conviction=10.0),
        dict(conviction=90.0, timing=90.0),
        dict(conviction=85.0, timing=40.0, hclass="long", in_zone=False),
        dict(conviction=65.0, timing=30.0, in_zone=False),
        dict(conviction=55.0, timing=58.0, in_zone=False),
        dict(conviction=46.0, timing=20.0, in_zone=False),
    ]
    for kw in branches:
        res = _call(dcfg, **kw)
        headline = res["call_headline"]
        assert headline, f"{res['call']} has no headline ({kw})"
        assert "/100" not in headline, f"{res['call']} headline leaks a score: {headline}"
        assert len(headline) <= 80, f"{res['call']} headline is not short: {headline}"
        assert headline.endswith("."), headline
        # the numeric explanation must still exist, just not in the headline
        assert res["call_reason"] and res["call_reason"] != headline


def test_the_veto_reason_still_names_what_actually_blocked_it(dcfg):
    """The headline is deliberately generic ("Not worth owning at any price"),
    so the detailed reason has to keep the specific cause — otherwise the veto
    becomes unexplainable."""
    res = _call(dcfg, conviction=0.0, conviction_veto="promoter pledge at 31.0%.")
    assert "promoter pledge at 31.0%" in res["call_reason"]
    assert "No score can override" in res["call_reason"]
