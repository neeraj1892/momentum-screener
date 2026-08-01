"""Phase 5: quarterly-results dimension (fundamentals_detailed capability)
and the always-dark transcript/annual-report scaffold.
"""

import pytest

from screener.config import load_config
from screener.recoanalyzer.engine import RecommendationAnalyzer
from screener.recoanalyzer.models import Recommendation
from screener.recoanalyzer.repository import RecommendationRepository
from tests.test_platform import StubProvider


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


class QuarterlyStubProvider(StubProvider):
    """StubProvider that also declares fundamentals_detailed and returns
    realistic fake quarterly data."""

    capabilities = frozenset(
        {"eod_prices", "fundamentals_basic", "fundamentals_detailed"}
    )

    def get_quarterly_financials(self, symbol):
        return {
            "Total Revenue": {
                "2026-06-30": 1200.0,
                "2026-03-31": 1100.0,
                "2025-06-30": 1000.0,
                "2025-03-31": 950.0,
            },
            "Net Income": {
                "2026-06-30": 200.0,
                "2026-03-31": 180.0,
                "2025-06-30": 150.0,
                "2025-03-31": 140.0,
            },
        }


def _analyze(rcfg, repo, provider):
    analyzer = RecommendationAnalyzer(rcfg, provider_override=provider)
    return analyzer.analyze(repo)


def test_quarterly_dimension_dark_without_capability(tmp_path):
    """No fundamentals_detailed anywhere in the provider stack -> dimension
    dark and no quarterly_results block in the per-recommendation output
    (identical shape to pre-Phase-5 output). yfinance is disabled here too,
    since it also declares fundamentals_detailed and would otherwise
    contribute the capability regardless of which provider is overridden."""
    cfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "reco_analyzer": {"store_file": str(tmp_path / "recos.json")},
            "calibration": {"file": str(tmp_path / "nocal.json")},
            "providers": {"yfinance": {"enabled": False}},
        }
    )
    repo = RecommendationRepository(cfg)
    repo.add(_rec())
    report = _analyze(cfg, repo, StubProvider())
    dim = report["analysis_dimensions"]["analysis_quarterly_results"]
    assert dim["enabled"] is False
    assert "no provider supplies" in dim["reason"]
    assert "quarterly_results" not in report["results"][0]


def test_quarterly_dimension_live_with_capability(rcfg, repo):
    """With fundamentals_detailed + real quarterly data, the plain-language
    yoy block appears with sensible content."""
    repo.add(_rec())
    report = _analyze(rcfg, repo, QuarterlyStubProvider())
    dim = report["analysis_dimensions"]["analysis_quarterly_results"]
    assert dim["enabled"] is True

    qr = report["results"][0]["quarterly_results"]
    assert qr is not None
    assert "revenue" in qr["summary"] and "up" in qr["summary"]
    assert qr["revenue_yoy_pct"] == 20.0  # 1200 vs 1000 a year ago
    assert qr["profit_yoy_pct"] > 0


def test_transcript_dimension_always_dark(rcfg, repo):
    """experimental.earnings_analysis is off by default, so the transcript
    summarization dimension stays dark regardless of provider capability."""
    repo.add(_rec())
    report = _analyze(rcfg, repo, QuarterlyStubProvider())
    dim = report["analysis_dimensions"]["earnings_transcript_summary"]
    assert dim["enabled"] is False
    assert "experimental.earnings_analysis" in dim["reason"]
