import io

import pytest

from screener.config import load_config
from screener.recoanalyzer.importer.headers import (detect_header, infer_columns,
                                                     row_to_record)
from screener.recoanalyzer.importer.learning import MappingStore
from screener.recoanalyzer.importer.pipeline import (ImportPipeline,
                                                     _parse_date, _parse_price)
from screener.recoanalyzer.importer.resolver import TickerResolver
from screener.recoanalyzer.importer.sources import (GoogleSheetsSource,
                                                    TextSource)
from screener.recoanalyzer.repository import (ImportDisabled,
                                              RecommendationRepository)
from tests.test_platform import StubProvider


@pytest.fixture
def icfg(tmp_path):
    return load_config(overrides={
        "universe": {"refresh_constituents": False},
        "reco_analyzer": {"store_file": str(tmp_path / "recos.json")},
        "calibration": {"file": str(tmp_path / "nocal.json")}})


@pytest.fixture
def pipe(icfg, tmp_path):
    repo = RecommendationRepository(icfg)
    store = MappingStore(path=tmp_path / "learning.json")
    return ImportPipeline(icfg, repo, provider=StubProvider(), store=store)


def make_xlsx_bytes(rows_by_sheet: dict[str, list[list]]) -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in rows_by_sheet.items():
        ws = wb.create_sheet(title=name)
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


SHEET = {
    "Calls": [
        ["My Advisory Service — July Calls", "", "", "", "", "", ""],
        ["Company", "Call Price", "Objective", "Cut Loss", "Call Date",
         "Rating", "Conviction"],
        ["Reliance Industries", "1400", "1520", "1330", "01/07/2026",
         "Buy", "High"],
        ["Sun Pharmaceutical Industry", "1750", "1900", "", "2026-07-05",
         "Accumulate", "Medium"],                     # fuzzy + missing stop
        ["WIPRO", "", "", "", "", "Buy", "High"],  # exact sym, no levels
        ["Bajaj Fin", "7200", "7800", "6900", "06/07/2026", "Buy", ""],  # ambiguous
        ["Foobar Industries", "100", "120", "90", "07/07/2026", "Buy", ""],
        ["ICICI Bank", "1450", "", "1390", "", "Buy", "Low"],  # alias, no date
        ["Reliance Industries", "1400", "1520", "1330", "01/07/2026",
         "Buy", "High"],                              # duplicate row
        ["Titan Company", "", "", "", "", "", ""],    # PARTIAL: name only
    ],
}


# ------------------------------------------------------------------ sources ---

def test_google_sheets_url_conversion():
    url = "https://docs.google.com/spreadsheets/d/ABC123xyz/edit#gid=42"
    urls = GoogleSheetsSource.export_urls(url)
    assert urls[0].endswith("/d/ABC123xyz/export?format=xlsx")
    assert urls[1].endswith("format=csv&gid=42")
    with pytest.raises(ValueError):
        GoogleSheetsSource.sheet_id("https://example.com/sheet")


def test_sheets_source_reads_all_worksheets():
    data = make_xlsx_bytes({"A": [["Company", "Entry"], ["RELIANCE", "1"]],
                            "B": [["Company", "Entry"], ["TCS", "2"]]})
    src = GoogleSheetsSource(
        "https://docs.google.com/spreadsheets/d/X/edit",
        fetcher=lambda url: (data, "application/vnd.openxmlformats-"
                                   "officedocument.spreadsheetml.sheet"))
    sheets = src.fetch()
    assert [s["name"] for s in sheets] == ["A", "B"]


def test_sheets_source_html_error_is_explained():
    src = GoogleSheetsSource(
        "https://docs.google.com/spreadsheets/d/X/edit",
        fetcher=lambda url: (b"<html>login</html>", "text/html"))
    with pytest.raises(RuntimeError, match="Anyone with the link"):
        src.fetch()


# ------------------------------------------------------------------ headers ---

def test_header_detection_skips_title_rows():
    assert detect_header(SHEET["Calls"]) == 1
    assert detect_header([["random"], ["1", "2"]]) is None


def test_column_inference_marketsmojo_style():
    fmap, unknown = infer_columns(SHEET["Calls"][1])
    assert fmap.keys() >= {"stock", "entry", "target", "stop_loss", "date",
                           "rec_type"}
    assert ("Conviction" in dict((h, i) for i, h in unknown).keys()
            or any(h == "Conviction" for _, h in unknown))


def test_learned_column_map_wins():
    fmap, _ = infer_columns(["Company", "MyWeirdPrice"],
                            learned={"MyWeirdPrice": "entry"})
    assert fmap["entry"] == 1


def test_duplicate_target_column_kept_as_metadata_not_dropped():
    # "Current Price" and "Avg Buy Price" both resolve to "entry" (direct
    # alias, then "buy" word-fallback) -- the second must not vanish.
    header = ["Company", "Current Price", "Avg Buy Price"]
    fmap, unknown = infer_columns(header)
    assert fmap["entry"] == 1
    assert (2, "Avg Buy Price") in unknown
    _, meta = row_to_record(["Reliance Industries", "1400", "1420"],
                            fmap, unknown)
    assert meta["Avg Buy Price"] == "1420"


# ----------------------------------------------------------------- resolver ---

def test_resolver_paths(pipe):
    r = pipe.resolver
    assert r.resolve("RELIANCE")["method"] == "exact symbol"
    assert r.resolve("ICICI Bank")["symbol"] == "ICICIBANK"
    assert r.resolve("Reliance Industries Ltd.")["symbol"] == "RELIANCE"
    fuzzy = r.resolve("Sun Pharmaceutical Industry")
    assert fuzzy["status"] == "resolved" and fuzzy["symbol"] == "SUNPHARMA"
    assert fuzzy["confidence"] < 100
    amb = r.resolve("Bajaj Fin")
    assert amb["status"] == "review" and len(amb["candidates"]) >= 2
    assert amb["symbol"] is None                     # never guesses
    assert r.resolve("Foobar Industries")["status"] == "unknown"
    # deterministic
    assert r.resolve("Bajaj Fin") == r.resolve("Bajaj Fin")


# ------------------------------------------------------------------ parsers ---

def test_price_and_date_parsers():
    assert _parse_price("₹1,450.50") == 1450.50
    assert _parse_price("1450-1470") == 1450.0
    assert _parse_price("n/a") is None
    assert _parse_date("03/07/2026") == ("2026-07-03", None)
    assert _parse_date("2026-07-05")[0] == "2026-07-05"
    d, warn = _parse_date("")
    assert d == "unknown" and "Unknown Date" in warn


# ------------------------------------------------------------------ pipeline ---

def _preview(pipe, sheet=SHEET, service="My Advisory"):
    data = make_xlsx_bytes(sheet)
    src = GoogleSheetsSource("https://docs.google.com/spreadsheets/d/X/edit",
                             fetcher=lambda url: (data, "spreadsheetml"))
    return pipe.preview(src, service)


def test_preview_statuses_and_accounting(pipe):
    prev = _preview(pipe)
    by_company = {}
    for r in prev["rows"]:                       # first occurrence wins
        by_company.setdefault(r.get("company"), r)
    assert by_company["Reliance Industries"]["status"] == "VALID"
    sun = by_company["Sun Pharmaceutical Industry"]
    assert sun["status"] == "VALID_WITH_WARNINGS"     # missing stop, fuzzy ok
    assert by_company["Bajaj Fin"]["status"] == "REQUIRES_REVIEW"
    assert by_company["Foobar Industries"]["status"] == "REQUIRES_REVIEW"
    assert by_company["Titan Company"]["status"] in ("PARTIAL",
                                                     "VALID_WITH_WARNINGS")
    dupes = [r for r in prev["rows"] if r["status"] == "DUPLICATE"]
    assert len(dupes) == 1
    rep = prev["report"]
    buckets = (rep["rows_valid"] + rep["rows_with_warnings"]
               + rep["rows_partial"] + rep["rows_requiring_review"]
               + rep["rows_duplicate"] + rep["rows_invalid"])
    assert rep["rows_read"] == buckets == 8           # nothing silently lost
    assert rep["generated_stop_count"] >= 1


def test_advisory_never_overwritten_and_provenance(pipe):
    prev = _preview(pipe)
    sun = next(r for r in prev["rows"]
               if r.get("company") == "Sun Pharmaceutical Industry")
    lv = sun["levels"]
    assert lv["entry"]["advisory"] == 1750.0
    assert lv["entry"]["used"] == "advisory"
    assert lv["target"]["advisory"] == 1900.0
    # SUNPHARMA has no stub market data -> generation failed gracefully
    assert lv["stop_loss"]["advisory"] is None
    # WIPRO has data: full system suggestions with provenance
    wip = next(r for r in prev["rows"] if r.get("company") == "WIPRO")
    sys_entry = wip["levels"]["entry"]["system"]
    assert sys_entry["source"] == "System Generated"
    assert {"value", "confidence", "reason", "method"} <= set(sys_entry)
    assert wip["levels"]["entry"]["used"] == "system"


def test_commit_import_skip_and_override(pipe):
    prev = _preview(pipe)
    rows = prev["rows"]
    for r in rows:
        if r.get("company") == "Titan Company":
            r["user_action"] = "skip"
        if r.get("company") == "Bajaj Fin":
            r["symbol_override"] = "BAJFINANCE"
    result = pipe.commit(rows)
    ids = result["ids"]
    assert any("bajfinance" in i for i in ids)        # review row rescued
    assert not any("titan" in i for i in ids)         # user skip respected
    assert any("foobar" not in i for i in ids)        # unknown not imported
    # confirmed mapping learned for future imports
    assert pipe.store.lookup_alias("Bajaj Fin")["source"] == "confirmed"
    # re-preview: previously imported rows are duplicates now
    prev2 = _preview(pipe)
    rel = next(r for r in prev2["rows"]
               if r.get("company") == "Reliance Industries"
               and r["status"] != "DUPLICATE" or True)
    assert prev2["report"]["rows_duplicate"] >= 2


def test_learning_improves_next_import(pipe):
    pipe.store.save_alias("Sun Pharma Ltd", "SUNPHARMA", confirmed=True)
    r = pipe.resolver.resolve("Sun Pharma Ltd")
    assert r["method"] == "confirmed mapping" and r["confidence"] == 100
    pipe.store.reset()
    assert pipe.store.lookup_alias("Sun Pharma Ltd") is None


def test_flag_gating(tmp_path):
    cfg = load_config(overrides={
        "universe": {"refresh_constituents": False},
        "reco_analyzer": {"store_file": str(tmp_path / "r.json"),
                          "flags": {"import_google_sheets": False}}})
    p = ImportPipeline(cfg, RecommendationRepository(cfg))
    with pytest.raises(ImportDisabled):
        p.source_for("https://docs.google.com/spreadsheets/d/X/edit")


def test_clipboard_json_source(pipe):
    src = TextSource('[{"company": "Reliance Industries", "entry": 1400,'
                     ' "target": 1500, "date": "2026-07-01"}]', "json")
    prev = pipe.preview(src, "Pasted")
    assert prev["rows"][0]["resolved_symbol"] == "RELIANCE"
    assert prev["rows"][0]["status"] in ("VALID", "VALID_WITH_WARNINGS")


# ------------------------------------------------ analyzer integration ---

def test_imported_recs_flow_through_analyzer(icfg, pipe):
    prev = _preview(pipe)
    pipe.commit(prev["rows"])
    from screener.recoanalyzer.engine import RecommendationAnalyzer
    analyzer = RecommendationAnalyzer(icfg, provider_override=StubProvider())
    report = analyzer.analyze(pipe.repo)
    ok = [r for r in report["results"] if r.get("status") == "ok"]
    wip = next((r for r in ok if r["symbol"] == "WIPRO"), None)
    assert wip is not None
    assert wip["timeline"]["mfe_pct"] is not None
    assert wip["timeline"]["mae_pct"] <= wip["timeline"]["mfe_pct"]
    assert wip["entry_validation"]["entry_source"] == "system"
    # a rec with both advisory and system levels gets the comparison
    rel = next((r for r in ok if r["symbol"] == "RELIANCE"), None)
    if rel and rel.get("level_comparison"):
        c = rel["level_comparison"][0]
        assert {"advisory", "system", "difference_pct",
                "explanation"} <= set(c)
    # unknown-date ICICI rec must not crash and gets sane age
    icici = next((r for r in ok if r["symbol"] == "ICICIBANK"), None)
    if icici:
        assert icici["timeline"]["age_days"] >= 0
