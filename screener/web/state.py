"""Persistent UI state: last monitor results, last scan picks, alert history.

Stored as JSON under .state/ so the dashboard survives restarts. Positions
themselves live in positions.yaml (single source of truth, human-editable).
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

import yaml

MAX_ALERTS = 50


class StateStore:
    def __init__(
        self,
        state_dir: str | Path | None = None,
        positions_file: str | Path = "positions.yaml",
    ):
        from ..paths import STATE_DIR, resolve

        self.dir = Path(state_dir) if state_dir is not None else STATE_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self.file = self.dir / "ui_state.json"
        self.positions_file = resolve(positions_file)
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        if self.file.exists():
            try:
                return json.loads(self.file.read_text())
            except Exception:
                pass
        return {
            "monitor": [],
            "picks": [],
            "alerts": [],
            "regime": None,
            "detected_regime": None,
            "regime_overridden": False,
            "daytrades": [],
            "last_daytrade": None,
            "stage_buckets": {},
            "narrative_index": {},
            "last_monitor": None,
            "last_scan": None,
        }

    def _save(self) -> None:
        from ..paths import atomic_write_json

        atomic_write_json(self.file, self._data)

    def _write_positions(self, positions: list[dict]) -> None:
        from ..paths import file_lock
        import tempfile, os

        with file_lock(self.positions_file):
            fd, tmp = tempfile.mkstemp(
                dir=str(self.positions_file.parent),
                prefix=self.positions_file.name,
                suffix=".tmp",
            )
            with os.fdopen(fd, "w") as fh:
                fh.write(yaml.safe_dump({"positions": positions}, sort_keys=False))
            os.replace(tmp, self.positions_file)

    # -- snapshots ----------------------------------------------------------

    def snapshot(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._data, default=str))

    def set_monitor_results(self, results: list[dict]) -> list[dict]:
        """Store results; returns alerts for verdict changes vs previous run."""
        with self._lock:
            prev = {r["symbol"]: r.get("verdict") for r in self._data["monitor"]}
            new_alerts = []
            for r in results:
                old = prev.get(r["symbol"])
                v = r.get("verdict")
                if (
                    old is not None
                    and old != v
                    and v in ("WARN", "EXIT", "BOOK", "REDUCE")
                ):
                    new_alerts.append(
                        {
                            "time": datetime.now().isoformat(timespec="seconds"),
                            "symbol": r["symbol"],
                            "verdict": v,
                            "message": "; ".join(r.get("reasons", []))[:200],
                        }
                    )
            self._data["monitor"] = results
            self._data["last_monitor"] = datetime.now().isoformat(timespec="seconds")
            self._data["alerts"] = (new_alerts + self._data["alerts"])[:MAX_ALERTS]
            self._save()
            return new_alerts

    def set_picks(
        self,
        picks: list[dict],
        regime: dict | None = None,
        detected_regime: dict | None = None,
        overridden: bool = False,
    ) -> None:
        with self._lock:
            self._data["picks"] = picks
            self._data["regime"] = regime
            self._data["detected_regime"] = detected_regime
            self._data["regime_overridden"] = overridden
            self._data["last_scan"] = datetime.now().isoformat(timespec="seconds")
            self._save()

    def set_daytrades(self, setups: list[dict]) -> None:
        with self._lock:
            self._data["daytrades"] = setups
            self._data["last_daytrade"] = datetime.now().isoformat(timespec="seconds")
            self._save()

    def set_stage_buckets(self, buckets: dict) -> None:
        with self._lock:
            self._data["stage_buckets"] = buckets
            self._save()

    def set_narrative(self, narrative_index: dict) -> None:
        with self._lock:
            self._data["narrative_index"] = narrative_index
            self._save()

    # -- positions (positions.yaml is the source of truth) -------------------

    def read_positions_raw(self) -> list[dict]:
        if not self.positions_file.exists():
            return []
        data = yaml.safe_load(self.positions_file.read_text()) or {}
        return data.get("positions", []) or []

    def add_position(self, pos: dict) -> None:
        with self._lock:
            positions = self.read_positions_raw()
            sym = str(pos["symbol"]).upper()
            positions = [p for p in positions if str(p["symbol"]).upper() != sym]
            positions.append(
                {
                    "symbol": sym,
                    "entry_price": float(pos["entry_price"]),
                    "entry_date": str(pos["entry_date"]),
                    **(
                        {"stop_loss": float(pos["stop_loss"])}
                        if pos.get("stop_loss")
                        else {}
                    ),
                    **({"target": float(pos["target"])} if pos.get("target") else {}),
                }
            )
            self._write_positions(positions)

    def remove_position(self, symbol: str) -> bool:
        with self._lock:
            positions = self.read_positions_raw()
            keep = [p for p in positions if str(p["symbol"]).upper() != symbol.upper()]
            if len(keep) == len(positions):
                return False
            self._write_positions(keep)
            # drop stale monitor row so the UI doesn't show a ghost
            self._data["monitor"] = [
                r for r in self._data["monitor"] if r["symbol"] != symbol.upper()
            ]
            self._save()
            return True
