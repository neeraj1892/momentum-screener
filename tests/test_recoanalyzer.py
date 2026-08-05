import json

import pandas as pd
import pytest

from screener.config import load_config
from screener.recoanalyzer.engine import RecommendationAnalyzer, build_analytics
from screener.recoanalyzer.models import (
    Recommendation,
    from_record,
    make_id,
    normalize_type,
)
from screener.recoanalyzer.repository import ImportDisabled, RecommendationRepository
from tests.test_platform import StubProvider
from tests.test_earnings_flag import QuarterlyStubProvider
from tests.conftest import make_bear_benchmark, make_bull_benchmark


@pytest.fixture
def rcfg(tmp_path):
    return load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "reco_analyzer": {"store_file": str(tmp_path / "recos.json")},
            "calibration": {"file": str(tmp_path / "nocal.json")},
        }
    )


@pytest.fixture
def repo(rcfg):
    return RecommendationRepository(rcfg)


def _rec(**kw):
    base = dict(
        service="AlphaTips",
        stock="Reliance",
        symbol="RELIANCE",
        date="2026-07-01",
        rec_type="buy",
        entry=560.0,
    )
    base.update(kw)
    return Recommendation(**base)


# ------------------------------------------------------------------ models ---


def test_normalize_type():
    assert normalize_type("BUY") == "buy"
    assert normalize_type("Long_Term") == "long term"
    assert normalize_type("positional") == "swing"
    with pytest.raises(ValueError):
        normalize_type("moonshot")


def test_from_record_flexible_headers():
    rec = from_record(
        {
            "Service Name": "GrowthGuru",
            "NSE Symbol": "tcs",
            "Recommendation Date": "2026-06-15",
            "Recommendation Type": "Accumulate",
            "Suggested Entry": "3500",
            "Target Price": 3900,
            "SL": 3300,
            "Remarks": "quarterly play",
        }
    )
    assert rec.symbol == "TCS" and rec.rec_type == "accumulate"
    assert rec.entry == 3500.0 and rec.target == 3900.0 and rec.stop_loss == 3300.0
    assert rec.notes == "quarterly play"


def test_from_record_requires_fields():
    with pytest.raises(ValueError):
        from_record({"symbol": "TCS", "date": "2026-01-01", "entry": 100})  # no service
    with pytest.raises(ValueError):
        from_record({"service": "X", "date": "2026-01-01", "entry": 100})  # no symbol


# -------------------------------------------------------------- repository ---


def test_repo_roundtrip_and_dedupe(repo):
    repo.add(_rec())
    repo.add(_rec(entry=565.0))  # same id -> replaces, keeps history
    recs = repo.all()
    assert len(recs) == 1 and recs[0].entry == 565.0
    assert repo.remove(recs[0].id)
    assert repo.all() == []


def test_repo_import_via_pipeline(rcfg, repo, tmp_path):
    """Legacy repo.import_* methods were removed (one import path);
    imports flow through the pipeline into the same repository."""
    from screener.recoanalyzer.importer.learning import MappingStore
    from screener.recoanalyzer.importer.pipeline import ImportPipeline
    from screener.recoanalyzer.importer.sources import TextSource

    pipe = ImportPipeline(rcfg, repo, store=MappingStore(path=tmp_path / "l.json"))
    csv = (
        "service,symbol,date,type,entry,target,stop\n"
        "AlphaTips,RELIANCE,2026-07-01,buy,560,610,530\n"
        "AlphaTips,TCS,2026-07-05,accumulate,3500,,\n"
    )
    result = pipe.import_all(TextSource(csv, "csv"))
    assert result["commit"]["imported"] == 2
    assert len(repo.all()) == 2
    assert not hasattr(repo, "import_csv")  # legacy path is gone


# ------------------------------------------------------------------ engine ---


def _analyze(rcfg, repo, bench=None):
    stub = StubProvider(bench=bench)
    analyzer = RecommendationAnalyzer(rcfg, provider_override=stub)
    return analyzer.analyze(repo)


def test_analysis_end_to_end_and_deterministic(rcfg, repo):
    hist = StubProvider().data["RELIANCE"]
    entry = float(hist["close"].iloc[-15])
    repo.add(_rec(entry=round(entry, 2), date="2026-06-01"))
    r1 = _analyze(rcfg, repo)
    r2 = _analyze(rcfg, repo)
    a, b = r1["results"][0], r2["results"][0]
    assert a["scores"] == b["scores"]  # reproducible
    assert a["status"] == "ok"
    assert set(a["scores"]["components"]) == {
        "technical",
        "momentum",
        "volume",
        "relative_strength",
        "fundamentals",
        "volatility",
        "risk",
        "sector",
        "market_compatibility",
        "earnings",
    }
    assert a["scores"]["factor_contributions"]
    assert a["verdict"] in (
        "Strong Buy",
        "Buy",
        "Accumulate",
        "Watchlist",
        "Wait for Pullback",
        "Too Late",
        "Avoid",
        "Expired",
    )
    assert a["timeline"]["age_days"] > 0
    assert a["entry_validation"]["reward_risk"] > 0


def test_source_never_affects_score(rcfg, repo):
    """Identical recommendations from two services must score identically."""
    hist = StubProvider().data["RELIANCE"]
    entry = round(float(hist["close"].iloc[-10]), 2)
    repo.add(_rec(service="FancyPremiumService", entry=entry))
    repo.add(_rec(service="FreeTelegramTips", entry=entry))
    report = _analyze(rcfg, repo)
    ok = [r for r in report["results"] if r["status"] == "ok"]
    assert len(ok) == 2
    assert ok[0]["scores"] == ok[1]["scores"]
    assert ok[0]["verdict"] == ok[1]["verdict"]


class _DetailedStubProvider(StubProvider):
    """Same prices/fundamentals as StubProvider, plus the three quarterly/
    annual statements plan 11 step 30 wires up — full fundamental_coverage_pct."""

    capabilities = frozenset({"eod_prices", "fundamentals_basic", "fundamentals_detailed"})

    def get_quarterly_financials(self, s):
        return {
            "Total Revenue": {"2026-06-30": 120.0, "2025-06-30": 100.0},
            "Net Income": {"2026-06-30": 20.0, "2025-06-30": 15.0},
        }

    def get_quarterly_balance_sheet(self, s):
        return {
            "Stockholders Equity": {"2026-06-30": 500.0},
            "Total Debt": {"2026-06-30": 100.0},
        }

    def get_quarterly_cashflow(self, s):
        return {"Operating Cash Flow": {"2026-06-30": 25.0}}

    def get_cashflow(self, s):
        return {"Operating Cash Flow": {"2026-03-31": 90.0}}


def test_confidence_reflects_fundamental_coverage(tmp_path):
    """Plan 11 step 30: confidence must be partly a function of
    fundamental_coverage_pct, not a pure restatement of the overall score.
    Two otherwise-identical analyses (same prices, same basic fundamentals,
    same component scores) differing only in whether the provider supplies
    the detailed statements must report different coverage AND confidence."""
    cfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "reco_analyzer": {
                "store_file": str(tmp_path / "recos.json"),
                "flags": {"analysis_quarterly_results": False},
            },
            "calibration": {"file": str(tmp_path / "nocal.json")},
            # isolate the coverage effect: no EPS-correction side channel
            "fundamentals": {"correct_eps_from_quarterly": False},
        }
    )
    repo = RecommendationRepository(cfg)
    entry = round(float(StubProvider().data["RELIANCE"].close.iloc[-15]), 2)
    repo.add(_rec(entry=entry, date="2026-06-01"))

    basic_report = RecommendationAnalyzer(
        cfg, provider_override=StubProvider()
    ).analyze(repo)
    detailed_report = RecommendationAnalyzer(
        cfg, provider_override=_DetailedStubProvider()
    ).analyze(repo)

    r_basic = basic_report["results"][0]
    r_detailed = detailed_report["results"][0]
    assert r_basic["scores"]["fundamental_coverage_pct"] == 0.0
    assert r_detailed["scores"]["fundamental_coverage_pct"] == 100.0
    # component scores (and hence `overall`) are unaffected by coverage
    assert r_basic["scores"]["components"] == r_detailed["scores"]["components"]
    assert r_detailed["scores"]["confidence"] > r_basic["scores"]["confidence"]


def test_earnings_trend_score_winsorizes_and_weights_profit_over_revenue():
    """Plan 11 step 33: a margin collapse (deeply negative profit growth)
    alongside base-effect-inflated revenue growth must NOT average out to
    a falsely healthy positive score."""
    from screener.recoanalyzer.engine import _earnings_trend_score

    # Naive (rev+profit)/2 would read +20 (healthy); the fix must not.
    collapse = _earnings_trend_score({"revenue_yoy_pct": 80.0, "profit_yoy_pct": -40.0})
    assert collapse < 50.0

    # A genuinely healthy quarter (both positive, unremarkable magnitude)
    # still scores above neutral.
    healthy = _earnings_trend_score({"revenue_yoy_pct": 12.0, "profit_yoy_pct": 15.0})
    assert healthy > 50.0

    # An extreme single-quarter outlier (e.g. a low prior-year base) must
    # not swing the score far beyond what a merely-strong quarter would —
    # winsorizing caps its influence.
    extreme = _earnings_trend_score({"revenue_yoy_pct": 12.0, "profit_yoy_pct": 500.0})
    capped_equivalent = _earnings_trend_score({"revenue_yoy_pct": 12.0, "profit_yoy_pct": 50.0})
    assert extreme == capped_equivalent


class _ValuationStubProvider(StubProvider):
    """Fixed trailing EPS + a long, steadily-rising RELIANCE price history
    whose own 90th-percentile PE (proxy = price / trailing EPS) sits well
    below a target price's implied multiple — plan 11 step 31's
    acceptance fixture (60x implied vs. ~25x historical ceiling)."""

    def __init__(self, bench=None):
        super().__init__(bench)
        closes = [200.0 + 300.0 * i / 299 for i in range(300)]  # 200 -> 500
        idx = pd.bdate_range(end="2026-07-31", periods=300)
        self.data["RELIANCE"] = pd.DataFrame(
            {
                "open": closes,
                "high": [c * 1.01 for c in closes],
                "low": [c * 0.99 for c in closes],
                "close": closes,
                "volume": [1_000_000.0] * 300,
            },
            index=idx,
        )

    def get_fundamentals(self, s):
        fund = dict(super().get_fundamentals(s))
        fund["eps"] = 20.0  # current close 500 / 20 = 25x, the recent ceiling
        return fund


def test_implied_exit_multiple_flag_surfaces_explicit_pe(rcfg, repo):
    """Plan 11 step 31 acceptance: a target implying a 60x PE on a stock
    whose own historical 90th-percentile multiple is far lower (~25x) must
    surface a valuation flag naming the implied multiple explicitly — not
    a generic "expensive" label — and it must feed the veto-driven verdict."""
    repo.add(_rec(entry=480.0, target=1200.0, stop_loss=400.0))  # target = 60x @ EPS 20
    analyzer = RecommendationAnalyzer(rcfg, provider_override=_ValuationStubProvider())
    report = analyzer.analyze(repo)
    r = report["results"][0]
    val = r["valuation"]
    assert val["implied_exit_pe"] == pytest.approx(60.0)
    assert val["pe_percentile_own_history"] is not None
    p90 = val["pe_percentile_own_history"]["p90"]
    assert p90 < 30.0  # far below the 60x the target implies
    assert val["valuation_flag"] is not None
    assert "60.0x" in val["valuation_flag"]
    assert f"{p90:.1f}x" in val["valuation_flag"]
    assert any("60.0x PE" in v for v in r["risk_metrics"]["risk_vetoes"])


class _ResultsMissStubProvider(StubProvider):
    """A steady 4-quarter profit trend followed by a sharp miss, timed to
    land right before a negative price reaction — plan 11 step 33's
    acceptance fixture: a results miss that previously could not move
    health status at all must now move it to Deteriorated."""

    capabilities = frozenset({"eod_prices", "fundamentals_basic", "fundamentals_detailed"})

    def __init__(self, bench=None):
        super().__init__(bench)
        n = 300
        drop_pos = n - 10
        idx = pd.bdate_range(end="2026-07-31", periods=n)
        closes = [500.0] * drop_pos + [425.0] * (n - drop_pos)  # -15% drop
        self.quarter_end_date = str(idx[drop_pos].date())
        self.data["RELIANCE"] = pd.DataFrame(
            {
                "open": closes,
                "high": [c * 1.005 for c in closes],
                "low": [c * 0.995 for c in closes],
                "close": closes,
                "volume": [1_000_000.0] * n,
            },
            index=idx,
        )

    def get_quarterly_financials(self, s):
        return {
            "Net Income": {
                "2025-09-30": 100.0,
                "2025-12-31": 110.0,
                "2026-03-31": 120.0,
                "2026-06-30": 130.0,
                self.quarter_end_date: 60.0,  # sharp miss vs. the steady +10/qtr trend
            }
        }


def test_results_miss_moves_health_to_deteriorated(rcfg):
    """Plan 11 step 33 acceptance: previously a results miss could not
    move a call's health status at all — the ladder was purely
    price/score-driven. A scripted miss (well below the 4-quarter trend
    extrapolation), confirmed by a negative price reaction, must now."""
    stub = _ResultsMissStubProvider()
    repo = RecommendationRepository(
        load_config(
            overrides={
                "universe": {"refresh_constituents": False},
                "reco_analyzer": {"store_file": "/tmp/does-not-matter-recos.json"},
                "calibration": {"file": "/tmp/does-not-matter-cal.json"},
            }
        )
    )
    # entry == current (post-drop) price so the OLD price/score-driven
    # Deteriorated rule's price condition doesn't also fire — isolating
    # attribution to the NEW earnings-miss branch.
    repo.add(_rec(entry=425.0, date="2026-07-01", target=None))
    analyzer = RecommendationAnalyzer(rcfg, provider_override=stub)
    report = analyzer.analyze(repo)
    r = report["results"][0]
    assert r["health"] == "Deteriorated"
    assert "trailing-trend" in r["health_reason"]
    assert r["earnings_surprise"]["surprise_pct"] < -15
    assert r["earnings_surprise"]["reaction_1d_pct"] < 0


def test_analysis_fii_dii_dimension_is_honest_about_activity(rcfg, repo):
    """Plan 11 step 34's honesty invariant: `analysis_fii_dii` must not
    claim "active" while producing nothing. When no provider supplies the
    capability, it must be reported inactive with a reason (pre-existing
    behavior). Now that `apply_fii_dii_tilt` is a real consumer, when the
    capability IS present, the claim is truthful: `report["regime"]`
    actually carries a non-"unknown" tilt derived from real flow data."""
    entry = round(float(StubProvider().data["RELIANCE"].close.iloc[-1]), 2)
    repo.add(_rec(entry=entry))

    # No provider supplies fii_dii_flows (nse explicitly disabled, and the
    # override primary StubProvider doesn't declare it either) -> the
    # dimension must NOT claim active.
    no_fii_cfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "reco_analyzer": {"store_file": rcfg.reco_analyzer.store_file},
            "calibration": {"file": rcfg.calibration.file},
            "providers": {"nse": {"enabled": False}},
        }
    )
    report = _analyze(no_fii_cfg, repo)
    dim = report["analysis_dimensions"]["analysis_fii_dii"]
    assert dim["enabled"] is False
    assert dim["reason"]

    # A provider that DOES supply fii_dii_flows with real data -> the
    # claim becomes truthful: report["regime"] shows a real tilt, not
    # "unknown" (proving the dimension isn't just flipped on cosmetically).
    class _FiiStub(StubProvider):
        capabilities = frozenset({"eod_prices", "fundamentals_basic", "fii_dii_flows"})

        def get_fii_dii_flows(self):
            return {"fii": {"buy": 500.0, "sell": 2500.0, "net": -2000.0}}

    analyzer = RecommendationAnalyzer(rcfg, provider_override=_FiiStub())
    report2 = analyzer.analyze(repo)
    dim2 = report2["analysis_dimensions"]["analysis_fii_dii"]
    assert dim2["enabled"] is True
    assert report2["regime"]["fii_dii_tilt"]["tilt"] == "bearish"


def test_reco_analyzer_volume_score_now_consumes_delivery_data(rcfg, repo):
    """Plan 11 step 34: volume_score previously omitted delivery % (and
    its trend) entirely in the Reco Analyzer — unlike the main scan
    pipeline's momentum strategy, which already passed it. A provider
    supplying strong, rising delivery must score higher than one with
    weak, falling delivery, all else held equal."""

    class _DeliveryStub(StubProvider):
        capabilities = frozenset({"eod_prices", "fundamentals_basic", "delivery_data"})

        def __init__(self, bench=None, pct=70.0, trend="rising"):
            super().__init__(bench)
            self._pct, self._trend = pct, trend

        def get_delivery_data(self, symbol):
            return {"date": "2026-08-01", "pct": self._pct, "trend": self._trend}

    entry = round(float(StubProvider().data["RELIANCE"].close.iloc[-1]), 2)
    repo.add(_rec(entry=entry))

    strong = RecommendationAnalyzer(
        rcfg, provider_override=_DeliveryStub(pct=80.0, trend="rising")
    ).analyze(repo)["results"][0]
    weak = RecommendationAnalyzer(
        rcfg, provider_override=_DeliveryStub(pct=10.0, trend="falling")
    ).analyze(repo)["results"][0]
    assert strong["scores"]["components"]["volume"] > weak["scores"]["components"]["volume"]


def test_promoter_pledge_p1_veto_fires_when_shareholding_csv_present(rcfg, repo, monkeypatch):
    """Plan 11 step 34, decision 5: the P1 pledge veto is dormant until
    shareholding.csv is provided — when it IS, a heavily-pledged promoter
    stake must veto the call (participates in the same Avoid-verdict path
    as every other risk flag)."""
    import screener.recoanalyzer.engine as engine_mod

    monkeypatch.setattr(
        engine_mod,
        "load_shareholding",
        lambda *a, **kw: {
            "RELIANCE": {"promoter_pct": 45.0, "pledged_pct": 40.0, "as_of": "2026-06-30"}
        },
    )
    entry = round(float(StubProvider().data["RELIANCE"].close.iloc[-1]), 2)
    repo.add(_rec(entry=entry))
    report = _analyze(rcfg, repo)
    r = report["results"][0]
    assert any("pledge" in v.lower() for v in r["risk_metrics"]["risk_vetoes"])
    assert r["shareholding"]["pledge_veto"] is not None
    assert r["verdict"] == "Avoid"


def test_promoter_pledge_dormant_without_shareholding_csv(rcfg, repo):
    """No shareholding.csv (the default, fresh-install state) -> the
    pledge veto never fires and no `shareholding` field is reported —
    dormant, not guessed."""
    entry = round(float(StubProvider().data["RELIANCE"].close.iloc[-1]), 2)
    repo.add(_rec(entry=entry))
    report = _analyze(rcfg, repo)
    r = report["results"][0]
    assert "shareholding" not in r
    assert not any("pledge" in v.lower() for v in r["risk_metrics"]["risk_vetoes"])


def test_sector_scored_once_and_unavailable_below_min_peer_count(rcfg, repo):
    """Regression: sector strength used to (a) blend into relative_strength
    AND score again standalone (double count), and (b) with few recos in a
    sector, "sector strength" was the symbol's own return vs Nifty
    (circular). A solo RELIANCE import (alone in Oil Gas & Consumable
    Fuels among these 4 stub symbols) must report sector unavailable
    (neutral 50), and every declared weight must be applied exactly once."""
    repo.add(_rec(entry=round(float(StubProvider().data["RELIANCE"].close.iloc[-1]), 2)))
    report = _analyze(rcfg, repo)
    r = report["results"][0]
    assert r["scores"]["components"]["sector"] == 50.0
    assert "unavailable" in r["component_reasons"]["sector"][0]
    assert sum(r["scores"]["weights"].values()) == pytest.approx(1.0)


def test_target_hit_and_stop_hit(rcfg, repo):
    hist = StubProvider().data["RELIANCE"]
    since = hist.loc[hist.index >= pd.Timestamp("2026-06-01")]
    high, low = float(since["high"].max()), float(since["low"].min())
    repo.add(
        _rec(service="A", date="2026-06-01", entry=low * 1.02, target=high * 0.95)
    )  # target already achieved
    repo.add(
        _rec(service="B", date="2026-06-01", entry=high * 0.99, target=high * 1.05)
    )
    report = _analyze(rcfg, repo)
    by_svc = {r["service"]: r for r in report["results"]}
    assert by_svc["A"]["health"] == "Already achieved target"
    assert by_svc["A"]["verdict"] == "Too Late"


def test_expired_recommendation(rcfg, repo):
    repo.add(_rec(rec_type="swing", date="2026-06-01"))  # 30-day shelf life
    report = _analyze(rcfg, repo)
    assert report["results"][0]["health"] == "Expired"
    assert report["results"][0]["verdict"] == "Expired"


def test_regime_compatibility_direction(rcfg, repo):
    """Momentum reco scores lower compat in Bear; value type higher."""
    hist = StubProvider().data["RELIANCE"]
    entry = round(float(hist["close"].iloc[-5]), 2)
    repo.add(_rec(service="M", rec_type="buy", entry=entry))
    repo.add(_rec(service="V", rec_type="long term", entry=entry))
    bull = _analyze(rcfg, repo, bench=make_bull_benchmark())
    bear = _analyze(rcfg, repo, bench=make_bear_benchmark())
    get = lambda rep, svc: [r for r in rep["results"] if r["service"] == svc][0][
        "scores"
    ]["components"]["market_compatibility"]
    assert get(bull, "M") > get(bear, "M")  # momentum penalized in bear
    assert get(bear, "V") > get(bull, "V")  # value rewarded in bear


def test_portfolio_fit_flags_duplicates(rcfg, repo):
    hist = StubProvider().data
    for svc, sym in (("A", "RELIANCE"), ("B", "WIPRO")):
        entry = round(float(hist[sym]["close"].iloc[-10]), 2)
        repo.add(_rec(service=svc, symbol=sym, stock=sym, entry=entry))
    report = _analyze(rcfg, repo)
    pf = report["portfolio_fit"]
    assert "shortlist" in pf and "correlation_flags" in pf
    assert isinstance(pf["duplicate_sector_exposure"], dict)


def test_timeline_history_recorded(rcfg, repo):
    hist = StubProvider().data["RELIANCE"]
    repo.add(_rec(entry=round(float(hist["close"].iloc[-10]), 2)))
    _analyze(rcfg, repo)
    rec = repo.all()[0]
    assert len(rec.history) == 1
    snap = rec.history[0]
    assert {
        "as_of",
        "overall",
        "health",
        "verdict",
        "current_price",
        "gain_pct",
        "regime",
    } <= set(snap)
    assert rec.price_at_reco is not None


def test_analytics_reporting_only(rcfg, repo):
    hist = StubProvider().data["RELIANCE"]
    repo.add(_rec(entry=round(float(hist["close"].iloc[-10]), 2)))
    _analyze(rcfg, repo)
    analytics = build_analytics(repo.all())
    assert "AlphaTips" in analytics["services"]
    assert analytics["note"].startswith("reporting only")
    assert analytics["best_service"] == "AlphaTips"


# --------------------------------------------------------------- earnings ---


def test_earnings_component_reflects_quarterly_growth(rcfg, repo):
    """Clear positive YoY revenue/profit growth (via the QuarterlyStubProvider
    from test_earnings_flag) should push the earnings component above the
    neutral midpoint and show up in factor_contributions."""
    hist = StubProvider().data["RELIANCE"]
    entry = round(float(hist["close"].iloc[-10]), 2)
    stub = QuarterlyStubProvider()
    repo.add(_rec(entry=entry))
    analyzer = RecommendationAnalyzer(rcfg, provider_override=stub)
    report = analyzer.analyze(repo)
    r = report["results"][0]
    assert r["scores"]["components"]["earnings"] > 50
    assert "earnings" in r["scores"]["factor_contributions"]


def test_earnings_neutral_when_quarterly_results_disabled(tmp_path):
    """Even with growth data available, a disabled flag must keep the
    earnings component at the neutral default of exactly 50.0."""
    cfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "reco_analyzer": {
                "store_file": str(tmp_path / "recos.json"),
                "flags": {"analysis_quarterly_results": False},
            },
            "calibration": {"file": str(tmp_path / "nocal.json")},
        }
    )
    repo = RecommendationRepository(cfg)
    hist = StubProvider().data["RELIANCE"]
    entry = round(float(hist["close"].iloc[-10]), 2)
    stub = QuarterlyStubProvider()
    repo.add(_rec(entry=entry))
    analyzer = RecommendationAnalyzer(cfg, provider_override=stub)
    report = analyzer.analyze(repo)
    r = report["results"][0]
    assert r["scores"]["components"]["earnings"] == 50.0


def test_strong_buy_ignores_reward_risk_gate(rcfg, repo):
    """A poor reward:risk (loose stop, tiny target) must no longer block
    Strong Buy / buy_today as long as overall/in_zone/compat clear the bar —
    the rr>=1.5 gate was removed from both.

    Single-recommendation batch -> RELIANCE has no sector peers -> sector
    scores neutral 50 (correctly; a lone symbol's "sector strength" would
    otherwise be its own return — see the sector-double-count fix). That
    honestly lowers the ceiling vs the old (buggy) self-referential sector
    score, so the strong-buy bar is lowered here to keep testing the actual
    thing this test is about: the removed rr gate, not sector availability."""
    rcfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "reco_analyzer": {
                "store_file": rcfg.reco_analyzer.store_file,
                "min_score_strong_buy": 75,
            },
            "calibration": {"file": rcfg.calibration.file},
        }
    )
    stub = StubProvider(bench=make_bull_benchmark())
    current = float(stub.data["RELIANCE"].close.iloc[-1])
    repo.add(
        _rec(
            entry=round(current, 2),
            stop_loss=round(current * 0.7, 2),
            target=round(current * 1.01, 2),
        )
    )
    analyzer = RecommendationAnalyzer(rcfg, provider_override=stub)
    report = analyzer.analyze(repo)
    r = report["results"][0]
    assert r["entry_validation"]["reward_risk"] < 1.5  # would have failed the old gate
    assert r["scores"]["overall"] >= float(rcfg.reco_analyzer.min_score_strong_buy)
    assert r["verdict"] == "Strong Buy"
    assert r["entry_validation"]["buy_today"] is True
    assert 0 <= r["scores"]["confidence"] <= 100
