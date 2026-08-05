from screener.narrative.confluence import check_consistency


def test_all_agree_scores_high_and_prefers_weekly():
    views = {
        "monthly": {"direction": "up", "stage": 2},
        "weekly": {"direction": "up", "stage": 2},
        "daily": {"direction": "up", "stage": 2},
    }
    result = check_consistency(views)
    assert result["consistent"] is True
    assert result["dominant_timeframe"] == "weekly"
    assert result["confluence_score"] == 95.0  # capped, never a perfect 100


def test_disagreement_scores_lower_and_names_longer_timeframe():
    views = {
        "monthly": {"direction": "up", "stage": 2},
        "weekly": {"direction": "down", "stage": 3},
        "daily": {"direction": "down", "stage": 4},
    }
    result = check_consistency(views)
    assert result["consistent"] is False
    assert result["dominant_timeframe"] == "monthly"
    assert result["confluence_score"] < 100.0
    assert result["notes"]


def test_no_views_returns_safe_default():
    result = check_consistency({})
    assert result["consistent"] is False
    # plan 09 step 4: was 0.0, an honesty-floor violation; now clamped to 5.0
    assert result["confluence_score"] == 5.0
