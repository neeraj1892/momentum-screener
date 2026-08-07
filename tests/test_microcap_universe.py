from screener.config import load_config
from screener.data.universe import (
    load_broad_listed_universe,
    load_microcap_constituents,
)
from screener.microcap.engine import classify_cap_tier, microcap_membership


def test_broad_listed_universe_snapshot_clean():
    # Offline: reads the bundled EQUITY_L snapshot (the broad candidate pool
    # for the genuine micro-cap screen). ~2000 EQ names, clean shape.
    df = load_broad_listed_universe(refresh=False)
    assert len(df) > 1500
    assert list(df.columns) == ["symbol", "name", "industry"]
    assert df["symbol"].is_unique
    assert not df["symbol"].str.startswith("DUMMY").any()


def test_snapshot_microcap_constituents_clean():
    # refresh=False (offline/test mode) skips the live NSE fetch and reads
    # the bundled snapshot — same pattern as
    # tests/test_universe_config.py::test_snapshot_constituents_clean.
    df = load_microcap_constituents(refresh=False)
    assert len(df) > 200
    assert not df["symbol"].str.startswith("DUMMY").any()
    assert df["symbol"].is_unique


def test_microcap_membership_matches_loader():
    df = load_microcap_constituents(refresh=False)
    membership = microcap_membership(refresh=False)
    assert isinstance(membership, frozenset)
    assert membership == frozenset(df["symbol"])


def _cfg():
    return load_config()


def test_classify_cap_tier_membership_hit_no_market_cap_is_unconfirmed():
    # No market cap to check against the ceiling -- kept as "micro" from
    # the index alone, but flagged unconfirmed rather than silently trusted.
    cfg = _cfg()
    membership = frozenset({"TINYCO"})
    result = classify_cap_tier(
        "TINYCO", market_cap=None, membership=membership, cfg=cfg
    )
    assert result["tier"] == "micro"
    assert result["basis"] == "index_membership_unconfirmed"
    assert result["agrees"] is None
    assert result["note"]  # explicit, non-empty


def test_classify_cap_tier_market_cap_fallback():
    cfg = _cfg()
    membership = frozenset()  # not a member
    # Rs 8,000 Cr = 8000 * 1e7
    result = classify_cap_tier(
        "MIDCO", market_cap=8000 * 1e7, membership=membership, cfg=cfg
    )
    assert result["basis"] == "market_cap"
    assert result["tier"] == "small"
    assert result["market_cap_crore"] == 8000
    assert result["agrees"] is None


def test_classify_cap_tier_neither_available():
    cfg = _cfg()
    result = classify_cap_tier(
        "UNKNOWNCO", market_cap=None, membership=frozenset(), cfg=cfg
    )
    assert result["tier"] is None
    assert result["basis"] is None
    assert result["market_cap_crore"] is None
    assert result["note"]  # explicit, non-empty


def test_classify_cap_tier_membership_and_market_cap_agree():
    cfg = _cfg()
    membership = frozenset({"SMALLCO"})
    # Rs 500 Cr is under micro_cap_max_crore (1000) -> threshold also says micro
    result = classify_cap_tier(
        "SMALLCO", market_cap=500 * 1e7, membership=membership, cfg=cfg
    )
    assert result["tier"] == "micro"
    assert result["basis"] == "index_membership"
    assert result["agrees"] is True
    assert result["note"] is None


def test_classify_cap_tier_membership_priced_like_smallcap_is_relabeled():
    # The core scenario this ceiling exists for: an NSE "Microcap 250"
    # member whose actual market cap reads like a small-cap, not a
    # micro-cap. The index NAME no longer wins -- the number does.
    cfg = _cfg()
    membership = frozenset({"NOTREALLYMICRO"})
    # Rs 8,000 Cr is above micro_cap_max_crore (1000) but under
    # small_cap_max_crore (20000) -> relabeled "small", not "micro".
    result = classify_cap_tier(
        "NOTREALLYMICRO", market_cap=8000 * 1e7, membership=membership, cfg=cfg
    )
    assert result["tier"] == "small"
    assert result["basis"] == "market_cap_relabel"
    assert result["agrees"] is False
    assert result["note"] and "NOTREALLYMICRO" in result["note"]
    assert "relabeled" in result["note"]


def test_classify_cap_tier_membership_and_market_cap_disagree():
    cfg = _cfg()
    membership = frozenset({"BIGCO"})
    # Rs 50,000 Cr is well above small_cap_max_crore (20000) -> threshold says mid_or_larger
    result = classify_cap_tier(
        "BIGCO", market_cap=50_000 * 1e7, membership=membership, cfg=cfg
    )
    assert result["tier"] == "mid_or_larger"  # the ceiling overrides the index name
    assert result["basis"] == "market_cap_relabel"
    assert result["agrees"] is False  # but the disagreement is surfaced, not hidden
    assert result["note"] and "BIGCO" in result["note"]


def test_classify_cap_tier_threshold_boundaries():
    cfg = _cfg()
    membership = frozenset()
    micro_max = float(cfg.microcap.micro_cap_max_crore)
    small_max = float(cfg.microcap.small_cap_max_crore)

    at_micro_ceiling = classify_cap_tier(
        "X", market_cap=micro_max * 1e7, membership=membership, cfg=cfg
    )
    assert at_micro_ceiling["tier"] == "micro"

    just_above_micro = classify_cap_tier(
        "X", market_cap=(micro_max + 1) * 1e7, membership=membership, cfg=cfg
    )
    assert just_above_micro["tier"] == "small"

    at_small_ceiling = classify_cap_tier(
        "X", market_cap=small_max * 1e7, membership=membership, cfg=cfg
    )
    assert at_small_ceiling["tier"] == "small"

    just_above_small = classify_cap_tier(
        "X", market_cap=(small_max + 1) * 1e7, membership=membership, cfg=cfg
    )
    assert just_above_small["tier"] == "mid_or_larger"
