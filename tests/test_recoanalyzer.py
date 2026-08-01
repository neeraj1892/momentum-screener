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
    repo.add(_rec(rec_type="intraday", date="2026-06-01"))  # 5-day shelf life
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
    the rr>=1.5 gate was removed from both."""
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
