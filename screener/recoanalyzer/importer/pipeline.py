"""Import pipeline: source -> worksheets -> headers -> records -> resolution
-> validation -> enrichment -> system levels -> preview/commit + reports.

Design rules (enforced here, tested in tests/test_importer.py):
- never silently discard a row: every row lands in exactly one bucket and
  problematic rows carry problem, severity, and suggested fix;
- never fabricate advisory data: missing values stay missing; system
  suggestions live in provenance with confidence/reason/method;
- never guess ambiguous tickers: multiple matches -> REQUIRES_REVIEW;
- reuse everything: repository, models, universe (NSE master data),
  recommender plan engine, provider stack. No parallel business logic.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime

from ...config import Config
from ...data.universe import load_constituents
from ..models import Recommendation, make_id, normalize_type
from ..repository import ImportDisabled, RecommendationRepository
from .headers import detect_header, infer_columns, is_header_like, row_to_record
from .learning import MappingStore
from .levels import build_level_provenance, suggest_levels
from .resolver import TickerResolver
from .sources import FileSource, GoogleSheetsSource, ImportSource, TextSource

log = logging.getLogger(__name__)

VALID = "VALID"
VALID_WITH_WARNINGS = "VALID_WITH_WARNINGS"
PARTIAL = "PARTIAL"
REQUIRES_REVIEW = "REQUIRES_REVIEW"
INVALID = "INVALID"
DUPLICATE = "DUPLICATE"

_IMPORTABLE = (VALID, VALID_WITH_WARNINGS, PARTIAL)


class ImportPipeline:
    def __init__(
        self,
        cfg: Config,
        repo: RecommendationRepository,
        provider=None,
        store: MappingStore | None = None,
    ):
        self.cfg = cfg
        self.repo = repo
        self.provider = provider  # optional; needed for system levels
        flags = cfg.reco_analyzer.flags
        self.flags = flags
        self.store = (
            store
            if store is not None
            else MappingStore(enabled=bool(flags.get("learning", True)))
        )
        self.universe = load_constituents(bool(cfg.universe.refresh_constituents))
        self.resolver = TickerResolver(
            self.universe,
            store=self.store,
            fuzzy_enabled=bool(flags.get("fuzzy_matching", True)),
            alias_enabled=bool(flags.get("alias_database", True)),
        )
        self._benchmark = None

    # ---------------------------------------------------------------- sources

    def source_for(
        self, target: str, fmt: str | None = None, fetcher=None
    ) -> ImportSource:
        f = self.flags
        if re.match(r"https?://", str(target)):
            if "docs.google.com/spreadsheets" not in target:
                raise ValueError(
                    "Only Google Sheets links are supported for " "URL import right now"
                )
            if not bool(f.get("import_google_sheets", False)):
                raise ImportDisabled("Google Sheets import disabled by flag")
            return GoogleSheetsSource(target, fetcher=fetcher)
        if fmt in ("csv", "json") and not str(target).endswith(
            (".csv", ".json", ".xlsx")
        ):
            if not bool(f.get("import_clipboard", False)):
                raise ImportDisabled("Clipboard import disabled by flag")
            return TextSource(target, fmt)
        suffix = str(target).rsplit(".", 1)[-1].lower()
        flag = {
            "csv": "import_csv",
            "xlsx": "import_excel",
            "xls": "import_excel",
            "json": "import_json",
        }.get(suffix)
        if flag and not bool(f.get(flag, False)):
            raise ImportDisabled(f"{suffix} import disabled by flag")
        return FileSource(target)

    # ---------------------------------------------------------------- preview

    def _infer_from_data(self, rows: list[list[str]]) -> dict[str, int]:
        field_map = {}
        if not rows:
            return field_map
        col_count = max(len(r) for r in rows[:10])
        for col_idx in range(col_count):
            vals = [
                r[col_idx].strip()
                for r in rows[:10]
                if col_idx < len(r) and r[col_idx].strip()
            ]
            if not vals:
                continue

            if "stock" not in field_map:
                stocks = 0
                for v in vals:
                    if len(v) < 3 or re.match(r"^[\d\W]+$", v):
                        continue
                    if self.resolver.resolve(v)["status"] in ("resolved", "review"):
                        stocks += 1
                if stocks / len(vals) >= 0.3:
                    field_map["stock"] = col_idx
                    continue

            if "date" not in field_map:
                dates = sum(1 for v in vals if _parse_date(v)[1] is None)
                if dates / len(vals) >= 0.5:
                    field_map["date"] = col_idx
                    continue
        return field_map

    def preview(self, source: ImportSource, default_service: str = "") -> dict:
        """Full dry run: analyse every row, commit nothing."""
        sheets = source.fetch()
        rows_out: list[dict] = []
        seen_ids: set[str] = set()
        n_read = 0

        for sheet in sheets:
            rows = sheet["rows"]
            h_idx = detect_header(rows)

            field_map, unknown = {}, []
            data_start = 0

            if h_idx is None:
                # Fallback: check if we can infer columns from data directly
                inferred = self._infer_from_data(rows)
                if "stock" in inferred:
                    field_map = inferred
                    data_start = 0
                else:
                    rows_out.append(
                        self._problem(
                            sheet["name"],
                            0,
                            {},
                            INVALID,
                            "no header row detected and could not infer from data",
                            "add a header row with at least company/ticker columns",
                        )
                    )
                    continue
            else:
                learned = (
                    self.store.column_map(default_service) if default_service else {}
                )
                field_map, unknown = infer_columns(rows[h_idx], learned)
                data_start = h_idx + 1
                if default_service and field_map:
                    # remember this service's header vocabulary for next time
                    self.store.save_column_map(
                        default_service,
                        {
                            str(rows[h_idx][idx]).strip(): feld
                            for feld, idx in field_map.items()
                        },
                    )

            if not ({"stock", "symbol"} & set(field_map)):
                rows_out.append(
                    self._problem(
                        sheet["name"],
                        data_start,
                        {},
                        INVALID,
                        "no company/ticker column found",
                        "rename a column to Company / Stock / Symbol / Ticker",
                    )
                )
                continue

            for i, row in enumerate(rows[data_start:], start=data_start + 1):
                if is_header_like(row):
                    continue  # header repeated mid-sheet/footer (stacked tables) — not data
                n_read += 1
                rec, meta = row_to_record(row, field_map, unknown)
                rows_out.append(
                    self._analyse_row(
                        sheet["name"], i, rec, meta, default_service, seen_ids
                    )
                )

        report = self._report(n_read, rows_out)
        return {
            "generated": datetime.now().isoformat(timespec="seconds"),
            "worksheets": [s["name"] for s in sheets],
            "rows": rows_out,
            "report": report,
            "problems": [r for r in rows_out if r["status"] not in (VALID,)],
        }

    # ------------------------------------------------------------------ commit

    def commit(self, rows: list[dict]) -> dict:
        """Import previously previewed (possibly user-edited) rows.

        Rows with user_action == "skip" are skipped; a user-supplied
        `symbol_override` upgrades REQUIRES_REVIEW rows and is remembered
        as a confirmed mapping.
        """
        imported, skipped = [], []
        for r in rows:
            action = r.get("user_action", "import")
            if action == "skip":
                skipped.append({"row": r.get("row"), "reason": "user skipped"})
                continue
            override = str(r.get("symbol_override") or "").strip().upper()
            if override:
                if override not in self.resolver.symbols:
                    skipped.append(
                        {
                            "row": r.get("row"),
                            "reason": f"override '{override}' is not "
                            "a listed NSE symbol",
                        }
                    )
                    continue
                r["resolved_symbol"] = override
                r["status"] = VALID_WITH_WARNINGS if r.get("warnings") else VALID
                if r.get("company"):
                    self.store.save_alias(r["company"], override, confirmed=True)
            if r["status"] not in _IMPORTABLE:
                skipped.append(
                    {
                        "row": r.get("row"),
                        "reason": f"status {r['status']} not importable "
                        "without a ticker override",
                    }
                )
                continue
            rec = self._to_recommendation(r)
            self.repo.add(rec)
            imported.append(rec.id)
        return {"imported": len(imported), "ids": imported, "skipped": skipped}

    def import_all(self, source: ImportSource, default_service: str = "") -> dict:
        """Preview + auto-commit every importable row (CLI path)."""
        prev = self.preview(source, default_service)
        result = self.commit(prev["rows"])
        prev["commit"] = result
        return prev

    # ------------------------------------------------------------ row analysis

    def _analyse_row(
        self,
        sheet: str,
        row_no: int,
        rec: dict,
        meta: dict,
        default_service: str,
        seen_ids: set,
    ) -> dict:
        warnings: list[str] = []
        out = {
            "worksheet": sheet,
            "row": row_no,
            "original": dict(rec),
            "metadata": meta,
            "warnings": warnings,
        }

        if not rec:
            return {
                **out,
                **self._problem_fields(
                    INVALID, "blank/unreadable row", "remove or fill the row"
                ),
            }

        company = rec.get("stock") or rec.get("symbol") or ""
        out["company"] = company
        if not company:
            return {
                **out,
                **self._problem_fields(
                    INVALID,
                    "no company name or ticker",
                    "add a Company or Symbol value",
                ),
            }

        # --- ticker resolution -------------------------------------------
        res = self.resolver.resolve(rec.get("symbol") or rec.get("stock"))
        if res["status"] != "resolved" and rec.get("symbol") and rec.get("stock"):
            res = self.resolver.resolve(rec["stock"])  # try the name too
        out["resolution"] = res
        out["confidence"] = res["confidence"]
        if res["status"] == "review":
            return {
                **out,
                **self._problem_fields(
                    REQUIRES_REVIEW,
                    f"{res['method']}: {len(res['candidates'])} candidate(s)",
                    "pick the correct symbol from the candidates",
                ),
            }
        if res["status"] == "unknown":
            return {
                **out,
                **self._problem_fields(
                    REQUIRES_REVIEW,
                    f"unknown company ({res['method']})",
                    "provide the NSE symbol manually",
                ),
            }
        symbol = res["symbol"]
        out["resolved_symbol"] = symbol

        # --- normalization -------------------------------------------------
        service = rec.get("service") or default_service or "Imported"
        try:
            rec_type = normalize_type(rec.get("rec_type") or "buy")
        except ValueError:
            rec_type = "buy"
            warnings.append(
                f"unrecognized type '{rec.get('rec_type')}' — " "defaulted to buy"
            )
        date, date_warn = _parse_date(rec.get("date"))
        if date_warn:
            warnings.append(date_warn)
        advisory = {
            f: _parse_price(rec.get(k))
            for f, k in (
                ("entry", "entry"),
                ("target", "target"),
                ("stop_loss", "stop_loss"),
            )
        }
        for f in ("entry", "target", "stop_loss"):
            if rec.get(f if f != "stop_loss" else "stop_loss") and advisory[f] is None:
                warnings.append(
                    f"could not parse {f} "
                    f"'{rec.get(f if f != 'stop_loss' else 'stop_loss')}'"
                )

        # --- enrichment (sector from NSE master data; free) -----------------
        if bool(self.flags.get("auto_enrichment", True)):
            sector = self.resolver.industry.get(symbol)
            if sector and not rec.get("sector"):
                meta["sector (enriched)"] = sector
        for extra in ("horizon", "weight", "quantity", "sector"):
            if rec.get(extra):
                meta[extra] = rec[extra]

        # --- system-generated levels ----------------------------------------
        suggestions = None
        missing = [f for f in ("entry", "target", "stop_loss") if advisory[f] is None]

        is_recent = True
        if date != "unknown":
            from datetime import datetime as dt

            try:
                rec_dt = dt.strptime(date, "%Y-%m-%d")
                if (dt.now() - rec_dt).days > 7:
                    is_recent = False
            except ValueError:
                pass

        if (
            missing
            and bool(self.flags.get("system_generated_levels", True))
            and self.provider is not None
            and is_recent
        ):
            try:
                df = self.provider.get_ohlcv(symbol, int(self.cfg.data.lookback_days))
                if self._benchmark is None:
                    self._benchmark = self.provider.get_benchmark_ohlcv(
                        int(self.cfg.data.lookback_days)
                    )
                suggestions = suggest_levels(df, self._benchmark, self.cfg)
                for f in missing:
                    warnings.append(
                        f"{f} missing — system suggested "
                        f"{suggestions[f]['value']} "
                        f"({suggestions[f]['method']}, "
                        f"confidence {suggestions[f]['confidence']:.0f})"
                    )
            except Exception as exc:
                warnings.append(
                    f"{'/'.join(missing)} missing and level "
                    f"generation failed: {exc}"
                )
        elif missing and not is_recent:
            warnings.append(
                f"missing: {', '.join(missing)} (historical recommendation "
                "— system levels are only generated for recent calls)"
            )
        elif missing:
            warnings.append(
                f"missing: {', '.join(missing)} (no market data "
                "provider attached — imported without levels)"
            )

        levels = build_level_provenance(advisory, suggestions)
        out["levels"] = levels
        out["service"] = service
        out["rec_type"] = rec_type
        out["date"] = date

        # --- duplicates -----------------------------------------------------
        rid = make_id(service, symbol, date)
        out["id"] = rid
        if rid in seen_ids:
            return {
                **out,
                **self._problem_fields(
                    DUPLICATE,
                    "duplicate row within this import",
                    "remove the duplicate row",
                ),
            }
        seen_ids.add(rid)
        existing = self.repo.get(rid)
        if existing is not None and (
            existing.entry,
            existing.target,
            existing.stop_loss,
        ) == (_used(levels, "entry"), advisory["target"], advisory["stop_loss"]):
            return {
                **out,
                **self._problem_fields(
                    DUPLICATE,
                    "already imported (identical values)",
                    "no action needed — history preserved",
                ),
            }

        # --- status ---------------------------------------------------------
        if advisory["entry"] is None and levels["entry"]["used"] is None:
            status = PARTIAL
            warnings.append(
                "no entry available — analyzer will use the "
                "price on the recommendation date"
            )
        elif warnings:
            status = VALID_WITH_WARNINGS
        else:
            status = VALID
        out["status"] = status
        out["problem"] = "; ".join(warnings) if warnings else ""
        out["severity"] = "info" if status != PARTIAL else "warning"
        out["suggested_fix"] = ""
        return out

    # ------------------------------------------------------------- conversion

    def _to_recommendation(self, r: dict) -> Recommendation:
        levels = r.get("levels") or build_level_provenance({}, None)
        entry = _used(levels, "entry")
        rec = Recommendation(
            service=r.get("service") or "Imported",
            stock=r.get("company") or r["resolved_symbol"],
            symbol=r["resolved_symbol"],
            date=r.get("date") or "unknown",
            rec_type=r.get("rec_type") or "buy",
            entry=entry if entry is not None else 0.0,  # 0 => resolve at analyze
            target=_used(levels, "target"),
            stop_loss=_used(levels, "stop_loss"),
            notes=str(r.get("original", {}).get("notes", "")),
        )
        rec.levels = levels
        rec.metadata = r.get("metadata", {})
        rec.import_status = r["status"]
        rec.import_warnings = list(r.get("warnings", []))
        return rec

    # ---------------------------------------------------------------- helpers

    @staticmethod
    def _problem_fields(status: str, problem: str, fix: str) -> dict:
        return {
            "status": status,
            "problem": problem,
            "severity": (
                "error"
                if status == INVALID
                else "warning" if status in (REQUIRES_REVIEW, DUPLICATE) else "info"
            ),
            "suggested_fix": fix,
            "confidence": 0,
        }

    def _problem(
        self, sheet: str, row: int, rec: dict, status: str, problem: str, fix: str
    ) -> dict:
        return {
            "worksheet": sheet,
            "row": row,
            "original": rec,
            "company": "",
            "warnings": [],
            "metadata": {},
            **self._problem_fields(status, problem, fix),
        }

    @staticmethod
    def _report(n_read: int, rows: list[dict]) -> dict:
        count = lambda s: sum(1 for r in rows if r["status"] == s)
        resolved = [r for r in rows if r.get("resolved_symbol")]
        confs = [r["confidence"] for r in resolved]
        gen = lambda f: sum(
            1
            for r in rows
            if (r.get("levels") or {}).get(f, {}).get("used") == "system"
        )
        return {
            "rows_read": n_read,
            "rows_valid": count(VALID),
            "rows_with_warnings": count(VALID_WITH_WARNINGS),
            "rows_partial": count(PARTIAL),
            "rows_requiring_review": count(REQUIRES_REVIEW),
            "rows_duplicate": count(DUPLICATE),
            "rows_invalid": count(INVALID),
            "ticker_resolution_success_pct": (
                round(len(resolved) / n_read * 100, 1) if n_read else 0.0
            ),
            "avg_match_confidence": round(sum(confs) / len(confs), 1) if confs else 0.0,
            "generated_entry_count": gen("entry"),
            "generated_target_count": gen("target"),
            "generated_stop_count": gen("stop_loss"),
        }


def _used(levels: dict, field: str):
    lv = levels.get(field, {})
    if lv.get("used") == "advisory":
        return lv["advisory"]
    if lv.get("used") == "system":
        return lv["system"]["value"]
    return None


def _parse_price(raw) -> float | None:
    if raw in (None, ""):
        return None
    s = str(raw).strip().lower()
    s = s.replace("₹", "").replace(",", "").replace(" ", "")
    s = re.sub(r"^(rs\.?|inr)", "", s)
    s = s.split("-")[0].split("/")[0]  # "1450-1470" -> zone low
    try:
        v = float(s)
        return v if v > 0 else None
    except ValueError:
        return None


def _parse_date(raw) -> tuple[str, str | None]:
    if raw in (None, ""):
        return "unknown", "no recommendation date — marked Unknown Date"
    s = str(raw).strip()[:19]
    from datetime import datetime as dt

    for fmt in (
        "%Y-%m-%d",
        "%d-%m-%Y",
        "%d/%m/%Y",
        "%d %b %Y",
        "%d-%b-%Y",
        "%b %d, %Y",
        "%Y-%m-%d %H:%M:%S",
        "%d/%m/%y",
    ):
        try:
            return dt.strptime(s, fmt).strftime("%Y-%m-%d"), None
        except ValueError:
            continue
    return "unknown", f"unparseable date '{raw}' — marked Unknown Date"
