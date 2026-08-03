"""Phase 2 (UX-clarity plan): every scan runs both momentum and value
strategies, with the regime-favored mode ranked first."""

from screener.config import load_config
from screener.pipeline import run_scan
from tests.conftest import make_bull_benchmark, make_healthy_uptrend
from tests.test_regime_value import ModeStub


def test_scan_returns_both_modes_favored_first():
    cfg = load_config(overrides={"universe": {"refresh_constituents": False}})
    stub = ModeStub(make_bull_benchmark())
    stub.data["RELIANCE"] = make_healthy_uptrend(seed=7)  # passes all gates
    res = run_scan(stub, cfg, symbols=["RELIANCE", "WIPRO", "TCS", "INFY"])

    modes = [c["mode"] for c in res.candidates]
    assert "momentum" in modes
    assert "value" in modes

    favored = res.regime.get("mode", "momentum")
    assert res.candidates[0]["mode"] == favored
    first_other = next(i for i, m in enumerate(modes) if m != favored)
    assert all(m == favored for m in modes[:first_other])


def test_stage_buckets_never_double_count_a_symbol():
    cfg = load_config(overrides={"universe": {"refresh_constituents": False}})
    stub = ModeStub(make_bull_benchmark())
    res = run_scan(stub, cfg, symbols=["RELIANCE", "WIPRO", "TCS", "INFY"])

    seen: set[str] = set()
    for bucket in res.stage_buckets.values():
        symbols = [entry["symbol"] for entry in bucket]
        assert not (seen & set(symbols)), "symbol double-counted across stages"
        seen.update(symbols)


def test_narrative_index_populated_for_symbols_with_enough_history():
    cfg = load_config(overrides={"universe": {"refresh_constituents": False}})
    stub = ModeStub(make_bull_benchmark())
    res = run_scan(stub, cfg, symbols=["RELIANCE", "WIPRO", "TCS", "INFY"])

    assert set(res.narrative_index.keys()) <= {"RELIANCE", "WIPRO", "TCS", "INFY"}
    for symbol, narrative in res.narrative_index.items():
        assert narrative["narrative_text"]
        assert narrative["rating"]
