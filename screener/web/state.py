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
        watchlist_file: str | Path = "watchlist.yaml",
    ):
        from ..paths import STATE_DIR, resolve

        self.dir = Path(state_dir) if state_dir is not None else STATE_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self.file = self.dir / "ui_state.json"
        self.positions_file = resolve(positions_file)
        self.watchlist_file = resolve(watchlist_file)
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
            "last_scan_error": None,
            "scan_progress": None,
            "narrative_backtest": None,
            "strategy_backtest": None,
            "compounders": None,
            "closed_positions": [],
            "watchlist_results": [],
            "trade_today": None,
            "sector_table": [],
            "auto_validate_log": [],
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

    def _write_watchlist(self, watches: list[dict]) -> None:
        from ..paths import file_lock
        import tempfile, os

        with file_lock(self.watchlist_file):
            fd, tmp = tempfile.mkstemp(
                dir=str(self.watchlist_file.parent),
                prefix=self.watchlist_file.name,
                suffix=".tmp",
            )
            with os.fdopen(fd, "w") as fh:
                fh.write(yaml.safe_dump({"watchlist": watches}, sort_keys=False))
            os.replace(tmp, self.watchlist_file)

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
                    and v
                    in (
                        "WARN",
                        "EXIT",
                        "BOOK",
                        "BOOK HALF",
                        "MOVE STOP TO ENTRY",
                        "REDUCE",
                    )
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

    def set_watchlist_results(self, results: list[dict]) -> list[dict]:
        """Store watchlist evaluations; returns alerts for status
        transitions into TRIGGERED / INVALIDATED / EXPIRED (plan 11 step
        19) — same diff-and-append-to-`alerts` pattern as
        `set_monitor_results`, so the dashboard alert log is the single
        cross-platform surface for both positions and watches."""
        with self._lock:
            prev = {
                r.get("id") or r.get("symbol"): r.get("status")
                for r in self._data.get("watchlist_results", [])
            }
            new_alerts = []
            for r in results:
                key = r.get("id") or r.get("symbol")
                old = prev.get(key)
                status = r.get("status")
                if (
                    old is not None
                    and old != status
                    and status in ("TRIGGERED", "INVALIDATED", "EXPIRED")
                ):
                    new_alerts.append(
                        {
                            "time": datetime.now().isoformat(timespec="seconds"),
                            "symbol": r["symbol"],
                            "verdict": f"WATCH {status}",
                            "message": "; ".join(r.get("reasons", []))[:200],
                        }
                    )
            self._data["watchlist_results"] = results
            self._data["alerts"] = (new_alerts + self._data["alerts"])[:MAX_ALERTS]
            self._save()
            return new_alerts

    def set_picks(
        self,
        picks: list[dict],
        regime: dict | None = None,
        detected_regime: dict | None = None,
        overridden: bool = False,
        trade_today: dict | None = None,
        sector_table: list | None = None,
    ) -> None:
        with self._lock:
            self._data["picks"] = picks
            self._data["regime"] = regime
            self._data["detected_regime"] = detected_regime
            self._data["regime_overridden"] = overridden
            self._data["trade_today"] = trade_today
            self._data["sector_table"] = sector_table or []
            self._data["last_scan"] = datetime.now().isoformat(timespec="seconds")
            self._data["last_scan_error"] = None
            self._data["scan_progress"] = None
            self._save()

    def set_scan_error(self, error: str | None) -> None:
        """A crashed scan must be visible, not silently render as "no
        picks" — set on background-scan failure, cleared on the next
        successful scan (set_picks) or the next scan's start."""
        with self._lock:
            self._data["last_scan_error"] = error
            self._data["scan_progress"] = None
            self._save()

    def set_scan_progress(self, scanned: int, total: int) -> None:
        with self._lock:
            self._data["scan_progress"] = {"scanned": scanned, "total": total}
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

    def held_pullback_opportunities(self) -> list[dict]:
        """Joins `narrative_index` (already computed per scanned symbol) to
        the monitor's current holdings (plan 11 step 29) — `build_portfolio_
        role()` itself never reads positions.yaml (see its own docstring in
        `narrative/rating.py`: "generic guidance only"), so a held symbol
        currently in a healthy pullback looks identical to a pullback on a
        symbol you don't own. This surfaces the distinct, "you hold this"
        case by cross-referencing what's already sitting in ui_state.json —
        no new computation, no re-running the narrative engine."""
        with self._lock:
            narrative_index = self._data.get("narrative_index") or {}
            held_symbols = {
                r["symbol"]
                for r in self._data.get("monitor", [])
                if r.get("verdict") not in (None, "ERROR")
            }
        out = []
        for sym in sorted(held_symbols):
            n = narrative_index.get(sym)
            if n and n.get("portfolio_role") == "Add on Pullback":
                out.append(
                    {
                        "symbol": sym,
                        "portfolio_role": "Add on Pullback — you hold this",
                        "rating": n.get("rating"),
                        "narrative_text": n.get("narrative_text"),
                    }
                )
        return out

    def set_narrative_backtest(self, **result: object) -> None:
        """Last narrative-backtest run (report or fit+gate) — plan 10,
        surfaced so the dashboard needs no terminal for a research run."""
        with self._lock:
            self._data["narrative_backtest"] = {
                **result,
                "generated_at": datetime.now().isoformat(timespec="seconds"),
            }
            self._save()

    def set_strategy_backtest(self, **result: object) -> None:
        """Last strategy walk-forward backtest (backtest/engine.py::run_backtest),
        surfaced so the dashboard can run it on demand without a terminal."""
        with self._lock:
            self._data["strategy_backtest"] = {
                **result,
                "generated_at": datetime.now().isoformat(timespec="seconds"),
            }
            self._save()

    def set_compounders(
        self, candidates: list[dict] | None = None, error: str | None = None
    ) -> None:
        """Last compounders screen run -- plan 11 review remediation step 6,
        surfaced so the dashboard needs no terminal to see the quality-
        durability screen (previously CLI-only)."""
        with self._lock:
            self._data["compounders"] = {
                "candidates": candidates or [],
                "error": error,
                "generated_at": datetime.now().isoformat(timespec="seconds"),
            }
            self._save()

    def set_microcaps(
        self, report: dict | None = None, error: str | None = None
    ) -> None:
        """Last micro-cap screen run (plan 12 Phase 4) -- copies
        `set_compounders`'s shape. `report` is `screen_microcaps`'s own
        return dict (already carries `results`/`calibrated`/`disclaimer`
        etc.), stored whole rather than picked apart here."""
        with self._lock:
            self._data["microcaps"] = {
                "report": report or {},
                "error": error,
                "generated_at": datetime.now().isoformat(timespec="seconds"),
            }
            self._save()

    def record_auto_validate_action(
        self,
        strategy: str,
        action: str,
        gate: dict,
        conditions: dict,
        holdout: dict,
        reason: str,
    ) -> None:
        """Audit trail for an automatic evidence-enablement decision (plan
        11 review remediation step 34) -- `action` is "enabled" |
        "disabled" | "no_change". Every run is recorded in its own log for
        traceability, but only an actual enable/disable pushes a dashboard
        alert -- reusing `alerts`' existing shape/verdict-badge classes
        (BOOK/EXIT) the same way verdict-change alerts already do, so no
        frontend change is needed to surface it."""
        with self._lock:
            entry = {
                "time": datetime.now().isoformat(timespec="seconds"),
                "strategy": strategy,
                "action": action,
                "gate": gate,
                "conditions": conditions,
                "holdout": holdout,
                "reason": reason,
            }
            self._data.setdefault("auto_validate_log", [])
            self._data["auto_validate_log"] = (
                [entry] + self._data["auto_validate_log"]
            )[:MAX_ALERTS]
            if action in ("enabled", "disabled"):
                self._data["alerts"] = (
                    [
                        {
                            "time": entry["time"],
                            "symbol": strategy.upper(),
                            "verdict": "BOOK" if action == "enabled" else "EXIT",
                            "message": f"strategy auto-{action}: {reason}"[:200],
                        }
                    ]
                    + self._data["alerts"]
                )[:MAX_ALERTS]
            self._save()

    # -- positions (positions.yaml is the source of truth) -------------------

    def read_positions_raw(self) -> list[dict]:
        if not self.positions_file.exists():
            return []
        data = yaml.safe_load(self.positions_file.read_text()) or {}
        return data.get("positions", []) or []

    def add_position(self, pos: dict) -> None:
        """Adds a new symbol, or APPENDS a tranche to one you already hold
        (plan 11 step 27 — supersedes the Phase 0 step 3 stopgap that
        hard-rejected duplicate symbols "until tranche support lands": it
        has now landed). Cost basis becomes the qty-weighted average across
        tranches; `entry_date` stays the FIRST tranche's date so R-multiple/
        holding-period reads anchor to the original entry, not a reset on
        every top-up."""
        with self._lock:
            positions = self.read_positions_raw()
            sym = str(pos["symbol"]).upper()
            new_tranche = {
                "qty": float(pos["qty"]) if pos.get("qty") else None,
                "price": float(pos["entry_price"]),
                "date": str(pos["entry_date"]),
                "note": str(pos.get("note") or ""),
            }
            existing = next(
                (p for p in positions if str(p["symbol"]).upper() == sym), None
            )
            if existing is None:
                positions.append(
                    {
                        "symbol": sym,
                        "entry_price": new_tranche["price"],
                        "entry_date": new_tranche["date"],
                        **({"qty": new_tranche["qty"]} if new_tranche["qty"] else {}),
                        **(
                            {"stop_loss": float(pos["stop_loss"])}
                            if pos.get("stop_loss")
                            else {}
                        ),
                        **(
                            {"target": float(pos["target"])}
                            if pos.get("target")
                            else {}
                        ),
                        **(
                            {"initial_stop": float(pos["initial_stop"])}
                            if pos.get("initial_stop")
                            else {}
                        ),
                        **(
                            {"strategy": str(pos["strategy"])}
                            if pos.get("strategy")
                            else {}
                        ),
                        **({"book": str(pos["book"])} if pos.get("book") else {}),
                        "tranches": [new_tranche],
                    }
                )
            else:
                tranches = list(existing.get("tranches") or [])
                if not tranches:
                    # migrate the pre-tranche single entry into its first tranche
                    tranches = [
                        {
                            "qty": existing.get("qty"),
                            "price": float(existing["entry_price"]),
                            "date": str(existing["entry_date"]),
                            "note": "",
                        }
                    ]
                tranches.append(new_tranche)
                from ..core.portfolio import weighted_avg_cost

                avg_price, total_qty = weighted_avg_cost(tranches)
                existing["tranches"] = tranches
                existing["entry_price"] = avg_price
                existing["entry_date"] = min(t["date"] for t in tranches)
                if total_qty is not None:
                    existing["qty"] = total_qty
                elif "qty" in existing:
                    del existing["qty"]
            self._write_positions(positions)

    def close_position(
        self, symbol: str, exit_price: float, exit_date: str
    ) -> dict | None:
        """Move a position from positions.yaml to the closed_positions
        ledger with realized P&L — "I sold this", distinct from ✕ (remove
        as a mistake, no ledger entry)."""
        with self._lock:
            positions = self.read_positions_raw()
            sym = symbol.upper()
            match = next(
                (p for p in positions if str(p["symbol"]).upper() == sym), None
            )
            if match is None:
                return None
            keep = [p for p in positions if str(p["symbol"]).upper() != sym]
            self._write_positions(keep)

            entry_price = float(match["entry_price"])
            qty = match.get("qty")
            realized_pnl_pct = round((exit_price / entry_price - 1) * 100, 2)
            record = {
                "symbol": sym,
                "entry_price": entry_price,
                "entry_date": match.get("entry_date"),
                "qty": qty,
                "exit_price": round(float(exit_price), 2),
                "exit_date": str(exit_date),
                "realized_pnl_pct": realized_pnl_pct,
                "realized_pnl": (
                    round(qty * (exit_price - entry_price), 2) if qty else None
                ),
            }
            self._data["closed_positions"] = [record] + self._data.get(
                "closed_positions", []
            )
            self._data["monitor"] = [
                r for r in self._data["monitor"] if r["symbol"] != sym
            ]
            self._save()
            return record

    def record_partial(
        self, symbol: str, price: float, date: str, pct: float = 50.0
    ) -> dict | None:
        """Record a partial exit ("BOOK HALF" acted on) -- appends to the
        position's `partials` list in positions.yaml. Previously nothing
        wrote this field at all (only a test set it directly), so
        monitor.py's post-T1 "trail the remainder" branch was unreachable
        in production and the monitor repeated "BOOK HALF" every cycle
        forever, even once the user had actually booked half (plan 11
        review remediation step 16)."""
        with self._lock:
            positions = self.read_positions_raw()
            sym = symbol.upper()
            match = next(
                (p for p in positions if str(p["symbol"]).upper() == sym), None
            )
            if match is None:
                return None
            partial = {
                "price": round(float(price), 2),
                "date": str(date),
                "pct": float(pct),
            }
            match.setdefault("partials", []).append(partial)
            self._write_positions(positions)
            return match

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

    # -- watchlist (watchlist.yaml is the source of truth) --------------------

    def read_watchlist_raw(self) -> list[dict]:
        if not self.watchlist_file.exists():
            return []
        data = yaml.safe_load(self.watchlist_file.read_text()) or {}
        return data.get("watchlist", []) or []

    def add_watch(self, entry: dict) -> dict:
        """ "Watch this" — a symbol you're waiting on, not yet a position.
        Unlike positions, multiple watches on the same symbol are allowed
        (different setups/triggers), so entries are keyed by a generated
        `id` rather than the symbol."""
        with self._lock:
            import uuid

            watches = self.read_watchlist_raw()
            record = {
                "id": uuid.uuid4().hex[:8],
                "symbol": str(entry["symbol"]).upper(),
                "trigger": float(entry["trigger"]),
                "trigger_type": entry.get("trigger_type") or "cross_above",
                **({"stop": float(entry["stop"])} if entry.get("stop") else {}),
                **({"target": float(entry["target"])} if entry.get("target") else {}),
                **(
                    {"volume_multiple": float(entry["volume_multiple"])}
                    if entry.get("volume_multiple")
                    else {}
                ),
                **(
                    {"invalidate_by": str(entry["invalidate_by"])}
                    if entry.get("invalidate_by")
                    else {}
                ),
            }
            watches.append(record)
            self._write_watchlist(watches)
            return record

    def remove_watch(self, watch_id: str) -> bool:
        with self._lock:
            watches = self.read_watchlist_raw()
            keep = [w for w in watches if w.get("id") != watch_id]
            if len(keep) == len(watches):
                return False
            self._write_watchlist(keep)
            self._data["watchlist_results"] = [
                r
                for r in self._data.get("watchlist_results", [])
                if r.get("id") != watch_id
            ]
            self._save()
            return True
