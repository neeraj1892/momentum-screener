"""Golden ranking regression harness (drift audit, Phase 13/14).

A frozen synthetic market snapshot with KNOWN correct behavior. Any change
to gates, weights, normalization, or scoring that alters this ranking,
these scores, or these rejection reasons fails loudly and must be
justified with evidence (ledger/backtest), not vibes.

Golden values captured from the audited implementation (2026-07-31).
When an intentional, evidence-backed change lands: update the goldens in
the same commit and cite the evidence in the commit message.

Updated 2026-08-01 (Phase 2, UX-clarity plan): every scan now runs BOTH
momentum and value strategies (previously only the regime-selected mode
ran), so TCS — a value setup that always failed the momentum trend gate —
now also clears the value gates and appears as a value candidate. It
ranks last despite the highest score because momentum is the regime-
favored mode in this bull fixture (mode is a ranking hint, not a filter).
INFY/RELIANCE/WIPRO also pick up a value_veto rejection alongside their
prior momentum-path rejection, since the value strategy now evaluates
every symbol too.

Updated 2026-08-03: volume_score() gained a 4th sub-score — price vs.
rolling VWAP +/- 1/2 std-dev bands (screener/indicators/engine.py's
vwap_bands(), adapted from evaluating an external repo's VWAP-band
indicator). Both RELIANCE and WIPRO's healthy-uptrend fixtures trade
persistently more than 2 std-dev above their 20-day VWAP (strong,
sustained buying), landing in the "stretched but still bullish" bucket
(score 70) rather than the top bucket (100) — a small, expected dip in
their volume component and composite total. TCS (value strategy) is
unaffected; it doesn't use volume_score.

Updated 2026-08-03 (same day): trend_score() gained a 5th bonus —
breaking out of a Bollinger-Band volatility squeeze (bb_bandwidth in the
bottom quartile of its trailing 60-day range, plus price pushing into
the upper band), adapted from evaluating the `ta` library's Bollinger
Band implementation. The existing 4 bonuses (EMA alignment/higher-highs/
higher-lows/50-EMA-rising) summed to exactly 100 on their own, so they
were rescaled by 0.9 (40/20/20/20 -> 36/18/18/18) to make room for the
new +10 squeeze bonus. Neither RELIANCE's nor WIPRO's healthy-uptrend
fixture is currently in a squeeze (both are smoothly, continuously
trending, not coiling out of a quiet base), so their trend component
correctly drops from the old 100.0 cap to the new 90.0 cap (max without
a squeeze) — composite totals dip accordingly. TCS (value strategy)
doesn't use trend_score and is unaffected.
"""

import pytest

from screener.config import load_config
from tests.conftest import make_bull_benchmark, make_healthy_uptrend
from tests.test_regime_value import ModeStub

GOLDEN_RANKING = ["RELIANCE", "WIPRO", "TCS"]
GOLDEN_SCORES = {"RELIANCE": 83.67, "WIPRO": 83.11, "TCS": 92.86}
GOLDEN_COMPONENTS = {
    "RELIANCE": {
        "trend": 90.0,
        "momentum": 80.7,
        "volume": 83.3,
        "relative_strength": 71.2,
        "fundamentals": 92.9,
        "risk": 79.2,
    },
    "WIPRO": {
        "trend": 90.0,
        "momentum": 88.4,
        "volume": 89.7,
        "relative_strength": 50.3,
        "fundamentals": 92.9,
        "risk": 79.9,
    },
    "TCS": {
        "quality": 92.9,
        "cheapness": 100.0,
        "stabilization": 85.0,
        "risk": 91.5,
    },
}
GOLDEN_REJECTIONS = {
    ("INFY", "trend_gate"),
    ("TCS", "trend_gate"),
    ("INFY", "value_veto"),
    ("RELIANCE", "value_veto"),
    ("WIPRO", "value_veto"),
}
GOLDEN_REGIME = ("bull", "Bull")


@pytest.fixture
def golden_scan():
    from screener.pipeline import run_scan

    cfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "providers": {"nse": {"enabled": False}},
        }
    )
    stub = ModeStub(make_bull_benchmark())
    stub.data["RELIANCE"] = make_healthy_uptrend(seed=7)
    stub.data["WIPRO"] = make_healthy_uptrend(seed=10)
    return run_scan(stub, cfg, symbols=["RELIANCE", "WIPRO", "TCS", "INFY"])


def test_golden_ranking_stability(golden_scan):
    assert [c["symbol"] for c in golden_scan.candidates] == GOLDEN_RANKING


def test_golden_score_stability(golden_scan):
    for c in golden_scan.candidates:
        assert c["score"]["total"] == pytest.approx(
            GOLDEN_SCORES[c["symbol"]], abs=1e-9
        ), f"{c['symbol']} composite moved — justify with evidence"


def test_golden_contribution_stability(golden_scan):
    for c in golden_scan.candidates:
        for comp, val in GOLDEN_COMPONENTS[c["symbol"]].items():
            assert c["score"]["components"][comp] == pytest.approx(
                val, abs=1e-9
            ), f"{c['symbol']}.{comp} contribution drifted"


def test_golden_gate_stability(golden_scan):
    assert {
        (r["symbol"], r["stage"]) for r in golden_scan.rejected
    } == GOLDEN_REJECTIONS
    assert (
        golden_scan.regime["label"],
        golden_scan.regime["trend_regime"],
    ) == GOLDEN_REGIME


def test_tqs_is_outside_the_ranking_path():
    """The drift audit's central architectural claim, enforced forever:
    TQS on/off must produce identical rankings and scores."""
    from screener.pipeline import run_scan

    stub = ModeStub(make_bull_benchmark())
    stub.data["RELIANCE"] = make_healthy_uptrend(seed=7)
    stub.data["WIPRO"] = make_healthy_uptrend(seed=10)
    on = run_scan(
        stub,
        load_config(
            overrides={
                "universe": {"refresh_constituents": False},
                "providers": {"nse": {"enabled": False}},
            }
        ),
        symbols=["RELIANCE", "WIPRO", "TCS", "INFY"],
    )
    off = run_scan(
        stub,
        load_config(
            overrides={
                "universe": {"refresh_constituents": False},
                "tqs": {"enabled": False},
                "providers": {"nse": {"enabled": False}},
            }
        ),
        symbols=["RELIANCE", "WIPRO", "TCS", "INFY"],
    )
    assert [c["symbol"] for c in on.candidates] == [c["symbol"] for c in off.candidates]
    assert [c["score"]["total"] for c in on.candidates] == [
        c["score"]["total"] for c in off.candidates
    ]
