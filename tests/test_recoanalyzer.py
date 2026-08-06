import json
from pathlib import Path

import pandas as pd
import pytest

from screener.config import load_config
from screener.recoanalyzer.decision import CALL_ORDER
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
from tests.conftest import (
    make_bear_benchmark,
    make_bull_benchmark,
    make_healthy_uptrend,
)


@pytest.fixture
def rcfg(tmp_path):
    return load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "reco_analyzer": {"store_file": str(tmp_path / "recos.json")},
            "calibration": {"file": str(tmp_path / "nocal.json")},
            # analyze() reads positions.yaml to route held symbols through
            # monitor.py's exit rulebook (specs/...-revamp.md). Without this
            # override it falls through to config.yaml's repo-root default and
            # every result depends on the developer's real holdings — the same
            # isolation bug test_web.py guards against for watchlist.file.
            "ui": {"positions_file": str(tmp_path / "positions.yaml")},
            # Every analyzer here is built with a provider_override stub. Leaving
            # yfinance/nse enabled would union their capabilities (annual_financials,
            # etc.) into the stack and fetch LIVE data, so conviction_basis and the
            # like depend on the network. Disable them so the stub's declared
            # capabilities are the only ones active.
            "providers": {"yfinance": {"enabled": False}, "nse": {"enabled": False}},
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

    capabilities = frozenset(
        {"eod_prices", "fundamentals_basic", "fundamentals_detailed"}
    )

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
    capped_equivalent = _earnings_trend_score(
        {"revenue_yoy_pct": 12.0, "profit_yoy_pct": 50.0}
    )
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

    capabilities = frozenset(
        {"eod_prices", "fundamentals_basic", "fundamentals_detailed"}
    )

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
    assert (
        strong["scores"]["components"]["volume"]
        > weak["scores"]["components"]["volume"]
    )


def test_promoter_pledge_p1_veto_fires_when_shareholding_csv_present(
    rcfg, repo, monkeypatch
):
    """Plan 11 step 34, decision 5: the P1 pledge veto is dormant until
    shareholding.csv is provided — when it IS, a heavily-pledged promoter
    stake must veto the call (participates in the same Avoid-verdict path
    as every other risk flag)."""
    import screener.recoanalyzer.engine as engine_mod

    monkeypatch.setattr(
        engine_mod,
        "load_shareholding",
        lambda *a, **kw: {
            "RELIANCE": {
                "promoter_pct": 45.0,
                "pledged_pct": 40.0,
                "as_of": "2026-06-30",
            }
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
    repo.add(
        _rec(entry=round(float(StubProvider().data["RELIANCE"].close.iloc[-1]), 2))
    )
    report = _analyze(rcfg, repo)
    r = report["results"][0]
    assert r["scores"]["components"]["sector"] == 50.0
    assert "unavailable" in r["component_reasons"]["sector"][0]
    assert sum(r["scores"]["weights"].values()) == pytest.approx(1.0)


def test_sector_index_sourced_score_survives_below_min_peer_count(rcfg, repo):
    """Plan 11 review remediation step 20: an index-sourced sector RS
    value (a genuine NSE sector index, not constituent averaging) was
    never self-referential, so the peer-count circularity gate must not
    discard it -- a solo import in a mapped industry ("information
    technology" -> ^CNXIT) should keep the real sector score with an
    accurate provenance reason, not fall back to "unavailable ... only 1
    recommended peer(s)"."""
    from tests.conftest import make_ohlcv

    class IndexAwareStubProvider(StubProvider):
        capabilities = frozenset({"eod_prices", "fundamentals_basic", "sector_indices"})

        def get_index_ohlcv(self, ticker, lookback_days):
            return make_ohlcv(
                days=lookback_days, daily_drift=0.003, daily_vol=0.008, seed=2
            )

    stub = IndexAwareStubProvider()
    analyzer = RecommendationAnalyzer(rcfg, provider_override=stub)
    repo.add(
        _rec(
            symbol="TCS",
            stock="TCS",
            entry=round(float(stub.data["TCS"].close.iloc[-1]), 2),
        )
    )  # solo import, IT sector

    report = analyzer.analyze(repo)
    r = report["results"][0]
    assert r["scores"]["components"]["sector"] != 50.0
    assert "from the NSE sector index" in r["component_reasons"]["sector"][0]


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


# ------------------------------------------- decision layer (specs/...-revamp) ---


def test_decision_axes_and_call_present_on_every_result(rcfg, repo):
    """The conviction/timing split is additive: `overall`/`health`/`verdict`
    keep their exact prior meaning and the new axes sit alongside them."""
    hist = StubProvider().data["RELIANCE"]
    repo.add(_rec(entry=round(float(hist["close"].iloc[-10]), 2)))
    r = _analyze(rcfg, repo)["results"][0]
    assert {
        "conviction",
        "conviction_basis",
        "conviction_reasons",
        "timing",
        "timing_reasons",
        "horizon_class",
        "effective_horizon_days",
        "decision_score",
        "call",
        "call_reason",
        "call_calibrated",
        "wait_for_price",
        "size",
        "position",
        "changed",
    } <= set(r)
    assert 0 <= r["conviction"] <= 100 and 0 <= r["timing"] <= 100
    assert r["call"] in CALL_ORDER
    # StubProvider declares no `annual_financials` capability, so there is no
    # multi-year record to judge and the payload must say so rather than
    # quietly grading it as though there were.
    assert r["conviction_basis"] == "single-period"
    # never presented as measured edge — the weights were never backtested
    assert r["call_calibrated"] is False


def test_positions_file_isolated_under_tmp_path(rcfg, repo):
    """Regression: the rcfg fixture must override ui.positions_file, or
    analyze() reads the repo-root positions.yaml and every call depends on
    whatever the developer actually holds."""
    assert not Path(rcfg.ui.positions_file).exists()
    assert str(rcfg.ui.positions_file) != "positions.yaml"


def test_no_positions_file_leaves_every_call_buy_side(rcfg, repo):
    """Step 4: an absent positions.yaml is a no-op — nothing is known to be
    held, so no result may claim a position or a HOLD/SELL from the position
    rulebook."""
    hist = StubProvider().data
    for svc, sym in (("A", "RELIANCE"), ("B", "WIPRO")):
        repo.add(
            _rec(
                service=svc,
                symbol=sym,
                stock=sym,
                entry=round(float(hist[sym]["close"].iloc[-10]), 2),
            )
        )
    report = _analyze(rcfg, repo)
    ok = [r for r in report["results"] if r["status"] == "ok"]
    assert len(ok) == 2
    for r in ok:
        assert r["position"] is None
        assert r["call"] not in ("SELL", "BOOK PARTIAL")


def test_a_held_symbol_is_never_told_to_buy(rcfg, repo, tmp_path):
    """The core retail fix. RELIANCE is priced in its own buy zone with a
    strong score — the buy-side matrix would say BUY NOW — but it is already
    held, so the call must come from monitor.py's rulebook instead. WIPRO,
    not held, still gets a buy-side call from the same run."""
    stub = StubProvider()
    current = float(stub.data["RELIANCE"]["close"].iloc[-1])
    Path(rcfg.ui.positions_file).write_text(
        "positions:\n"
        f"  - symbol: RELIANCE\n    entry_price: {current * 0.9:.2f}\n"
        "    entry_date: 2026-07-15\n"
    )
    last = str(stub.data["RELIANCE"].index[-1].date())
    repo.add(
        _rec(service="Held", symbol="RELIANCE", date=last, entry=round(current, 2))
    )
    wipro = float(stub.data["WIPRO"]["close"].iloc[-1])
    repo.add(
        _rec(
            service="Free",
            symbol="WIPRO",
            stock="WIPRO",
            date=last,
            entry=round(wipro, 2),
        )
    )
    by_symbol = {
        r["symbol"]: r for r in _analyze(rcfg, repo)["results"] if r["status"] == "ok"
    }

    held = by_symbol["RELIANCE"]
    assert held["entry_validation"]["in_buy_zone"] is True  # would qualify to buy
    assert held["call"] in ("HOLD", "SELL", "BOOK PARTIAL")
    assert held["call"] not in ("BUY NOW", "BUY IN PARTS")
    assert held["position"]["held"] is True
    assert held["position"]["unrealized_pct"] > 0
    assert held["size"] is None  # nothing to size — it's already owned
    assert "already hold this" in held["call_reason"]

    assert by_symbol["WIPRO"]["position"] is None


def test_changed_feed_reports_the_transition_between_two_analyses(rcfg, repo):
    """Step 7: the second analysis diffs against the first run's stored
    snapshot. The two runs use different price shapes AND different last-bar
    dates, because record_snapshot replaces same-as_of entries and the diff
    deliberately never compares a snapshot against itself."""

    base = make_healthy_uptrend(seed=7)

    class _AsOf(StubProvider):
        """One stock, one price history, seen at two points in time: 20
        sessions before the end, then at the end. Same fundamentals both
        times, so the only thing that can move the call is price — which is
        what makes the `driver` assertion below meaningful."""

        def __init__(self, cut):
            super().__init__()
            self.data["RELIANCE"] = base.iloc[:-cut] if cut else base

    earlier = _AsOf(cut=20)
    first_as_of = str(earlier.data["RELIANCE"].index[-1].date())
    # entry at the FINAL close: out of the buy zone 20 sessions earlier, back
    # inside it by the end — the ordinary "price came back to me" case.
    repo.add(_rec(date=first_as_of, entry=round(float(base["close"].iloc[-1]), 2)))

    first = RecommendationAnalyzer(rcfg, provider_override=earlier).analyze(repo)
    assert first["results"][0]["changed"] is None  # nothing to diff against yet
    first_call = first["results"][0]["call"]
    assert first["results"][0]["entry_validation"]["in_buy_zone"] is False

    second = RecommendationAnalyzer(rcfg, provider_override=_AsOf(cut=0)).analyze(repo)
    r = second["results"][0]
    assert r["entry_validation"]["in_buy_zone"] is True
    assert r["call"] != first_call, "test needs the two runs to disagree"
    assert r["changed"]["from"] == first_call
    assert r["changed"]["to"] == r["call"]
    assert r["changed"]["since"] == first_as_of
    # the business didn't move, only the price — the driver must say so rather
    # than implying the thesis changed
    assert "price/timing" in r["changed"]["driver"]

    # both snapshots are retained, and each carries the new keys the diff needs
    hist = repo.all()[0].history
    assert len(hist) == 2
    assert all({"call", "conviction"} <= set(h) for h in hist)


def test_untradeable_liquidity_forces_skip_regardless_of_score(tmp_path):
    """A name you cannot get in and out of isn't a cheaper opportunity — it is
    not ownable, and no score may override that. Same veto shape as the pledge
    check, driven by reco_analyzer.decision.min_adtv_crore."""
    cfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "reco_analyzer": {
                "store_file": str(tmp_path / "recos.json"),
                # far above the stub's ~50 crore/day, so the floor has to bite
                "decision": {"min_adtv_crore": 10000.0},
            },
            "calibration": {"file": str(tmp_path / "nocal.json")},
            "ui": {"positions_file": str(tmp_path / "positions.yaml")},
        }
    )
    repo = RecommendationRepository(cfg)
    stub = StubProvider()
    last = str(stub.data["WIPRO"].index[-1].date())
    repo.add(
        _rec(
            symbol="WIPRO",
            stock="WIPRO",
            date=last,
            entry=round(float(stub.data["WIPRO"]["close"].iloc[-1]), 2),
        )
    )
    r = RecommendationAnalyzer(cfg, provider_override=stub).analyze(repo)["results"][0]
    assert r["call"] == "SKIP"
    assert r["conviction"] == 0.0
    assert "crore a day" in r["call_reason"]
    # the underlying score is untouched and still high — the veto is what wins
    assert r["scores"]["overall"] > 60
    assert r["size"] is None


def test_decision_module_stays_pure_and_free_of_engine_imports():
    """The decision layer must remain a pure function of its arguments plus
    config: no file/network I/O, no provider access, and no import from
    engine.py (which would be a cycle and would make the matrix untestable
    without a market-data stub)."""
    src = (
        Path(__file__).resolve().parent.parent
        / "screener"
        / "recoanalyzer"
        / "decision.py"
    ).read_text(encoding="utf-8")
    for forbidden in (
        "from .engine",
        "import engine",
        "open(",
        "requests",
        "yfinance",
        "get_ohlcv",
        "get_fundamentals",
        "datetime.now",
        "Path(",
    ):
        assert forbidden not in src, f"decision.py must not contain {forbidden!r}"
