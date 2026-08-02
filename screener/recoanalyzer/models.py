"""Recommendation data model.

The service name is metadata only — it is stored, displayed, and used for
after-the-fact analytics, but the analysis engine never reads it when
scoring. Every recommendation is normalized to this schema regardless of
import format.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

REC_TYPES = ("buy", "accumulate", "hold", "swing", "long term")

# Which strategy style each recommendation type implies (for regime fit).
TYPE_STYLE = {
    "buy": "momentum",
    "swing": "momentum",
    "accumulate": "value",
    "long term": "value",
    "hold": "neutral",
}


def normalize_type(raw: str) -> str:
    t = re.sub(r"[_\-]+", " ", str(raw or "").strip().lower())
    t = re.sub(r"\s+", " ", t)
    aliases = {
        "longterm": "long term",
        "lt": "long term",
        "positional": "swing",
        "strong buy": "buy",
        "add": "accumulate",
    }
    t = aliases.get(t, t)
    if t not in REC_TYPES:
        raise ValueError(
            f"Unknown recommendation type '{raw}' " f"(expected one of {REC_TYPES})"
        )
    return t


def make_id(service: str, symbol: str, date: str) -> str:
    slug = lambda s: re.sub(r"[^a-z0-9]+", "-", str(s).strip().lower()).strip("-")
    return f"{slug(service)}:{slug(symbol)}:{slug(date)}"


@dataclass
class Recommendation:
    service: str
    stock: str
    symbol: str  # NSE symbol, e.g. RELIANCE
    date: str  # YYYY-MM-DD
    rec_type: str  # normalized member of REC_TYPES
    entry: float
    target: float | None = None
    stop_loss: float | None = None
    notes: str = ""
    id: str = ""
    price_at_reco: float | None = None  # filled from market data
    history: list = field(default_factory=list)  # analysis snapshots
    # Trading-level provenance: {"entry": {"advisory": 1450.0,
    #   "system": {"value": 1435.0, "confidence": 91, "reason": ..,
    #              "method": ..}, "used": "advisory"}, "target": {...}, ...}
    # Advisory values are never overwritten; `used` selects tracking values.
    levels: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)  # unknown import columns
    # User-corrected quarterly figures, overriding the auto-fetched provider
    # data when set: {"summary", "revenue_yoy_pct", "profit_yoy_pct",
    # "eps_yoy_pct", "note", "user_provided": True}. Source data (yfinance)
    # can diverge from official filings, especially for banks/NBFCs.
    manual_quarterly: dict | None = None
    import_status: str = ""  # VALID / PARTIAL / ...
    import_warnings: list = field(default_factory=list)

    def __post_init__(self):
        self.symbol = self.symbol.strip().upper()
        self.rec_type = normalize_type(self.rec_type)
        self.entry = float(self.entry)
        self.target = float(self.target) if self.target not in (None, "") else None
        self.stop_loss = (
            float(self.stop_loss) if self.stop_loss not in (None, "") else None
        )
        if not self.id:
            self.id = make_id(self.service, self.symbol, self.date)

    def to_dict(self) -> dict:
        return asdict(self)


# Flexible column aliases for CSV/Excel/JSON import.
_COLUMN_ALIASES = {
    "service": {"service", "service name", "source", "advisor", "provider"},
    "stock": {"stock", "stock name", "company", "name"},
    "symbol": {"symbol", "nse symbol", "ticker", "nse", "scrip"},
    "date": {"date", "recommendation date", "reco date", "issued"},
    "rec_type": {"type", "recommendation type", "reco type", "call", "action"},
    "entry": {
        "entry",
        "suggested entry",
        "buy price",
        "entry price",
        "cmp",
        "recommended entry",
    },
    "target": {"target", "suggested target", "target price", "t1", "target 1", "sell"},
    "stop_loss": {"stop", "stop loss", "stoploss", "sl", "suggested stop loss"},
    "notes": {"notes", "note", "comment", "remarks", "rationale"},
}


def map_columns(columns: list[str]) -> dict[str, str]:
    """Map arbitrary import headers onto schema fields (case-insensitive)."""
    out = {}
    for col in columns:
        key = str(col).strip().lower()
        for feld, aliases in _COLUMN_ALIASES.items():
            if key in aliases and feld not in out:
                out[feld] = col
    return out


def from_record(rec: dict, default_service: str = "") -> Recommendation:
    """Build a Recommendation from a raw imported row/dict."""
    cols = map_columns(list(rec.keys()))
    get = lambda f, d=None: rec.get(cols[f]) if f in cols else d
    service = get("service") or default_service
    if not service:
        raise ValueError("Recommendation missing service name")
    symbol = get("symbol") or get("stock")
    if not symbol:
        raise ValueError("Recommendation missing NSE symbol")
    date = str(get("date") or "").strip()[:10]
    if not date:
        raise ValueError("Recommendation missing date")
    entry = get("entry")
    if entry in (None, ""):
        raise ValueError(f"Recommendation for {symbol} missing suggested entry")
    return Recommendation(
        service=str(service).strip(),
        stock=str(get("stock") or symbol).strip(),
        symbol=str(symbol),
        date=date,
        rec_type=str(get("rec_type") or "buy"),
        entry=float(entry),
        target=get("target"),
        stop_loss=get("stop_loss"),
        notes=str(get("notes") or "").strip(),
    )
