"""Registry for saving completed scans.

Phase 3 of the safe migration roadmap.
"""

from __future__ import annotations

import json
import threading
import uuid
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path

from .pipeline import ScanResult
from .config import Config


class ScanRepository(ABC):
    @abstractmethod
    def save_scan(self, scan_result: ScanResult, cfg: Config) -> str:
        """Save a scan and return its ID."""


_TREND_COARSE = {
    "strong bull": "bull",
    "bull": "bull",
    "sideways": "caution",
    "correction": "caution",
    "bear": "bear",
    "caution": "caution",
}


def _regime_key(regime: dict) -> str:
    """Normalize a regime dict to one token, regardless of which label
    namespace produced it: the 7-class engine's "Bull / Low Volatility"
    combined label, or the override path's plain "bull"/"caution"/"bear".
    """
    # ponytail: keys on (mode, coarse-trend); upgrade to finer buckets only if users need per-sub-regime history
    mode = str(regime.get("mode", "momentum")).strip().lower()
    trend = str(regime.get("label", "")).split("/")[0].strip().lower()
    return f"{mode}:{_TREND_COARSE.get(trend, trend)}"


class JsonScanRegistry(ScanRepository):
    """Temporary JSON backed registry to end scan ephemerality."""

    def __init__(self, path: str | Path | None = None):
        from .paths import STATE_DIR, resolve

        self.path = (
            resolve(path) if path is not None else STATE_DIR / "scan_registry.json"
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text())
            except Exception:
                pass
        return {"scans": {}}

    def _save(self) -> None:
        from .paths import atomic_write_json

        atomic_write_json(self.path, self._data)

    def save_scan(self, scan_result: ScanResult, cfg: Config) -> str:
        scan_id = str(uuid.uuid4())

        # Serialize the scan payload
        from .core.utils import config_fingerprint

        payload = {
            "id": scan_id,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "config_hash": config_fingerprint(cfg),
            "regime": scan_result.regime,
            "detected_regime": scan_result.detected_regime,
            "regime_overridden": scan_result.regime_overridden,
            # the trading date this scan is pinned to, and the RS reference
            # cohort it scored against -- both needed to tell a legitimate
            # day-over-day change from a same-day re-scoring (churn diff)
            "as_of": scan_result.as_of,
            "rs_cohort_size": scan_result.rs_cohort_size,
            "trade_today": scan_result.trade_today,
            "sector_table": scan_result.sector_table,
            "candidates": scan_result.candidates,
            "errors": scan_result.errors,
            # we omit rejected to save space for now, or include them:
            "rejected_count": len(scan_result.rejected),
        }

        with self._lock:
            self._data["scans"][scan_id] = payload
            self._save()

        return scan_id

    def all_scans(self) -> list[dict]:
        # Re-read from disk: `run_scan` saves through its own short-lived
        # registry instance (a fresh JsonScanRegistry() per scan), so a
        # long-lived reader (the dashboard) must not rely on the _data it
        # cached at construction time.
        data = self._load()
        return sorted(
            data["scans"].values(), key=lambda s: s["timestamp"], reverse=True
        )

    def latest_for_regime(self, regime_key: str) -> dict | None:
        for s in self.all_scans():
            if _regime_key(s.get("regime") or {}) == regime_key:
                return s
        return None
