"""Recommendation repository: persistence, import layer, timeline history.

JSON-file backed (path from config). Import formats gate on feature flags;
each import path funnels through the same normalization so the analysis
engine sees one schema. Duplicate (service, symbol, date) entries replace
the previous version, keeping its history.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

from ..config import Config
from .models import Recommendation

MAX_HISTORY = 100


class ImportDisabled(RuntimeError):
    pass


class RecommendationRepository:
    def __init__(self, cfg: Config):
        from ..paths import resolve

        self.cfg = cfg
        self.path = resolve(str(cfg.reco_analyzer.store_file))
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text())
            except Exception:
                pass
        return {"recommendations": {}, "last_analysis": None, "last_analyzed_at": None}

    def _save(self) -> None:
        from ..paths import atomic_write_json

        atomic_write_json(self.path, self._data)

    def _flag(self, name: str) -> bool:
        return bool(self.cfg.reco_analyzer.flags.get(name, False))

    # -- CRUD ---------------------------------------------------------------

    def add(self, rec: Recommendation) -> Recommendation:
        with self._lock:
            existing = self._data["recommendations"].get(rec.id)
            if existing:
                rec.history = existing.get("history", [])
                rec.price_at_reco = existing.get("price_at_reco")
            self._data["recommendations"][rec.id] = rec.to_dict()
            self._save()
        return rec

    def remove(self, rec_id: str) -> bool:
        with self._lock:
            if rec_id not in self._data["recommendations"]:
                return False
            del self._data["recommendations"][rec_id]
            self._save()
            return True

    def all(self) -> list[Recommendation]:
        out = []
        for d in self._data["recommendations"].values():
            out.append(Recommendation(**d))
        return sorted(out, key=lambda r: (r.date, r.symbol, r.service))

    def get(self, rec_id: str) -> Recommendation | None:
        d = self._data["recommendations"].get(rec_id)
        return Recommendation(**d) if d else None

    # -- timeline ---------------------------------------------------------------

    def record_snapshot(self, rec_id: str, snapshot: dict) -> None:
        if not self._flag("tracking_history"):
            return
        with self._lock:
            d = self._data["recommendations"].get(rec_id)
            if d is None:
                return
            hist = d.setdefault("history", [])
            # one snapshot per as-of date: replace same-day entries
            hist[:] = [h for h in hist if h.get("as_of") != snapshot.get("as_of")]
            hist.append(snapshot)
            d["history"] = hist[-MAX_HISTORY:]
            self._save()

    def set_price_at_reco(self, rec_id: str, price: float) -> None:
        with self._lock:
            d = self._data["recommendations"].get(rec_id)
            if d is not None and d.get("price_at_reco") is None:
                d["price_at_reco"] = round(price, 2)
                self._save()

    def set_manual_quarterly(self, rec_id: str, data: dict | None) -> bool:
        """User-corrected quarterly figures, overriding the provider's data
        for scoring. `data=None` clears the override."""
        with self._lock:
            d = self._data["recommendations"].get(rec_id)
            if d is None:
                return False
            d["manual_quarterly"] = data
            self._save()
            return True

    def store_analysis(self, report: dict) -> None:
        with self._lock:
            self._data["last_analysis"] = report
            self._data["last_analyzed_at"] = datetime.now().isoformat(
                timespec="seconds"
            )
            self._save()

    def last_analysis(self) -> dict | None:
        return self._data.get("last_analysis")

    # NOTE (institutional review §15): the legacy import_csv/xlsx/json
    # methods were removed. ALL imports flow through the importer pipeline
    # (recoanalyzer/importer/), which handles header inference, ticker
    # resolution, validation, and reporting — one import path, not two.
