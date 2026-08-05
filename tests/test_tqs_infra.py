"""Epic A tests: TQS infrastructure with no quantitative model."""

import dataclasses
import re
from pathlib import Path

import pandas as pd
import pytest

from screener.config import load_config
from screener.tqs.artifacts import ArtifactStore, EvidenceLog
from screener.tqs.domain import ScoreStatus, TradeQualityScore
from screener.tqs.engine import ScoreContext, UncalibratedEngine, get_engine
from screener.tqs.outcomes import get_definition
from screener.tqs.registry import FeatureRegistry
from screener.tqs.service import TQSService
from tests.conftest import make_bull_benchmark, make_healthy_uptrend

SRC = Path(__file__).resolve().parent.parent / "screener"


@pytest.fixture
def registry():
    return FeatureRegistry()


def _candidate():
    from screener.indicators.engine import compute_snapshot
    from screener.scoring.recommender import build_trade_plan

    cfg = load_config()
    df = make_healthy_uptrend(seed=7)
    snap = compute_snapshot(df, make_bull_benchmark(), cfg)
    return {
        "symbol": "TEST",
        "strategy": "momentum",
        "snapshot": snap,
        "trade_plan": build_trade_plan(df, snap, cfg),
        "score": {"components": {"fundamentals": 72.0}},
        "sector_strength": 4.2,
    }


# ---------------------------------------------------------------- registry ---


def test_registry_loads_validates_and_fingerprints(registry):
    assert registry.block_names()[0] == "trend_momentum"
    assert len(registry.fingerprint) == 12
    assert registry.fingerprint == FeatureRegistry().fingerprint  # stable


def test_registry_rejects_bad_config(tmp_path):
    bad = tmp_path / "f.yaml"
    bad.write_text(
        "schema_version: 1\nblocks:\n- name: b\n  features:\n"
        "  - {name: x, source: a.b, direction: band, "
        "on_missing: omit, explain: x}\n"
    )
    with pytest.raises(ValueError, match="band needs"):
        FeatureRegistry(bad)


def test_extraction_orientation_and_missing(registry):
    cand = _candidate()
    ev = registry.extract(cand)
    snap = cand["snapshot"]
    # 'lower' features are negated so higher-is-better everywhere
    assert ev["volatility_risk"]["atr_pct"] == -snap["atr_pct"]
    # 'band' features become -|x - center|
    assert ev["trend_momentum"]["rsi_band"] == -abs(snap["rsi"] - 60)
    # missing paths follow on_missing: omit -> None
    cand2 = dict(cand)
    cand2.pop("sector_strength")
    assert registry.extract(cand2)["market_context"]["sector_rs"] is None


# ---------------------------------------------------------------- outcomes ---


def _flat(price=500.0, days=90, end="2026-07-31"):
    idx = pd.bdate_range(end=end, periods=days)
    return pd.DataFrame(
        {
            "open": price,
            "high": price * 1.004,
            "low": price * 0.996,
            "close": price,
            "volume": 1e6,
        },
        index=idx,
    )


def test_outcome_definitions():
    d = get_definition("target1_before_stop")
    pick = {
        "picked_on": "2026-06-01",
        "entry_price": 500.0,
        "stop_loss": 480.0,
        "target_1": 520.0,
        "exit_window": ["2026-06-20", "2026-07-10"],
    }
    win = _flat()
    win.loc[pd.Timestamp("2026-06-10"), "high"] = 521.0
    assert d.resolve(pick, win) is True
    loss = _flat()
    loss.loc[pd.Timestamp("2026-06-10"), "low"] = 479.0
    assert d.resolve(pick, loss) is False
    # window over without T1 -> failure; still-open window -> None
    assert d.resolve(pick, _flat()) is False
    open_pick = dict(pick, exit_window=["2026-09-01", "2026-10-01"])
    assert d.resolve(open_pick, _flat()) is None

    nd = get_definition("positive_return_after_n_days")
    up = _flat()
    up.loc[up.index > "2026-07-01", "close"] = 510.0
    assert nd.resolve(dict(pick, outcome_params={"days": 30}), up) is True
    assert nd.resolve(dict(pick, outcome_params={"days": 500}), up) is None
    with pytest.raises(KeyError):
        get_definition("astrology")


# ------------------------------------------------------------------ engine ---


def test_uncalibrated_engine_claims_nothing(registry):
    ev = registry.extract(_candidate())
    r = UncalibratedEngine().score(ev, ScoreContext(strategy="momentum"))
    assert r.status is ScoreStatus.UNCALIBRATED
    assert r.probability is None
    assert all(b.rank is None and b.weight is None for b in r.blocks)
    assert "calibration pending" in r.notes[0]
    assert isinstance(get_engine("uncalibrated"), UncalibratedEngine)
    with pytest.raises(KeyError):
        get_engine("astrological")


# --------------------------------------------------------------- artifacts ---


def test_artifact_store_immutable_and_versioned(tmp_path):
    store = ArtifactStore(tmp_path)
    h1 = store.put("weights", {"a": 1})
    assert store.put("weights", {"a": 1}) == h1  # idempotent
    assert store.get("weights", h1) == {"a": 1}
    h2 = store.put("weights", {"a": 2})
    store.activate("weights", h1)
    store.activate("weights", h2)
    assert store.latest_pointer("weights") == h2
    store.activate("weights", h1)  # rollback
    assert store.latest_pointer("weights") == h1
    assert store.pointer_history("weights") == [h1, h2, h1]


def test_evidence_log_write_once(tmp_path):
    log = EvidenceLog(tmp_path / "e.json")
    assert (
        log.record(
            "scan:X:2026-07-31",
            "momentum",
            {"b": {"f": 1.0}},
            {"definition": "target1_before_stop"},
            "abc",
        )
        is True
    )
    assert (
        log.record(
            "scan:X:2026-07-31",
            "momentum",
            {"b": {"f": 9.9}},
            {"definition": "target1_before_stop"},
            "abc",
        )
        is False
    )
    assert log.count_for("momentum") == 1


# ----------------------------------------------------------------- service ---


def test_service_end_to_end_uncalibrated(tmp_path):
    cfg = load_config()
    svc = TQSService(
        cfg,
        store=ArtifactStore(tmp_path / "a"),
        evidence_log=EvidenceLog(tmp_path / "e.json"),
    )
    score = svc.score_candidate(
        _candidate(), regime={"vol_regime": "Normal"}, pick_id="scan:TEST:2026-07-31"
    )
    assert isinstance(score, TradeQualityScore)
    assert score.status is ScoreStatus.UNCALIBRATED and score.score is None
    assert "Not calibrated" in score.explanation.headline
    assert score.completeness > 0.8
    assert set(score.confidence.dimensions) == {
        "historical_evidence",
        "data_completeness",
        "market_stability",
    }
    assert score.version.algorithm.startswith("uncalibrated-")
    assert len(score.version.feature_schema) == 12
    d = score.to_dict()
    assert d["status"] == "UNCALIBRATED"  # stable transport
    # evidence recorded write-once
    svc.score_candidate(_candidate(), pick_id="scan:TEST:2026-07-31")
    assert svc.status()["evidence_rows"] == 1
    assert svc.status()["evidence_by_strategy"] == {"momentum": 1}


def test_scan_attaches_tqs():
    from screener.pipeline import run_scan
    from tests.conftest import make_bull_benchmark, make_healthy_uptrend
    from tests.test_regime_value import ModeStub

    cfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "providers": {"nse": {"enabled": False}},
        }
    )
    stub = ModeStub(make_bull_benchmark())
    stub.data["RELIANCE"] = make_healthy_uptrend(seed=7)
    res = run_scan(stub, cfg, symbols=["RELIANCE", "WIPRO", "TCS", "INFY"])
    assert res.candidates
    tqs = res.candidates[0]["tqs"]
    assert tqs["status"] == "UNCALIBRATED"
    assert tqs["version"]["feature_schema"]


# ----------------------------------------------------- architecture tests ---


def _read_all(pattern: str) -> str:
    return "\n".join(p.read_text() for p in SRC.glob(pattern))


def test_arch_quant_layer_never_knows_infrastructure():
    quant_dir = SRC / "tqs" / "quant"
    if not quant_dir.exists():
        return  # Epic B not built yet
    code = _read_all("tqs/quant/**/*.py")
    for forbidden in (
        "fastapi",
        "screener.web",
        "from ..web",
        "from ...web",
        "BaseModel",
        "HTTPException",
        "StateStore",
    ):
        assert forbidden not in code, f"quant layer references {forbidden}"


def test_arch_ui_never_knows_mathematics():
    web_code = _read_all("web/*.py")
    assert "tqs.quant" not in web_code  # UI sees service only
    assert (
        re.search(r"from \.\.tqs\.service|from \.\.tqs import", web_code)
        or "tqs.service" in web_code
    )
    html = (SRC / "web" / "static" / "index.html").read_text(encoding="utf-8")
    for term in ("shrinkage", "PAVA", "information coefficient", "isotonic"):
        assert term.lower() not in html.lower()


def test_arch_domain_is_math_free_and_frozen():
    code = (SRC / "tqs" / "domain.py").read_text()
    for forbidden in ("import numpy", "import pandas", "scipy", ".quant"):
        assert forbidden not in code
    from screener.tqs.domain import VersionStamp

    stamp = VersionStamp(algorithm="x")
    with pytest.raises(dataclasses.FrozenInstanceError):
        stamp.algorithm = "y"
