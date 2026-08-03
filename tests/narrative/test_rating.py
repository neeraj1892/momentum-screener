import pytest

from screener.config import load_config
from screener.narrative.context import NarrativeContext
from screener.narrative.rating import RATINGS, build_rating


@pytest.mark.parametrize(
    "stage,score,consistent,expected",
    [
        (2, 80, True, "Very Strong Technical Structure"),
        (2, 60, True, "Strong Technical Structure"),
        (2, 52, True, "Constructive"),
        (2, 30, True, "Neutral"),
        (3, 40, True, "Weakening"),
        (3, 10, True, "Distribution"),
        (4, 40, True, "Distribution"),
        (4, 20, True, "High Risk"),
        (4, 5, True, "Avoid"),
    ],
)
def test_rating_matrix(stage, score, consistent, expected):
    cfg = load_config()
    ctx = NarrativeContext(
        stage=stage,
        snapshot={},
        leg=None,
        confluence={"consistent": consistent, "notes": []},
    )
    evidence = {"bullish": ["x"], "bearish": ["y"], "evidence_score": score}
    result = build_rating(ctx, evidence, {"consistent": consistent, "notes": []}, cfg)
    assert result["rating"] == expected
    assert result["rating"] in RATINGS
    assert result["invalidation"]
