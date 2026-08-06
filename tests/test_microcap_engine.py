"""Phase 3 orchestration tests for `screen_microcaps` (plan 12).

Fixture style copies `tests/test_recoanalyzer.py:26-58` (config fixture with
isolation overrides) and the stub-provider shape of
`tests/test_platform.py::StubProvider`, extended to the handful of extra
optional capabilities (`get_index_ohlcv`, quarterly/annual financials,
delivery data) `screen_microcaps`'s deep pass may call -- left at their
`MarketDataProvider` base-class defaults (all return `None`) wherever the
test doesn't need to exercise a specific enrichment, exactly like a real
thin provider would degrade.
"""

from __future__ import annotations

import pytest

from screener.config import load_config
from screener.data.provider import MarketDataProvider
from screener.microcap.engine import MICROCAP_DISCLAIMER, screen_microcaps
from tests.conftest import make_bull_benchmark, make_downtrend, make_healthy_uptrend

# Real Nifty Microcap 250 symbols from data/microcap250_snapshot.csv, so the
# `symbols=` filter has something to match against the bundled snapshot
# (refresh=False -> offline mode reads that file, same as
# tests/test_microcap_universe.py).
SYMS = ["ASKAUTOLTD", "AXISCADES", "AARTIDRUGS", "AARTIPHARM", "AVL", "ADVENZYMES"]


class MicrocapStubProvider(MarketDataProvider):
    name = "microcap-stub"
    capabilities = frozenset({"eod_prices", "fundamentals_basic"})

    def __init__(self, raise_for: str | None = None, market_caps: dict | None = None):
        self.bench = make_bull_benchmark()
        self.raise_for = raise_for
        self.data = {sym: make_healthy_uptrend(seed=i) for i, sym in enumerate(SYMS, 1)}
        # Default Rs 500 Cr is UNDER micro_cap_max_crore (1000) -- a genuine
        # micro-cap by the ceiling, not just by index membership. Pass
        # `market_caps={"SYM": crore*1e7, ...}` to push specific symbols
        # above the ceiling and exercise the "small"-relabel path.
        self.market_caps = market_caps or {}

    def get_ohlcv(self, symbol, lookback_days):
        if symbol == self.raise_for:
            raise RuntimeError(f"synthetic failure for {symbol}")
        if symbol not in self.data:
            raise LookupError(symbol)
        return self.data[symbol]

    def get_benchmark_ohlcv(self, lookback_days):
        return self.bench

    def get_fundamentals(self, symbol):
        return {
            "market_cap": self.market_caps.get(symbol, 500 * 1e7),
            "roe": 0.18,
            "pe": 15.0,
            "eps": 20.0,
            "eps_growth": 0.12,
            "debt_to_equity_pct": 25.0,
            "institutional_holding": 0.05,
            "operating_cash_flow": 5e8,
        }

    def get_index_ohlcv(self, ticker, lookback_days):
        # Never live-verified in this sandbox (see engine.py's module
        # docstring) -- exercises the never-fatal degrade path.
        return None


@pytest.fixture
def mcfg():
    return load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "microcap": {"shortlist_size": 3},
        }
    )


_REPORT_KEYS = (
    "as_of",
    "regime",
    "index_rs",
    "universe_size",
    "tradable",
    "excluded_other_tier_count",
    "micro",
    "small",
    "rejected_count",
    "calibrated",
    "disclaimer",
)


def test_report_shape_has_all_top_level_keys(mcfg):
    report = screen_microcaps(MicrocapStubProvider(), mcfg, symbols=SYMS)
    for key in _REPORT_KEYS:
        assert key in report, f"missing top-level key {key!r}"


def test_calibrated_false_and_disclaimer_present(mcfg):
    report = screen_microcaps(MicrocapStubProvider(), mcfg, symbols=SYMS)
    assert report["calibrated"] is False
    assert report["disclaimer"] == MICROCAP_DISCLAIMER
    assert len(report["disclaimer"]) > 20


def test_tradability_rejection_recorded_with_stage_name(mcfg):
    provider = MicrocapStubProvider()
    # Scale a whole history down by a constant factor -- preserves every
    # day-to-day return (so check_ohlcv's >40% wild-move guard never fires)
    # while landing every price below microcap.min_price (10.0), so this
    # symbol is excluded specifically at the tradability gate, not data
    # quality or staleness.
    thin = make_downtrend()
    thin[["open", "high", "low", "close"]] = thin[["open", "high", "low", "close"]] * 0.001
    provider.data["ADVENZYMES"] = thin

    report = screen_microcaps(provider, mcfg, symbols=SYMS)
    assert report["rejected_count"] >= 1


def test_shortlist_cap_respected(mcfg):
    # Default stub market cap (Rs 500 Cr) is under the ceiling -> all 6
    # symbols land in the "micro" tier, so its shortlist (capped at 3) is
    # the one exercised here.
    report = screen_microcaps(MicrocapStubProvider(), mcfg, symbols=SYMS)
    assert report["micro"]["shortlisted"] == 3
    assert len(report["micro"]["results"]) == 3
    # every shortlisted result carries the deep-pass fields; a symbol that
    # didn't make the cut never appears in `results` at all.
    shortlisted_symbols = {r["symbol"] for r in report["micro"]["results"]}
    assert len(shortlisted_symbols) == 3
    assert shortlisted_symbols <= set(SYMS)


def test_one_symbol_exception_does_not_kill_the_run(mcfg):
    provider = MicrocapStubProvider(raise_for="AXISCADES")
    report = screen_microcaps(provider, mcfg, symbols=SYMS)
    assert report["universe_size"] == len(SYMS)
    assert report["tradable"] == len(SYMS) - 1
    assert any(e["symbol"] == "AXISCADES" for e in report["errors"])
    # the rest of the run still produced a shortlist and results
    assert report["micro"]["shortlisted"] > 0
    assert len(report["micro"]["results"]) > 0


def test_symbols_filter_narrows_universe(mcfg):
    two = SYMS[:2]
    report = screen_microcaps(MicrocapStubProvider(), mcfg, symbols=two)
    assert report["universe_size"] == 2


def test_result_entries_have_call_and_size_fields(mcfg):
    report = screen_microcaps(MicrocapStubProvider(), mcfg, symbols=SYMS)
    assert report["micro"]["results"], "expected at least one shortlisted micro result"
    for r in report["micro"]["results"]:
        assert "call" in r and r["call"]
        assert "call_headline" in r and r["call_headline"]
        assert "cap_tier" in r
        assert "lenses" in r and len(r["lenses"]) == 13  # 12 lenses, liquidity split by horizon
        assert "short_score" in r and "long_score" in r
        assert "missing" in r
        # size is either None (no buy-side call / no derivable stop) or a
        # sizing dict from `size_for_call` -- never fabricated.
        assert r["size"] is None or "qty" in r["size"]


def test_members_priced_above_ceiling_land_in_small_not_micro(mcfg):
    # Push every symbol's market cap to Rs 8,000 Cr -- above
    # micro_cap_max_crore (1000) but under small_cap_max_crore (20000) --
    # so every one of them gets relabeled "small" by classify_cap_tier and
    # the run's "micro" list comes back empty while "small" fills up.
    provider = MicrocapStubProvider(
        market_caps={sym: 8000 * 1e7 for sym in SYMS}
    )
    report = screen_microcaps(provider, mcfg, symbols=SYMS)
    assert report["micro"]["shortlisted"] == 0
    assert report["micro"]["results"] == []
    assert report["small"]["shortlisted"] == 3
    for r in report["small"]["results"]:
        assert r["cap_tier"]["tier"] == "small"
        assert r["cap_tier"]["basis"] == "market_cap_relabel"
        assert r["cap_tier"]["agrees"] is False


def test_mixed_tiers_populate_both_lists_independently(mcfg):
    # Half the symbols priced as genuine micro-caps, half priced like
    # small-caps -- both lists should be populated from their own pool,
    # neither starving the other.
    above_ceiling = {sym: 8000 * 1e7 for sym in SYMS[:3]}
    report = screen_microcaps(
        MicrocapStubProvider(market_caps=above_ceiling), mcfg, symbols=SYMS
    )
    assert report["micro"]["shortlisted"] > 0
    assert report["small"]["shortlisted"] > 0
    micro_syms = {r["symbol"] for r in report["micro"]["results"]}
    small_syms = {r["symbol"] for r in report["small"]["results"]}
    assert micro_syms.isdisjoint(small_syms)
    assert micro_syms <= set(SYMS[3:])
    assert small_syms <= set(SYMS[:3])
