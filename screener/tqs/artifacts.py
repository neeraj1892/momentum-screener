"""Immutable artifact store + evidence log — Epic A persistence.

Rules: artifacts are write-once and hash-addressed (never mutated, never
deleted by code); only primary facts are stored — anything recomputable
is not persisted. Persistence knows nothing about scoring algorithms:
it stores opaque dict payloads under content hashes.

- artifacts/  : weight sets, calibration tables, validation reports
                (written by Epic B, read by engines; versioned forever)
- evidence log: the oriented feature values of every scored pick at scan
                time — the primary fact that makes future calibration
                possible (outcomes join against pick history by pick_id).
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

from ..paths import STATE_DIR, atomic_write_json, resolve


class ArtifactStore:
    def __init__(self, root: str | Path | None = None):
        self.root = resolve(root) if root else STATE_DIR / "tqs" / "artifacts"
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, kind: str, payload: dict) -> str:
        """Store immutably; returns the content hash (idempotent)."""
        blob = json.dumps(payload, sort_keys=True, default=str)
        digest = hashlib.sha256(blob.encode()).hexdigest()[:16]
        path = self.root / f"{kind}_{digest}.json"
        if not path.exists():                       # write-once
            atomic_write_json(path, {"kind": kind, "hash": digest,
                                     "payload": payload})
        return digest

    def get(self, kind: str, digest: str) -> dict | None:
        path = self.root / f"{kind}_{digest}.json"
        if not path.exists():
            return None
        return json.loads(path.read_text())["payload"]

    def latest_pointer(self, kind: str) -> str | None:
        """Active-version pointer (the one mutable thing, by design)."""
        ptr = self.root / f"{kind}_ACTIVE"
        return ptr.read_text().strip() if ptr.exists() else None

    def set_pointer(self, kind: str, digest: str) -> None:
        (self.root / f"{kind}_ACTIVE").write_text(digest)

    def pointer_history(self, kind: str) -> list[str]:
        log = self.root / f"{kind}_HISTORY"
        return log.read_text().splitlines() if log.exists() else []

    def activate(self, kind: str, digest: str) -> None:
        """Set the active version, appending to history (rollback = re-activate
        an earlier digest; nothing is ever lost)."""
        history = self.pointer_history(kind)
        history.append(digest)
        (self.root / f"{kind}_HISTORY").write_text("\n".join(history))
        self.set_pointer(kind, digest)


class EvidenceLog:
    """Append-only log of scored-pick evidence, keyed by pick id."""

    def __init__(self, path: str | Path | None = None):
        self.path = resolve(path) if path else STATE_DIR / "tqs" / "evidence.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text())
            except Exception:
                pass
        return {"rows": {}}

    def record(self, pick_id: str, strategy: str, evidence: dict,
               outcome_spec: dict, feature_schema: str) -> bool:
        """Write-once per pick id; returns False if already present."""
        with self._lock:
            if pick_id in self._data["rows"]:
                return False
            self._data["rows"][pick_id] = {
                "strategy": strategy, "evidence": evidence,
                "outcome_spec": outcome_spec,
                "feature_schema": feature_schema,
            }
            atomic_write_json(self.path, self._data)
            return True

    def rows(self) -> dict:
        return dict(self._data["rows"])

    def count_for(self, strategy: str | None = None) -> int:
        rows = self._data["rows"].values()
        return sum(1 for r in rows
                   if strategy is None or r["strategy"] == strategy)
