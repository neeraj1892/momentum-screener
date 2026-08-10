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

Updated 2026-08-03 (five-persona review, Phase 0 step 2): high_52w/low_52w
now read the prior 252 bars' intraday highs/lows, EXCLUDING today's bar
(previously `close.tail(252).max()/.min()`, which used closes and always
included today — so a stock could never trade "above its own 52-week
high" and breakout_signal could never fire). Every distance-to-52w-high
consumer moves: TCS's cheapness component drops 100.0 -> 80.0 (value.py's
"drawdown depth in the sweet spot" no longer gets a same-bar boost from
folding today's close into the high), and WIPRO's momentum candidate now
fails the risk_reward gate (recommender.py's resistance-distance math
uses the same corrected high_52w) and drops out of the ranking entirely,
picking up a risk_reward rejection alongside its prior value_veto.

Updated 2026-08-05 (plan 11 review remediation, Phase 3 step 14):
`build_trade_plan` used to compute the stop floor, resistance-distance
upside, and entry zone from `close`, then apply the resulting percentage
to `base = entry` in `assemble_plan` — for a pending buy-stop (entry above
close), this made `target_2 = entry * high_52w / close`, mathematically
guaranteed ABOVE the very resistance level that was supposed to cap it.
Fixed by deriving stop/upside/entry-zone from `entry` throughout (entry is
what actually gets filled). WIPRO's healthy-uptrend fixture has a pending
breakout (`already_triggered` False, entry = the 20-day high, above
today's close): its resistance-distance is now measured from that higher
entry instead of close, shrinking just enough to clear the risk_reward
gate it was previously just under — WIPRO rejoins the momentum ranking,
losing its risk_reward rejection but keeping its value_veto one (the value
strategy still correctly rejects it; that gate is unrelated to this fix).
It ranks second (momentum, regime-favored) behind RELIANCE by score, ahead
of TCS (value, higher raw score but not the favored mode). RELIANCE and
TCS are both already-triggered (entry == close), so their trade plans and
scores are unaffected — only WIPRO's numbers move.

Updated 2026-08-07 (quality-screen surfacing change): value_momentum no
longer HARD-rejects at its value/trend gates — free fundamental data is too
thin to gate on, so it now scores every tradable name, ranks by match_quality
(full/value-only/trend-only/weak) and flags what each missed. Consequence for
this fixture: value_momentum evaluates TCS all the way through to the
risk_reward gate (previously it stopped at trend_gate, a tuple already in the
set), where TCS's momentum-shaped trade plan is rejected — adding the one new
rejection ('TCS', 'risk_reward'). RELIANCE/WIPRO become value_momentum
candidates rather than rejections (they clear tradability/risk/risk_reward),
so no rejection tuples are removed.

Updated 2026-08-10 (re-pin after two committed, evidence-backed changes that
were never re-pinned): (1) MACD+OBV cut from the momentum scorer (commit
0cb9ecf, A/B-validated) lowered momentum unevenly — RELIANCE fell more than
WIPRO, so WIPRO (81.82) now edges RELIANCE (81.56) for the #1 momentum slot.
(2) The 2026-08-07 value_momentum change (above) means RELIANCE/WIPRO/INFY now
appear as value_momentum candidates, so the candidate list carries duplicate
symbols across strategies. GOLDEN_SCORES/GOLDEN_COMPONENTS are therefore keyed
by (strategy, symbol) — a bare symbol can't distinguish momentum-RELIANCE from
value_momentum-RELIANCE. Rejections and regime are unchanged.
"""

import pytest

from screener.config import load_config
from tests.conftest import make_bull_benchmark, make_healthy_uptrend
from tests.test_regime_value import ModeStub

GOLDEN_RANKING = ["WIPRO", "RELIANCE", "TCS", "RELIANCE", "WIPRO", "INFY"]
GOLDEN_SCORES = {
    ("momentum", "WIPRO"): 81.82,
    ("momentum", "RELIANCE"): 81.56,
    ("value", "TCS"): 87.86,
    ("value_momentum", "RELIANCE"): 71.72,
    ("value_momentum", "WIPRO"): 71.7,
    ("value_momentum", "INFY"): 49.28,
}
GOLDEN_COMPONENTS = {
    ("momentum", "WIPRO"): {
        "trend": 90.0,
        "momentum": 84.6,
        "volume": 86.2,
        "relative_strength": 50.3,
        "fundamentals": 92.9,
        "risk": 79.9,
    },
    ("momentum", "RELIANCE"): {
        "trend": 90.0,
        "momentum": 74.3,
        "volume": 77.8,
        "relative_strength": 71.2,
        "fundamentals": 92.9,
        "risk": 79.2,
    },
    ("value", "TCS"): {
        "quality": 92.9,
        "cheapness": 80.0,
        "stabilization": 85.0,
        "risk": 91.5,
    },
    ("value_momentum", "RELIANCE"): {"value": 87.19, "momentum": 81.56},
    ("value_momentum", "WIPRO"): {"value": 86.89, "momentum": 81.82},
    ("value_momentum", "INFY"): {"value": 84.92, "momentum": 55.87},
}
GOLDEN_REJECTIONS = {
    ("INFY", "trend_gate"),
    ("TCS", "trend_gate"),
    ("INFY", "value_veto"),
    ("RELIANCE", "value_veto"),
    ("WIPRO", "value_veto"),
    ("TCS", "risk_reward"),  # value_momentum now evaluates TCS past its
    # (former) trend-gate hard-reject; see 2026-08-07 docstring note.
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
            GOLDEN_SCORES[(c["strategy"], c["symbol"])], abs=1e-9
        ), f"{c['strategy']}/{c['symbol']} composite moved — justify with evidence"


def test_golden_contribution_stability(golden_scan):
    for c in golden_scan.candidates:
        for comp, val in GOLDEN_COMPONENTS[(c["strategy"], c["symbol"])].items():
            assert c["score"]["components"][comp] == pytest.approx(
                val, abs=1e-9
            ), f"{c['strategy']}/{c['symbol']}.{comp} contribution drifted"


def test_golden_gate_stability(golden_scan):
    assert {
        (r["symbol"], r["stage"]) for r in golden_scan.rejected
    } == GOLDEN_REJECTIONS
    assert (
        golden_scan.regime["label"],
        golden_scan.regime["trend_regime"],
    ) == GOLDEN_REGIME


def test_every_pick_has_position_sizing(golden_scan):
    """Regression: pipeline.run_scan never attached core/risk.py sizing to
    scan picks — the dashboard could show a pick with no answer to "how
    many shares?" or "how much am I risking?"."""
    assert golden_scan.candidates
    for c in golden_scan.candidates:
        sizing = c["sizing"]
        assert sizing["qty"] > 0
        assert sizing["position_value"] > 0
        assert sizing["capital_at_risk"] > 0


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
