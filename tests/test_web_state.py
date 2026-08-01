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
