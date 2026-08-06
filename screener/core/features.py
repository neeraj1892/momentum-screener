"""Feature engineering layer.

Strategies never touch provider-specific data. They consume a standardized
FeatureSet per symbol plus a market-level FeatureContext. Every feature
declares the provider capabilities it needs; features whose capabilities
are missing from the active provider stack are simply absent, and any
strategy that requires them deactivates itself with an explanation.

Symbol features (availability depends on capabilities):
    price_history        canonical OHLCV frame          [eod_prices]
    snapshot             full indicator snapshot         [eod_prices]
    ema_alignment        bool + failures                 [eod_prices]
    atr / volatility / beta / liquidity / momentum ...   [eod_prices]
    relative_strength    vs benchmark                    [eod_prices]
    fundamental_quality  0-100 + reasons                 [fundamentals_basic]
    valuation / earnings_growth / institutional_ownership[fundamentals_basic]
    delivery_pct         delivery percentage             [delivery_data]
    intraday             intraday bars                   [intraday_prices]

Market context:
    breadth_pct, sector_rs, regime (7-class), benchmark frame
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import pandas as pd

from ..config import Config
from ..data.providers import ProviderStack
from ..filters.trend import ema_alignment
from ..fundamentals.derived import compute_derived_fundamentals
from ..fundamentals.engine import (
    corrected_eps_growth,
    fundamental_score,
    quarterly_earnings_summary,
)
from ..indicators.engine import compute_snapshot
from ..regime import compute_breadth, compute_sector_rs_enriched
from ..stage import classify_stage

log = logging.getLogger(__name__)

# feature name -> required capabilities
FEATURE_REQUIREMENTS: dict[str, frozenset] = {
    "price_history": frozenset({"eod_prices"}),
    "snapshot": frozenset({"eod_prices"}),
    "ema_alignment": frozenset({"eod_prices"}),
    "atr": frozenset({"eod_prices"}),
    "volatility": frozenset({"eod_prices"}),
    "beta": frozenset({"eod_prices"}),
    "liquidity": frozenset({"eod_prices"}),
    "momentum_indicators": frozenset({"eod_prices"}),
    "relative_strength": frozenset({"eod_prices"}),
    "sector_strength": frozenset({"eod_prices"}),
    "stage": frozenset({"eod_prices"}),
    "narrative": frozenset({"eod_prices"}),
    "breadth": frozenset({"eod_prices"}),
    "patterns": frozenset({"eod_prices"}),
    "fundamental_quality": frozenset({"fundamentals_basic"}),
    "valuation": frozenset({"fundamentals_basic"}),
    "earnings_growth": frozenset({"fundamentals_basic"}),
    "institutional_ownership": frozenset({"fundamentals_basic"}),
    "delivery_pct": frozenset({"delivery_data"}),
    "annual_financials": frozenset({"annual_financials"}),
    "fii_dii_flows": frozenset({"fii_dii_flows"}),
    "intraday": frozenset({"intraday_prices"}),
    "order_book": frozenset({"order_book"}),
    "options_chain": frozenset({"options_chain"}),
}


def available_features(capabilities: frozenset) -> frozenset:
    return frozenset(
        name for name, req in FEATURE_REQUIREMENTS.items() if req <= capabilities
    )


@dataclass
class FeatureContext:
    """Market-level features shared by all symbols in a run."""

    benchmark: pd.DataFrame
    breadth_pct: float | None = None
    sector_rs: dict = field(default_factory=dict)
    # Which sector_rs keys came from a genuine NSE sector index rather
    # than constituent averaging (plan 11 review remediation step 20) —
    # lets a consumer skip the "not enough peers" circularity gate for
    # values that were never self-referential in the first place.
    sector_rs_index_sourced: frozenset[str] = frozenset()
    # {SYMBOL: {"promoter_pct":, "pledged_pct":, "as_of":}} from
    # shareholding.csv, or {} if the file doesn't exist (plan 11 review
    # remediation step 22e/decision 5) -- loaded once per scan, not
    # per-symbol.
    shareholding: dict = field(default_factory=dict)
    regime: dict = field(default_factory=dict)
    fii_dii_flows: dict | None = None
    # period -> every scanned symbol's raw rs_{p}d this run, for IBD-style RS
    # percentile ranking. None means "no universe context" (small ad-hoc
    # scans, orchestrated/experimental path) — composite_score then falls
    # back to the fixed clamp curve.
    universe_rs_values: dict[int, list[float]] | None = None


class FeatureEngine:
    """Computes standardized features from the active provider stack."""

    def __init__(self, stack: ProviderStack, cfg: Config):
        self.stack = stack
        self.cfg = cfg
        self.available = available_features(stack.capabilities)

    # -- market-level ------------------------------------------------------

    def build_context(
        self, histories: dict[str, pd.DataFrame], industries: dict[str, str]
    ) -> FeatureContext:
        from .regime_engine import MarketRegimeEngine

        benchmark = self.stack.primary.get_benchmark_ohlcv(
            int(self.cfg.data.lookback_days)
        )
        min_universe = int(self.cfg.regime.get("breadth_min_universe", 100))
        breadth = compute_breadth(histories) if len(histories) >= min_universe else None
        # Sector intelligence (plan 11 step 32): richer, index-based sector
        # numbers where the provider supports 'sector_indices', falling
        # back to the old constituent-derived compute_sector_rs otherwise
        # — same contract either way (flat {industry: pp vs Nifty} dict).
        index_fetch_fn = (
            self.stack.primary.get_index_ohlcv
            if "sector_indices" in self.stack.capabilities
            else None
        )
        sector_rs, sector_rs_index_sourced = (
            compute_sector_rs_enriched(
                histories, industries, benchmark, int(self.cfg.sector.rs_period),
                index_fetch_fn,
            )
            if histories
            else ({}, set())
        )
        regime = MarketRegimeEngine(self.cfg).classify(benchmark, breadth)
        fii_dii = None
        if "fii_dii_flows" in self.available:
            provider = self.stack.provider_for("fii_dii_flows")
            fii_dii = provider.get_fii_dii_flows() if provider else None
        # Plan 11 step 34: FII/DII flows were fetched into FeatureContext
        # but read by nothing — apply_fii_dii_tilt is the first real
        # consumer (a mild regime-confidence tilt on strong net selling).
        from ..regime import apply_fii_dii_tilt

        regime = apply_fii_dii_tilt(regime, fii_dii, self.cfg)
        from ..shareholding import load_shareholding

        return FeatureContext(
            benchmark=benchmark,
            breadth_pct=breadth,
            sector_rs=sector_rs,
            sector_rs_index_sourced=frozenset(sector_rs_index_sourced),
            shareholding=load_shareholding(),
            regime=regime,
            fii_dii_flows=fii_dii,
        )

    # -- symbol-level --------------------------------------------------------

    def compute_symbol(
        self,
        symbol: str,
        df: pd.DataFrame,
        ctx: FeatureContext,
        industry: str = "",
        sector: str | None = None,
        industry_group: str | None = None,
    ) -> dict:
        """Standardized FeatureSet for one symbol. Deterministic.

        `sector`/`industry_group` are FinanceDatabase's optional 3-tier
        classification (see data/universe.py) — additive data for future
        consumers, not used in any scoring here.
        """
        snap = compute_snapshot(df, ctx.benchmark, self.cfg)
        aligned, align_fails = ema_alignment(snap)
        features: dict = {
            "symbol": symbol,
            "industry": industry,
            "sector": sector,
            "industry_group": industry_group,
            "price_history": df,
            "snapshot": snap,
            "ema_alignment": {"aligned": aligned, "failures": align_fails},
            "atr": {"value": snap["atr"], "pct": snap["atr_pct"]},
            "volatility": {"annualized_pct": snap["volatility_ann"]},
            "beta": snap["beta"],
            "liquidity": {"adtv_crore": snap["adtv_crore"]},
            "momentum_indicators": {
                "rsi": snap["rsi"],
                "adx": snap["adx"],
                "roc": snap["roc"],
                "macd_bullish": snap["macd_bullish"],
                "macd_hist": snap["macd_hist"],
                "rel_volume": snap["rel_volume"],
                "obv_rising": snap["obv_rising"],
            },
            "relative_strength": {
                f"rs_{p}d": snap.get(f"rs_{p}d")
                for p in list(self.cfg.momentum.rs_periods)
            },
            "sector_strength": ctx.sector_rs.get(industry),
            "sector_strength_index_sourced": industry in ctx.sector_rs_index_sourced,
            "shareholding": ctx.shareholding.get(symbol),
        }
        features["stage"] = (
            classify_stage(df, snap, self.cfg) if "stage" in self.available else None
        )
        if "narrative" in self.available:
            from ..narrative import analyze_narrative

            features["narrative"] = analyze_narrative(
                symbol, df, ctx.benchmark, snap, self.cfg
            )
        else:
            features["narrative"] = None
        qf_raw = None  # quarterly_financials, fetched at most once below
        if "fundamental_quality" in self.available:
            fund = self.stack.primary.get_fundamentals(symbol)
            if (
                self.cfg.fundamentals.get("correct_eps_from_quarterly", True)
                and "fundamentals_detailed" in self.stack.capabilities
            ):
                # yfinance's .info earningsGrowth has been observed to
                # diverge sharply from the same filing's own quarterly EPS
                # trend for at least one NSE bank stock — prefer that trend.
                qf_raw = self.stack.primary.get_quarterly_financials(symbol)
                qr = quarterly_earnings_summary(qf_raw)
                fund = corrected_eps_growth(fund, qr)
            q_score, q_pos, q_neg = fundamental_score(fund, industry, self.cfg)
            features["fundamentals_raw"] = fund
            features["fundamental_quality"] = {
                "score": q_score,
                "positives": q_pos,
                "concerns": q_neg,
            }
            features["valuation"] = {
                "pe": fund.get("pe"),
                "forward_pe": fund.get("forward_pe"),
            }
            features["earnings_growth"] = {
                "eps_growth": fund.get("eps_growth"),
                "revenue_growth": fund.get("revenue_growth"),
            }
            features["institutional_ownership"] = fund.get("institutional_holding")
        else:
            features["fundamentals_raw"] = {}
        if "fundamentals_detailed" in self.stack.capabilities:
            # Derived-fundamentals layer (plan 11 step 30): 8Q revenue/margin
            # trend, OCF/PAT, ROCE, net-debt trend, interest coverage — plus
            # fundamental_coverage_pct so a neutral-50 elsewhere reads as
            # "unknown" rather than "average". Opt-in per symbol via the
            # same capability gate as the quarterly-EPS correction above;
            # each statement is its own cached (48h+) network call.
            features["fundamentals_derived"] = compute_derived_fundamentals(
                self.stack.primary, symbol, qf=qf_raw
            )
        else:
            features["fundamentals_derived"] = None
        if "delivery_pct" in self.available:
            provider = self.stack.provider_for("delivery_data")
            features["delivery_pct"] = (
                provider.get_delivery_data(symbol) if provider else None
            )
        if "annual_financials" in self.available:
            provider = self.stack.provider_for("annual_financials")
            features["annual_financials"] = (
                provider.get_annual_financials(symbol) if provider else None
            )
        else:
            features["annual_financials"] = None
        return features
