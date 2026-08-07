"""Phase 1 tests for the AMFI/mfapi mutual-fund provider.

Parser/classification/cache tests are deterministic (monkeypatched requests --
no network, CI-safe). One live-fetch test covers the plan's "fetch a real
scheme, len>1000" checklist item and self-skips when the network is unreachable.
Contract under test: `plans/mf-data-contract.md`.
"""

from __future__ import annotations

import pandas as pd
import pytest

from screener.data import amfi_provider as ap

# Minimal NAVAll.txt sample exercising: header-driven category grouping, AMC
# tracking, direct/regular + growth/idcw parsing, and sector derivation
# (keyword hit + unclassified fallback).
SAMPLE_NAVALL = """Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Net Asset Value;Date

Open Ended Schemes(Equity Scheme - Large Cap Fund)

Aditya Birla Sun Life Mutual Fund
100001;INF1;INF2;Aditya Birla Large Cap Fund - DIRECT - Growth;100.5;06-Aug-2026
100002;INF3;INF4;Aditya Birla Large Cap Fund - Regular - IDCW;90.2;06-Aug-2026

Open Ended Schemes(Equity Schemes - Thematic Fund)

ICICI Prudential Mutual Fund
200001;INF5;;ICICI Pharma Healthcare Fund - Direct Plan - Growth;55.1;06-Aug-2026
200002;;;ICICI Special Opportunities Fund - Direct - Growth;12.0;06-Aug-2026
"""

# newest-first, dd-mm-yyyy, string nav -- exactly mfapi's shape.
SAMPLE_HISTORY = {
    "meta": {"scheme_category": "Equity Scheme - Value Fund"},
    "data": [
        {"date": "06-08-2026", "nav": "12.500"},
        {"date": "05-08-2026", "nav": "12.000"},
        {"date": "04-08-2026", "nav": "11.000"},
    ],
    "status": "SUCCESS",
}


def test_parse_navall_groups_and_tracks_amc():
    rows = ap._parse_navall(SAMPLE_NAVALL)
    assert len(rows) == 4
    by_code = {r["scheme_code"]: r for r in rows}
    assert by_code[100001]["fund_house"] == "Aditya Birla Sun Life Mutual Fund"
    assert by_code[100001]["amfi_category"] == "Equity Scheme - Large Cap Fund"
    assert by_code[200001]["fund_house"] == "ICICI Prudential Mutual Fund"
    assert by_code[200001]["amfi_category"] == "Equity Schemes - Thematic Fund"


def test_classify_category_equity_and_plan():
    ac, cat, sector = ap.classify_category(
        "Aditya Birla Large Cap Fund - DIRECT - Growth",
        "Equity Scheme - Large Cap Fund",
    )
    assert ac == "equity"
    assert cat == "Equity Scheme - Large Cap Fund"
    assert sector is None
    assert ap._plan_option("... - DIRECT - Growth") == ("Direct", "Growth")
    assert ap._plan_option("... - Regular - IDCW") == ("Regular", "IDCW")
    assert ap._is_direct_growth("Foo - Direct Plan - Growth") is True
    assert ap._is_direct_growth("Foo - Regular - Growth") is False


def test_classify_sector_keyword_and_unclassified():
    # keyword hit
    _, _, sector = ap.classify_category(
        "ICICI Pharma Healthcare Fund - Direct - Growth",
        "Equity Schemes - Thematic Fund",
    )
    assert sector == "Pharma & Healthcare"
    # no keyword -> explicit unclassified bucket (chosen fallback, not a forced sector)
    _, _, sector2 = ap.classify_category(
        "ICICI Special Opportunities Fund - Direct - Growth",
        "Equity Schemes - Sectoral Fund",
    )
    assert sector2 == ap._THEMATIC_FALLBACK
    # both sectoral naming generations normalize to the same category label
    _, cat_a, _ = ap.classify_category("X", "Equity Scheme - Sectoral/ Thematic")
    _, cat_b, _ = ap.classify_category("X", "Equity Schemes - Thematic Fund")
    assert cat_a == cat_b == "Equity Scheme - Sectoral/Thematic"


def test_list_schemes_direct_growth_filter_and_cache_hit(tmp_path, monkeypatch):
    calls = {"n": 0}

    class _Resp:
        text = SAMPLE_NAVALL

        def json(self):  # not used here
            return {}

    def fake_get(url, timeout=0):
        calls["n"] += 1
        return _Resp()

    monkeypatch.setattr(ap.requests, "get", fake_get)
    prov = ap.AMFIProvider(cache_dir=tmp_path)

    df = prov.list_schemes()
    assert len(df) == 4
    assert set(df["asset_class"]) == {"equity"}

    dg = prov.list_schemes(direct_growth_only=True)
    # 100001 (Direct+Growth) and both 200001/200002 (Direct+Growth); 100002 is Regular/IDCW
    assert sorted(dg["scheme_code"]) == [100001, 200001, 200002]

    # second/third calls served from disk cache -> requests.get hit exactly once
    assert calls["n"] == 1


def test_get_nav_history_parses_ascending_float(tmp_path, monkeypatch):
    class _Resp:
        def json(self):
            return SAMPLE_HISTORY

    monkeypatch.setattr(ap.requests, "get", lambda url, timeout=0: _Resp())
    prov = ap.AMFIProvider(cache_dir=tmp_path)
    nav = prov.get_nav_history(103490)

    assert nav.name == "nav"
    assert list(nav.index) == sorted(nav.index)  # ascending
    assert nav.dtype == float
    assert nav.iloc[0] == 11.0 and nav.iloc[-1] == 12.5
    assert isinstance(nav.index, pd.DatetimeIndex)


@pytest.mark.parametrize("code", [103490])  # Quantum Value Fund - Direct Growth
def test_live_nav_history_over_1000_points(code):
    """Live checklist item: a real Direct-Growth equity fund has >1000 daily
    NAVs, ascending, float. Skips when the network/source is unavailable."""
    requests = pytest.importorskip("requests")
    prov = ap.AMFIProvider(cache_dir=".cache")
    try:
        nav = prov.get_nav_history(code)
    except (requests.RequestException, OSError) as exc:
        pytest.skip(f"network unavailable: {exc}")
    assert len(nav) > 1000
    assert list(nav.index) == sorted(nav.index)
    assert nav.dtype == float
