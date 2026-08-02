"""Header-row detection and semantic column inference.

Extends the alias vocabulary in `models._COLUMN_ALIASES` — nothing here
requires fixed column names, and unknown columns are preserved as
metadata rather than discarded. Learned per-service mappings (see
learning.py) take precedence over the built-in vocabulary.
"""

from __future__ import annotations

import re

# field -> aliases (lowercase). Superset of models._COLUMN_ALIASES.
FIELD_ALIASES: dict[str, set[str]] = {
    "service": {
        "service",
        "service name",
        "source",
        "advisor",
        "provider",
        "research house",
        "broker",
        "brokerage",
        "analyst",
    },
    "stock": {
        "stock",
        "stock name",
        "company",
        "company name",
        "name",
        "security",
        "script",
        "scrip name",
        "scrip",
        "instrument",
        "asset",
        "equity",
        "share",
        "stock/company",
    },
    "symbol": {
        "symbol",
        "nse symbol",
        "ticker",
        "nse",
        "bse symbol",
        "nse code",
        "bse code",
        "trading symbol",
        "code",
    },
    "date": {
        "date",
        "recommendation date",
        "reco date",
        "issued",
        "call date",
        "issued date",
        "published",
        "reco. date",
        "date of reco",
        "initiation date",
    },
    "rec_type": {
        "type",
        "recommendation type",
        "reco type",
        "call",
        "action",
        "recommendation",
        "rating",
        "view",
        "stance",
        "buy/sell",
        "direction",
    },
    "entry": {
        "entry",
        "suggested entry",
        "buy price",
        "entry price",
        "cmp",
        "current price",
        "recommended entry",
        "buy zone",
        "call price",
        "reco price",
        "buy at",
        "price",
        "ltp",
        "buy level",
        "initiate at",
        "current market price",
    },
    "target": {
        "target",
        "suggested target",
        "target price",
        "t1",
        "target 1",
        "objective",
        "tgt",
        "price target",
        "target1",
        "exit price",
        "sell",
    },
    "stop_loss": {
        "stop",
        "stop loss",
        "stoploss",
        "sl",
        "suggested stop loss",
        "cut loss",
        "stop-loss",
        "exit below",
        "risk",
        "sl price",
    },
    "horizon": {
        "time horizon",
        "horizon",
        "duration",
        "holding period",
        "time frame",
        "timeframe",
        "term",
        "period",
        "expected time",
    },
    "weight": {"weight", "weightage", "allocation", "position size", "exposure"},
    "quantity": {"quantity", "qty", "shares", "volume"},
    "sector": {"sector", "industry"},
    "notes": {
        "notes",
        "note",
        "comment",
        "comments",
        "remarks",
        "rationale",
        "reason",
        "view details",
        "status",
        "update",
    },
}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[._\-/]+", " ", str(s).strip().lower()))


def _is_numeric(s: str) -> bool:
    if not str(s).strip():
        return False
    try:
        float(re.sub(r"[,\%$₹a-zA-Z\s]", "", str(s)))
        return True
    except ValueError:
        return False


_HEADER_WORDS = [
    "stock",
    "company",
    "price",
    "target",
    "stop",
    "sl",
    "date",
    "horizon",
    "type",
    "symbol",
    "ticker",
    "cmp",
]


def _header_hits(row: list[str], all_aliases: set[str]) -> int:
    hits = 0
    for cell in row:
        n = _norm(cell)
        if not n:
            continue
        if n in all_aliases:
            hits += 1
        elif any(w in n.split() for w in _HEADER_WORDS):
            hits += 1
    return hits


def is_header_like(row: list[str]) -> bool:
    """True if a row itself would score as a header (>=2 field-alias hits).

    Used to skip a header row repeated mid-sheet or at the end (stacked
    tables, restated footers) so it isn't parsed as a data row."""
    all_aliases = {a for aliases in FIELD_ALIASES.values() for a in aliases}
    return _header_hits(row, all_aliases) >= 2


def detect_header(rows: list[list[str]], max_scan: int = 50) -> int | None:
    """Index of the header row: first row with >=2 semantic field matches.
    Title rows / blank padding above real headers are skipped."""
    all_aliases = {a for aliases in FIELD_ALIASES.values() for a in aliases}

    # 1. Semantic matching
    best_idx, best_hits = None, -1
    for i, row in enumerate(rows[:max_scan]):
        hits = _header_hits(row, all_aliases)
        if hits >= 2:
            return i
        if hits == 1 and best_hits < 1:
            best_idx, best_hits = i, 1

    # 2. Structural fallback: row mostly text, followed by row with numbers
    for i, row in enumerate(rows[: max_scan - 1]):
        cells = [c for c in row if str(c).strip()]
        if len(cells) < 3:
            continue
        mostly_text = sum(1 for c in cells if not _is_numeric(c)) / len(cells) > 0.8
        next_row = rows[i + 1]
        next_numeric = sum(1 for c in next_row if _is_numeric(c))
        if mostly_text and next_numeric >= 2:
            return i

    # 3. Last resort if we found a partial hit
    if best_idx is not None:
        return best_idx

    return None


def infer_columns(
    header: list[str], learned: dict[str, str] | None = None
) -> tuple[dict[str, int], list[tuple[int, str]]]:
    """Map schema fields -> column index; return unknown columns too.

    `learned` maps raw header text -> field name (per-service memory) and
    wins over the built-in vocabulary. Returns (field_map, unknown) where
    unknown = [(index, header_text), ...] — preserved as metadata.
    """
    learned = {_norm(k): v for k, v in (learned or {}).items()}
    field_map: dict[str, int] = {}
    unknown: list[tuple[int, str]] = []

    def _find_target(key: str) -> str | None:
        if key in learned:
            return learned[key]
        for feld, aliases in FIELD_ALIASES.items():
            if key in aliases:
                return feld
        words = key.split()
        if any(w in words for w in ["stock", "company", "symbol", "ticker", "scrip"]):
            return "stock"
        if "target" in words or "tgt" in words or "sell" in words:
            return "target"
        if "stop" in words or "sl" in words or "stoploss" in words:
            return "stop_loss"
        if any(w in words for w in ["entry", "buy", "cmp", "price"]):
            return "entry"
        if "date" in words:
            return "date"
        if any(w in words for w in ["horizon", "duration", "time", "term"]):
            return "horizon"
        if any(w in words for w in ["type", "action", "rating"]):
            return "rec_type"
        return None

    for idx, raw in enumerate(header):
        if not str(raw).strip():
            continue
        key = _norm(raw)
        target = _find_target(key)

        if target and target not in field_map:
            field_map[target] = idx
        elif target is None or target in field_map:
            unknown.append((idx, str(raw).strip()))
    return field_map, unknown


def row_to_record(
    row: list[str], field_map: dict[str, int], unknown: list[tuple[int, str]]
) -> tuple[dict, dict]:
    """Extract (known_fields, metadata_from_unknown_columns) from one row."""
    rec = {}
    for feld, idx in field_map.items():
        if idx < len(row) and str(row[idx]).strip():
            rec[feld] = str(row[idx]).strip()
    meta = {
        header: str(row[idx]).strip()
        for idx, header in unknown
        if idx < len(row) and str(row[idx]).strip()
    }
    return rec, meta
