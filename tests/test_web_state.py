import threading

import yaml

from screener.web.state import StateStore


def test_concurrent_position_writes(tmp_path):
    """Two threads adding different symbols concurrently must not corrupt
    positions.yaml (Fix 1.2: file_lock + tmp+rename instead of plain write_text)."""
    store = StateStore(
        state_dir=tmp_path / ".state", positions_file=tmp_path / "positions.yaml"
    )

    def add(symbol, price):
        store.add_position(
            {"symbol": symbol, "entry_price": price, "entry_date": "2026-07-20"}
        )

    t1 = threading.Thread(target=add, args=("AAA", 100.0))
    t2 = threading.Thread(target=add, args=("BBB", 200.0))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    data = yaml.safe_load(store.positions_file.read_text())
    symbols = {p["symbol"] for p in data["positions"]}
    assert symbols == {"AAA", "BBB"}


def test_add_position_appends_tranche_instead_of_rejecting_duplicate(tmp_path):
    """Supersedes the Phase 0 step 3 stopgap (hard-reject a duplicate
    symbol "until tranche support lands"): tranche support has now landed
    (plan 11 step 27), so a second buy of a held symbol APPENDS a tranche
    and recomputes the qty-weighted average cost, instead of erroring."""
    store = StateStore(
        state_dir=tmp_path / ".state", positions_file=tmp_path / "positions.yaml"
    )
    store.add_position(
        {"symbol": "AAA", "entry_price": 100.0, "entry_date": "2026-07-20",
         "qty": 10, "stop_loss": 90.0}
    )
    store.add_position(
        {"symbol": "aaa", "entry_price": 150.0, "entry_date": "2026-08-01", "qty": 10}
    )

    positions = store.read_positions_raw()
    assert len(positions) == 1  # still one position, not two
    pos = positions[0]
    assert pos["entry_price"] == 125.0  # qty-weighted average of 100 and 150
    assert pos["qty"] == 20.0
    assert pos["entry_date"] == "2026-07-20"  # anchored to the FIRST tranche
    assert pos["stop_loss"] == 90.0  # preserved from the original entry
    assert len(pos["tranches"]) == 2
    assert pos["tranches"][0]["price"] == 100.0
    assert pos["tranches"][1]["price"] == 150.0


def test_add_position_stores_qty(tmp_path):
    store = StateStore(
        state_dir=tmp_path / ".state", positions_file=tmp_path / "positions.yaml"
    )
    store.add_position(
        {"symbol": "AAA", "entry_price": 100.0, "entry_date": "2026-07-20", "qty": 50}
    )
    assert store.read_positions_raw()[0]["qty"] == 50.0


def test_close_position_moves_to_ledger_with_realized_pnl(tmp_path):
    store = StateStore(
        state_dir=tmp_path / ".state", positions_file=tmp_path / "positions.yaml"
    )
    store.add_position(
        {"symbol": "AAA", "entry_price": 100.0, "entry_date": "2026-07-20", "qty": 50}
    )
    record = store.close_position("aaa", 120.0, "2026-08-01")
    assert record["realized_pnl_pct"] == 20.0
    assert record["realized_pnl"] == 1000.0

    assert store.read_positions_raw() == []  # removed from open positions
    ledger = store.snapshot()["closed_positions"]
    assert len(ledger) == 1 and ledger[0]["symbol"] == "AAA"

    assert store.close_position("AAA", 100.0, "2026-08-02") is None  # already closed


def test_close_position_without_qty_has_no_rupee_pnl(tmp_path):
    store = StateStore(
        state_dir=tmp_path / ".state", positions_file=tmp_path / "positions.yaml"
    )
    store.add_position({"symbol": "BBB", "entry_price": 50.0, "entry_date": "2026-07-20"})
    record = store.close_position("BBB", 55.0, "2026-08-01")
    assert record["realized_pnl_pct"] == 10.0
    assert record["realized_pnl"] is None


def test_scan_error_and_progress_lifecycle(tmp_path):
    store = StateStore(
        state_dir=tmp_path / ".state", positions_file=tmp_path / "positions.yaml"
    )
    store.set_scan_progress(3, 500)
    assert store.snapshot()["scan_progress"] == {"scanned": 3, "total": 500}

    store.set_scan_error("boom")
    snap = store.snapshot()
    assert snap["last_scan_error"] == "boom"
    assert snap["scan_progress"] is None  # a failed scan is no longer "in progress"

    store.set_picks([{"symbol": "AAA"}])
    snap = store.snapshot()
    assert snap["last_scan_error"] is None  # a fresh successful scan clears the error


def test_add_and_remove_watch(tmp_path):
    store = StateStore(
        state_dir=tmp_path / ".state",
        positions_file=tmp_path / "positions.yaml",
        watchlist_file=tmp_path / "watchlist.yaml",
    )
    record = store.add_watch({"symbol": "aaa", "trigger": 100.0})
    assert record["symbol"] == "AAA"
    assert "id" in record

    watches = store.read_watchlist_raw()
    assert len(watches) == 1 and watches[0]["symbol"] == "AAA"

    assert store.remove_watch(record["id"]) is True
    assert store.read_watchlist_raw() == []
    assert store.remove_watch(record["id"]) is False  # already gone


def test_held_pullback_opportunities_joins_narrative_to_holdings(tmp_path):
    """Plan 11 step 29: build_portfolio_role() never reads positions.yaml,
    so a held symbol in a healthy pullback looks identical to a pullback on
    a symbol you don't own, until this join distinguishes it."""
    store = StateStore(
        state_dir=tmp_path / ".state", positions_file=tmp_path / "positions.yaml"
    )
    store.set_narrative({
        "AAA": {"portfolio_role": "Add on Pullback", "rating": "Constructive",
               "narrative_text": "AAA pulling back to the 150-MA"},
        "BBB": {"portfolio_role": "New Position", "rating": "Strong"},
        "CCC": {"portfolio_role": "Add on Pullback", "rating": "Constructive"},
    })
    # AAA is held (HOLD verdict); CCC has narrative data but is NOT held —
    # must not appear. BBB is held but isn't a pullback — must not appear.
    store.set_monitor_results([
        {"symbol": "AAA", "verdict": "HOLD", "reasons": []},
        {"symbol": "BBB", "verdict": "HOLD", "reasons": []},
    ])

    opportunities = store.held_pullback_opportunities()
    assert len(opportunities) == 1
    assert opportunities[0]["symbol"] == "AAA"
    assert opportunities[0]["portfolio_role"] == "Add on Pullback — you hold this"


def test_watchlist_alert_on_status_transition_to_triggered(tmp_path):
    store = StateStore(
        state_dir=tmp_path / ".state",
        positions_file=tmp_path / "positions.yaml",
        watchlist_file=tmp_path / "watchlist.yaml",
    )
    store.set_watchlist_results(
        [{"id": "w1", "symbol": "X", "status": "APPROACHING", "reasons": []}]
    )
    alerts = store.set_watchlist_results(
        [{"id": "w1", "symbol": "X", "status": "TRIGGERED", "reasons": ["crossed trigger"]}]
    )
    assert len(alerts) == 1 and alerts[0]["verdict"] == "WATCH TRIGGERED"
    # same status again -> no duplicate alert
    alerts = store.set_watchlist_results(
        [{"id": "w1", "symbol": "X", "status": "TRIGGERED", "reasons": ["crossed trigger"]}]
    )
    assert alerts == []
