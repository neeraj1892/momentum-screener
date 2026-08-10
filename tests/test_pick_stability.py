"""Pick stability across scans.

The screener SHOULD change its picks when prices move. It should not change
them when nothing about the stocks has changed. Three measured mechanisms made
it do the latter:

1. Relative strength is percentile-ranked against whichever symbols loaded that
   run — dropping 3 of 40 symbols moved the composite score of all 37
   survivors.
2. The price cache was keyed on ticker+lookback with no date under a 12h TTL,
   and the fetch window was anchored to `datetime.now()`, so one scan could mix
   bars cached last night with bars fetched minutes ago over different-length
   windows.
3. The top-N cutoff was decided below the model's resolution: 23 of 39 adjacent
   rank pairs sat closer together than the drift in (1), and 2 were exact ties
   broken by alphabetical symbol order.
"""

from datetime import datetime

import pandas as pd
import pytest

from screener.config import load_config
from screener.data.yfinance_provider import _last_completed_session
from screener.pipeline import _align_to_as_of, _resolve_as_of, run_scan
from screener.reporting.churn import diff_scans
from screener.scoring.scorer import composite_score
from screener.scoring.services import RankingService
from tests.conftest import make_bull_benchmark, make_uptrend
from tests.test_regime_value import ModeStub

SYMBOLS = ["RELIANCE", "WIPRO", "TCS", "INFY"]


def _cfg(**overrides):
    base = {"universe": {"refresh_constituents": False}}
    base.update(overrides)
    return load_config(overrides=base)


# -- as-of pinning ---------------------------------------------------------


def test_scan_records_the_as_of_it_is_pinned_to():
    res = run_scan(ModeStub(make_bull_benchmark()), _cfg(), symbols=SYMBOLS)
    assert res.as_of == "2026-07-31"


def test_every_scored_symbol_ends_on_the_scan_as_of():
    stub = ModeStub(make_bull_benchmark())
    res = run_scan(stub, _cfg(), symbols=SYMBOLS)
    for cand in res.candidates:
        assert cand["trade_plan"]["as_of"] == res.as_of


def test_stale_symbol_is_excluded_with_a_named_reason_not_scored():
    """A symbol whose cache entry stopped two sessions ago would otherwise have
    its relative strength measured over a different window than its peers."""
    stub = ModeStub(make_bull_benchmark())
    stub.data["WIPRO"] = make_uptrend(seed=10).iloc[:-2]
    res = run_scan(stub, _cfg(), symbols=SYMBOLS)

    stale = [e for e in res.errors if e.get("stage") == "stale_history"]
    assert [e["symbol"] for e in stale] == ["WIPRO"]
    assert "stale cache entry" in stale[0]["error"]
    assert "WIPRO" not in {c["symbol"] for c in res.candidates}


def test_bars_past_the_as_of_are_truncated_not_scored():
    """An in-progress session on a symbol fetched later than the benchmark."""
    df = make_uptrend(seed=7)
    extra = df.iloc[[-1]].copy()
    extra.index = [df.index[-1] + pd.Timedelta(days=1)]
    aligned, stale = _align_to_as_of(pd.concat([df, extra]), df.index[-1])
    assert stale is None
    assert aligned.index[-1] == df.index[-1]
    assert len(aligned) == len(df)


def test_align_reports_empty_history():
    _, stale = _align_to_as_of(pd.DataFrame(), pd.Timestamp("2026-07-31"))
    assert stale == "empty history"


# -- as-of resolution (index-leads-equities EOD skew) ----------------------


def _frame_ending(last: str, n: int = 5) -> pd.DataFrame:
    idx = pd.bdate_range(end=last, periods=n)
    return pd.DataFrame({"close": range(n)}, index=idx)


def test_resolve_as_of_steps_back_when_index_leads_equities():
    # Benchmark reached 08-06 but a third of equities only reach 08-05 (Yahoo
    # posts index EOD first). as_of steps back to the shared 08-05 so the
    # laggards are kept, not culled.
    bench = _frame_ending("2026-08-06")
    hist = {f"F{i}": _frame_ending("2026-08-06") for i in range(486)}
    hist.update({f"L{i}": _frame_ending("2026-08-05") for i in range(256)})
    as_of = _resolve_as_of(bench, hist, 0.85)
    assert str(as_of.date()) == "2026-08-05"


def test_resolve_as_of_keeps_benchmark_date_when_broadly_fresh():
    # Only a tiny minority lag -> coverage at the fresh date stays high, so
    # as_of holds at the benchmark and the stragglers drop normally.
    bench = _frame_ending("2026-08-06")
    hist = {f"F{i}": _frame_ending("2026-08-06") for i in range(740)}
    hist.update({"S1": _frame_ending("2026-08-05"), "S2": _frame_ending("2026-08-05")})
    as_of = _resolve_as_of(bench, hist, 0.85)
    assert str(as_of.date()) == "2026-08-06"


def test_resolve_as_of_never_steps_back_more_than_one_session():
    # A symbol two sessions stale is genuine staleness, not the EOD skew:
    # as_of must not step back past the benchmark's prior bar.
    bench = _frame_ending("2026-08-06")
    hist = {"OLD": _frame_ending("2026-08-04")}  # 2 sessions behind, 100% "coverage"
    as_of = _resolve_as_of(bench, hist, 0.85)
    assert str(as_of.date()) == "2026-08-06"


def test_rescanning_the_same_as_of_is_reproducible():
    """The headline guarantee: same as_of, same universe, same picks/scores."""
    cfg = _cfg()
    first = run_scan(ModeStub(make_bull_benchmark()), cfg, symbols=SYMBOLS)
    second = run_scan(ModeStub(make_bull_benchmark()), cfg, symbols=SYMBOLS)

    assert [c["symbol"] for c in first.candidates] == [
        c["symbol"] for c in second.candidates
    ]
    assert [c["score"]["total"] for c in first.candidates] == [
        c["score"]["total"] for c in second.candidates
    ]
    assert first.as_of == second.as_of


# -- the RS cohort ---------------------------------------------------------


def test_rs_cohort_composition_moves_every_symbols_score():
    """Documents the mechanism the as-of pinning exists to control: the
    reference set is the scored universe, so changing its membership re-scores
    stocks that did not change. Not a bug in itself (IBD-style ranking is
    deliberate) — a bug when the membership varies for no reason."""
    cfg = load_config()
    bench = make_bull_benchmark()
    from screener.indicators.engine import compute_snapshot

    snaps = {
        f"S{s}": (
            df := make_uptrend(days=400, seed=s),
            compute_snapshot(df, bench, cfg),
        )
        for s in range(1, 21)
    }
    periods = list(cfg.momentum.rs_periods)

    def cohort(symbols):
        out = {p: [] for p in periods}
        for sym in symbols:
            for p in periods:
                rs = snaps[sym][1].get(f"rs_{p}d")
                if rs is not None and rs == rs:
                    out[p].append(rs)
        return out

    fund = {"roe": 18, "debt_to_equity": 0.3, "sales_growth": 12}
    everyone = list(snaps)
    fewer = everyone[:-3]

    def score(sym, universe):
        df, snap = snaps[sym]
        return composite_score(df, snap, fund, "IT", cfg, None, universe)["total"]

    full = cohort(everyone)
    shrunk = cohort(fewer)
    moved = [s for s in fewer if score(s, full) != score(s, shrunk)]
    assert moved, "expected the cohort to affect scores"


def test_scan_records_its_rs_cohort_size():
    cfg = _cfg(scoring={"min_universe_for_percentile_rank": 2})
    res = run_scan(ModeStub(make_bull_benchmark()), cfg, symbols=SYMBOLS)
    assert res.rs_cohort_size == len(res.narrative_index) or res.rs_cohort_size > 0


# -- tie bands and incumbency ---------------------------------------------


def _cand(symbol, total, confidence=70.0, mode="momentum"):
    return {
        "symbol": symbol,
        "mode": mode,
        "confidence": confidence,
        "score": {"total": total, "components": {"trend": total}},
    }


def test_tie_epsilon_zero_preserves_the_original_ordering():
    cands = [_cand("BBB", 80.0), _cand("AAA", 80.0), _cand("CCC", 90.0)]
    ranked = RankingService.rank_candidates(cands)
    assert [c["symbol"] for c in ranked] == ["CCC", "AAA", "BBB"]
    assert all("tied_with" not in c for c in ranked)


def test_within_epsilon_candidates_are_marked_tied():
    cands = [_cand("AAA", 80.4), _cand("BBB", 80.0), _cand("CCC", 70.0)]
    ranked = RankingService.rank_candidates(cands, tie_epsilon=0.5)
    tied = {c["symbol"]: c.get("tied_with") for c in ranked}
    assert tied["AAA"] == ["BBB"]
    assert tied["BBB"] == ["AAA"]
    assert tied["CCC"] is None


def test_incumbent_holds_its_place_against_a_tied_challenger():
    """Stops the churn: BBB is 0.4 ahead, which is inside the band, so the
    incumbent AAA is not displaced by a difference the model cannot resolve."""
    cands = [_cand("AAA", 80.0), _cand("BBB", 80.4)]
    ranked = RankingService.rank_candidates(
        cands, tie_epsilon=0.5, incumbents=frozenset({"AAA"})
    )
    assert [c["symbol"] for c in ranked] == ["AAA", "BBB"]


def test_a_genuinely_better_candidate_still_wins_past_the_band():
    cands = [_cand("AAA", 80.0), _cand("BBB", 84.0)]
    ranked = RankingService.rank_candidates(
        cands, tie_epsilon=0.5, incumbents=frozenset({"AAA"})
    )
    assert [c["symbol"] for c in ranked] == ["BBB", "AAA"]


def test_incumbency_is_opt_in_so_stateless_callers_are_unaffected():
    """backtest/ and calibration.py must stay stateless — passing incumbents
    there would let a scan's own history leak into its own validation."""
    cands = [_cand("AAA", 80.0), _cand("BBB", 80.4)]
    ranked = RankingService.rank_candidates(cands, tie_epsilon=0.5)
    assert [c["symbol"] for c in ranked] == ["BBB", "AAA"]


def test_favored_mode_still_ranks_first_with_tie_bands_on():
    cands = [_cand("AAA", 90.0, mode="value"), _cand("BBB", 80.0, mode="momentum")]
    ranked = RankingService.rank_candidates(
        cands, favored_mode="momentum", tie_epsilon=0.5
    )
    assert ranked[0]["symbol"] == "BBB"


def test_backtest_and_calibration_do_not_pass_incumbents():
    """Enforced by reading the source, because the failure is silent."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for rel in ("screener/backtest/engine.py", "screener/calibration.py"):
        assert "incumbents" not in (root / rel).read_text(encoding="utf-8"), rel


# -- churn attribution ----------------------------------------------------


def _scan(as_of, symbols, cohort=100, totals=None):
    totals = totals or {}
    return {
        "as_of": as_of,
        "rs_cohort_size": cohort,
        "candidates": [_cand(s, totals.get(s, 80.0)) for s in symbols],
    }


def test_churn_diff_reports_no_change_when_picks_match():
    scan = _scan("2026-07-31", ["AAA", "BBB"])
    diff = diff_scans(scan, scan)
    assert diff["entered"] == [] and diff["exited"] == []
    assert diff["note"] == "picks unchanged"
    assert diff["unexplained_by_price"] is False


def test_churn_diff_names_entries_and_exits():
    before = _scan("2026-07-30", ["AAA", "BBB"])
    after = _scan("2026-07-31", ["AAA", "CCC"])
    diff = diff_scans(before, after)
    assert [e["symbol"] for e in diff["entered"]] == ["CCC"]
    assert [e["symbol"] for e in diff["exited"]] == ["BBB"]
    assert diff["retained"] == ["AAA"]


def test_same_as_of_churn_is_flagged_as_not_explained_by_price():
    """This is the case the user reported: a fresh scan, same day, different
    picks. Prices are identical by construction, so it is ours to explain."""
    before = _scan("2026-07-31", ["AAA", "BBB"], cohort=100)
    after = _scan("2026-07-31", ["AAA", "CCC"], cohort=97)
    diff = diff_scans(before, after)
    assert diff["same_as_of"] is True
    assert diff["unexplained_by_price"] is True
    assert diff["cohort_changed"] is True
    assert "not explained by price" in diff["note"]
    assert "cohort" in diff["note"]


def test_different_as_of_churn_is_attributed_to_price():
    before = _scan("2026-07-30", ["AAA"])
    after = _scan("2026-07-31", ["BBB"])
    diff = diff_scans(before, after)
    assert diff["unexplained_by_price"] is False
    assert "price movement explains it" in diff["note"]


def test_churn_diff_attributes_a_swap_to_component_deltas():
    before = {
        "as_of": "2026-07-30",
        "rs_cohort_size": 100,
        "candidates": [
            {
                "symbol": "AAA",
                "mode": "momentum",
                "confidence": 70,
                "score": {
                    "total": 80.0,
                    "components": {"trend": 80.0, "momentum": 60.0},
                },
            },
            {
                "symbol": "BBB",
                "mode": "momentum",
                "confidence": 70,
                "score": {
                    "total": 70.0,
                    "components": {"trend": 70.0, "momentum": 50.0},
                },
            },
        ],
    }
    after = {
        "as_of": "2026-07-31",
        "rs_cohort_size": 100,
        "candidates": [
            {
                "symbol": "BBB",
                "mode": "momentum",
                "confidence": 70,
                "score": {
                    "total": 85.0,
                    "components": {"trend": 70.0, "momentum": 90.0},
                },
            },
        ],
    }
    diff = diff_scans(before, after, top_n=1)
    entered = diff["entered"][0]
    assert entered["symbol"] == "BBB"
    assert entered["was_scored_before"] is True
    assert entered["component_deltas"][0] == {
        "component": "momentum",
        "before": 50.0,
        "after": 90.0,
        "delta": 40.0,
    }


def test_churn_diff_handles_a_first_ever_scan():
    diff = diff_scans(None, _scan("2026-07-31", ["AAA"]))
    assert diff["retained"] == ["AAA"]
    assert diff["note"] == "no prior scan to compare against"


# -- provider session resolution -----------------------------------------


@pytest.mark.parametrize(
    "now,expected",
    [
        # after the 15:30 close -> today
        (datetime(2026, 7, 31, 16, 0), "2026-07-31"),
        # before the close -> the previous weekday
        (datetime(2026, 7, 31, 9, 0), "2026-07-30"),
        # Saturday -> back to Friday
        (datetime(2026, 8, 1, 16, 0), "2026-07-31"),
        # Sunday -> back to Friday
        (datetime(2026, 8, 2, 16, 0), "2026-07-31"),
        # Monday pre-open -> the previous Friday, not Sunday
        (datetime(2026, 8, 3, 9, 0), "2026-07-31"),
    ],
)
def test_last_completed_session(now, expected):
    assert _last_completed_session("15:30", now=now) == expected


def test_price_cache_key_carries_the_session_date(tmp_path, monkeypatch):
    """Keyed only on ticker+lookback, two symbols fetched either side of the
    12h TTL silently belonged to different trading days."""
    import screener.data.yfinance_provider as mod

    monkeypatch.setattr(mod, "_last_completed_session", lambda *_a, **_k: "2026-07-31")
    frame = make_uptrend(seed=7)
    calls = []

    class _FakeYF:
        @staticmethod
        def download(ticker, **kwargs):
            calls.append(ticker)
            return frame.rename(columns={c: c.capitalize() for c in frame.columns})

    monkeypatch.setitem(__import__("sys").modules, "yfinance", _FakeYF)
    provider = mod.YFinanceProvider(cache_dir=tmp_path)
    provider.get_ohlcv("RELIANCE", 400)

    stems = [p.name for p in (tmp_path / "ohlcv").iterdir()]
    assert any("2026-07-31" in name for name in stems), stems
    # second call is served from the dated cache, not refetched
    provider.get_ohlcv("RELIANCE", 400)
    assert len(calls) == 1

    # plan 14: lookback is no longer in the cache key — a deeper request now
    # shares (refetches into) the SAME ticker+as_of file instead of getting
    # its own; the fixed-frame fake here doesn't cover 2500 days, so this
    # still refetches, but into one file, not two.
    provider.get_ohlcv("RELIANCE", 2500)
    assert len(calls) == 2
    assert len([p for p in (tmp_path / "ohlcv").iterdir()]) == 1


def test_in_progress_session_is_dropped_from_fetched_history(tmp_path, monkeypatch):
    """An intraday partial candle shifts every indicator, so the same scan run
    before and after the close disagreed."""
    import screener.data.yfinance_provider as mod

    frame = make_uptrend(seed=7)
    partial = frame.iloc[[-1]].copy()
    partial.index = [frame.index[-1] + pd.Timedelta(days=1)]
    with_partial = pd.concat([frame, partial])
    monkeypatch.setattr(
        mod, "_last_completed_session", lambda *_a, **_k: str(frame.index[-1].date())
    )

    class _FakeYF:
        @staticmethod
        def download(ticker, **kwargs):
            return with_partial.rename(
                columns={c: c.capitalize() for c in with_partial.columns}
            )

    monkeypatch.setitem(__import__("sys").modules, "yfinance", _FakeYF)
    out = mod.YFinanceProvider(cache_dir=tmp_path).get_ohlcv("RELIANCE", 400)
    assert out.index[-1] == frame.index[-1]
    # plan 14: the provider now always tail-slices to the requested
    # last-N-calendar-day window (needed so a deep shared cache still returns
    # exactly what a direct N-day fetch would) — compare against that same
    # slice of the un-partialed frame, not its full (trading-day) length.
    want_start = pd.Timestamp(frame.index[-1]) - pd.Timedelta(days=400)
    assert len(out) == len(frame.loc[want_start:])
