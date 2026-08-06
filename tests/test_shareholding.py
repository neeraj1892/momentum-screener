"""Plan 11 step 34, decision 5: promoter shareholding/pledge — manual CSV
only, dormant until provided, same pattern as earnings.py."""

from screener.shareholding import load_shareholding, pledge_veto


def test_load_shareholding_empty_when_no_file(tmp_path):
    assert load_shareholding(tmp_path / "nope.csv") == {}


def test_load_shareholding_parses_csv(tmp_path):
    path = tmp_path / "shareholding.csv"
    path.write_text(
        "symbol,promoter_pct,pledged_pct,as_of\n"
        "RELIANCE,50.3,0.0,2026-06-30\n"
        "SOMECO,45.0,35.0,2026-06-30\n"
    )
    out = load_shareholding(path)
    # legacy 4-column CSV: the screener-enrichment columns default to None
    assert out["RELIANCE"] == {
        "promoter_pct": 50.3,
        "pledged_pct": 0.0,
        "as_of": "2026-06-30",
        "inst_pct": None,
        "inst_pct_prev": None,
        "roce_trend": None,
    }
    assert out["SOMECO"]["pledged_pct"] == 35.0


def test_load_shareholding_reads_screener_enrichment_columns(tmp_path):
    """The screener.in scraper writes 3 extra columns; load them through."""
    path = tmp_path / "shareholding.csv"
    path.write_text(
        "symbol,promoter_pct,pledged_pct,as_of,inst_pct,inst_pct_prev,roce_trend\n"
        "JPPOWER,24.0,73.0,2026-06-30,17.9,23.61,rising\n"
    )
    row = load_shareholding(path)["JPPOWER"]
    assert row["inst_pct"] == 17.9
    assert row["inst_pct_prev"] == 23.61
    assert row["roce_trend"] == "rising"


def test_load_shareholding_tolerates_excel_bom(tmp_path):
    """Plan 11 review remediation step 24c: an Excel-written CSV commonly
    carries a UTF-8 BOM, which without an explicit encoding lands on the
    first header ('symbol' -> '﻿symbol'), so `row.get("symbol")`
    always returns "" and the pledge veto silently never fires for
    anyone."""
    path = tmp_path / "shareholding.csv"
    path.write_bytes(
        "symbol,promoter_pct,pledged_pct,as_of\nRELIANCE,50.3,35.0,2026-06-30\n".encode(
            "utf-8-sig"
        )
    )
    out = load_shareholding(path)
    assert "RELIANCE" in out
    assert out["RELIANCE"]["pledged_pct"] == 35.0


def test_load_shareholding_tolerates_missing_fields(tmp_path):
    path = tmp_path / "shareholding.csv"
    path.write_text("symbol,promoter_pct,pledged_pct,as_of\nRELIANCE,,,2026-06-30\n")
    out = load_shareholding(path)
    assert out["RELIANCE"]["promoter_pct"] is None
    assert out["RELIANCE"]["pledged_pct"] is None


def test_pledge_veto_fires_above_threshold():
    row = {"pledged_pct": 35.0}
    v = pledge_veto(row, threshold_pct=20.0)
    assert v is not None
    assert "35%" in v
    assert "P1" in v


def test_pledge_veto_silent_below_threshold():
    assert pledge_veto({"pledged_pct": 5.0}, threshold_pct=20.0) is None


def test_pledge_veto_none_when_no_data():
    assert pledge_veto(None) is None
    assert pledge_veto({"pledged_pct": None}) is None
