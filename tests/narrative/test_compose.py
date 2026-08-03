from screener.narrative.compose import compose_narrative


def _base(evidence_bullish, evidence_bearish, rel_volume, obv_rising):
    history = {"trend_quality_note": "Trend persistence above average."}
    evidence = {
        "bullish": evidence_bullish,
        "bearish": evidence_bearish,
        "evidence_score": 70,
    }
    trend = {
        "long_term": "Uptrend",
        "intermediate": "Uptrend",
        "short_term": "Downtrend",
        "conflict_note": "Long-term uptrend intact; short-term pullback in progress",
    }
    wave = {
        "primary": {"label": "Likely corrective leg, down", "confidence_pct": 62},
        "alternates": [{"label": "Alternate: still impulse", "confidence_pct": 38}],
    }
    correction = {"classification": "Healthy Pullback", "why": "shallow pullback"}
    scenarios = [
        {
            "name": "Continuation",
            "probability": 65.0,
            "expected_path": "trend continues",
        },
        {
            "name": "Reversal risk",
            "probability": 35.0,
            "expected_path": "reversal takes hold",
        },
    ]
    rating = {"invalidation": "a close below the 150-day MA"}
    action = {
        "action": "Hold",
        "primary_driver": "Long-term uptrend intact; orderly pullback.",
        "conditions_to_change": ["weekly close below the 150-day MA → Reduce"],
    }
    snapshot = {"rel_volume": rel_volume, "obv_rising": obv_rising}
    return compose_narrative(
        "TCS",
        "Stage 2 — Advancing",
        "2A",
        "Early Breakout (highest opportunity)",
        trend,
        wave,
        history,
        evidence,
        correction,
        scenarios,
        rating,
        action,
        snapshot,
    )


def test_bullish_narrative_has_all_required_sections():
    text = _base(["rising volume"], [], 1.5, True)
    assert "Stage 2" in text
    assert "2A" in text
    assert "Supporting evidence" in text
    assert "Contradicting evidence" in text
    assert "Most likely next" in text
    assert "invalidated by" in text
    assert "accumulation" in text


def test_bearish_narrative_mentions_distribution():
    text = _base([], ["falling volume"], 0.5, False)
    assert "distribution" in text.lower()
    assert "Sellers currently have control" in text


def test_decision_first_and_coherent_divergence():
    text = _base(["rising volume"], [], 1.5, True)
    # divergence sits in one coherent trend line, not two headline claims
    assert "Long-term Uptrend" in text
    assert "short-term Downtrend" in text
    assert "short-term pullback in progress" in text
    # action line carries the honesty qualifier and comes last
    assert "heuristic · not backtested" in text
    assert text.rstrip().index("Action:") > text.index("Long-term Uptrend")
    # no raw impulse-count phrasing survived
    assert "impulse legs and" not in text
