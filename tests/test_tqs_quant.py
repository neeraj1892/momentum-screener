"""Epic B tests: the quantitative engine, end to end on synthetic evidence."""
import datetime as dt

import pytest

from screener.tqs.artifacts import ArtifactStore, EvidenceLog
from screener.tqs.domain import ScoreStatus
from screener.tqs.engine import ScoreContext
from screener.tqs.quant.calibration import build_table, lookup
from screener.tqs.quant.correlation import correlation_report, spearman
from screener.tqs.quant.engine import CalibratedEngine
from screener.tqs.quant.normalization import (compress_reference,
                                              percentile_rank, zscore)
from screener.tqs.quant.recalibrate import recalibrate
from screener.tqs.quant.validation import (bootstrap_ic_ci, lift, oos_ic, psi,
                                            walk_forward_split)
from screener.tqs.quant.weights import ic_shrinkage_weights
from screener.tqs.registry import FeatureRegistry


# ------------------------------------------------------------ synthetic data

def synth_dataset(n=400, predictive=True, start="2025-01-01"):
    """Deterministic dataset: block 'sig' drives outcomes, 'noise' doesn't."""
    d0 = dt.date.fromisoformat(start)
    rows, picks = [], []
    for i in range(n):
        s = (i * 37) % 100                       # signal, well mixed
        z = (i * 13 + 7) % 100                   # unrelated
        success = ((s + (i % 23)) > 55) if predictive else (i % 2 == 0)
        date = (d0 + dt.timedelta(days=i)).isoformat()
        pid = f"scan:S{i}:{date}"
        rows.append((pid, {"sig": {"x": float(s)},
                           "noise": {"y": float(z)}}))
        picks.append({"id": pid, "picked_on": date,
                      "status": "target2_hit" if success else "stopped",
                      "outcome": {}})
    return rows, picks


@pytest.fixture
def fitted(tmp_path):
    """A recalibrated tmp store from the predictive synthetic dataset."""
    log = EvidenceLog(tmp_path / "e.json")
    # n=500, not 400: holdout is now sized by holdout_frac (0.3 default),
    # not embargo_days -- train must still clear min_per_strategy=300 rows.
    rows, picks = synth_dataset(500)
    for pid, ev in rows:
        log.record(pid, "momentum", ev, {"definition": "target1_before_stop"},
                   "testschema")
    store = ArtifactStore(tmp_path / "a")
    report = recalibrate(log, picks, store, FeatureRegistry(),
                         min_pooled=100, min_per_strategy=300,
                         bin_min=30, n0=300, embargo_days=60)
    return store, report, log, picks


# ------------------------------------------------------------- primitives ---

def test_normalization_primitives():
    ref = [1.0, 2.0, 3.0, 4.0]
    assert percentile_rank(ref, 2.5) == 0.5
    assert percentile_rank(ref, 99) == 1.0
    assert abs(zscore([0, 2, 4], 2)) < 1e-9
    c = compress_reference(list(map(float, range(1000))))
    assert len(c) == 101 and c[0] == 0 and c[-1] == 999
    assert c == compress_reference(list(map(float, range(1000))))  # determinism


def test_spearman_and_redundancy_clusters():
    a = list(map(float, range(50)))
    assert spearman(a, a) == pytest.approx(1.0)
    assert spearman(a, [-x for x in a]) == pytest.approx(-1.0)
    rep = correlation_report({"f1": a, "f2": [x * 2 + 1 for x in a],
                              "f3": [float((i * 31) % 17) for i in range(50)]})
    assert ["f1", "f2"] in rep["redundant_clusters"]
    assert all("f3" not in c for c in rep["redundant_clusters"])
    assert rep["recommendation"]


def test_ic_weights_favor_signal_and_shrink():
    rows, picks = synth_dataset(400)
    branks = [{"sig": r[1]["sig"]["x"] / 100, "noise": r[1]["noise"]["y"] / 100}
              for r in rows]
    outs = [p["status"] == "target2_hit" for p in picks]
    fit = ic_shrinkage_weights(branks, outs, n0=300)
    assert fit["weights"]["sig"] > fit["weights"]["noise"]
    assert abs(sum(fit["weights"].values()) - 1) < 1e-6
    # tiny sample -> shrinkage keeps weights near equal
    small = ic_shrinkage_weights(branks[:30], outs[:30], n0=300)
    assert abs(small["weights"]["sig"] - 0.5) < 0.12
    # cap: no block above 2x equal weight
    assert all(w <= 2 / 2 + 1e-9 for w in fit["weights"].values())


def test_calibration_table_monotone_and_lookup():
    scores = [i / 100 for i in range(100)] * 4
    outs = [s > 0.5 or (i % 11 == 0) for i, s in enumerate(scores)]
    table = build_table(scores, outs, bin_min=30)
    rates = [b["rate"] for b in table["bins"]]
    assert rates == sorted(rates)                        # PAVA monotone
    assert all(b["n"] >= 30 for b in table["bins"])
    assert lookup(table, -5)["lo"] == table["bins"][0]["lo"]
    assert lookup(table, 5) == table["bins"][-1]
    assert build_table([0.5] * 10, [True] * 10, bin_min=30)["bins"] == []


def test_validation_primitives():
    rows = [{"date": f"2025-01-{d:02d}"} for d in range(1, 29)]
    # holdout is sized by holdout_frac now, not embargo_days (that's purely
    # the purge gap) -- no per-row resolved_on here, so nothing is purged.
    train, hold = walk_forward_split(rows, embargo_days=7, holdout_frac=0.3)
    assert len(train) + len(hold) == 28
    assert len(hold) == round(28 * 0.3)
    assert oos_ic([i / 12 for i in range(12)],
                  [i >= 6 for i in range(12)]) > 0
    lf = lift([0.9, 0.8, 0.1, 0.2], [True, True, False, False])
    assert lf["lift"] > 0
    assert psi([1.0] * 50, [1.0] * 50) == 0.0
    assert psi(list(map(float, range(100))),
               list(map(float, range(50, 150)))) > 0.1


def test_bootstrap_ic_ci_lower_bound_below_point_estimate():
    """The gate compares the CI LOWER bound, not the point estimate — a
    point estimate that beats the incumbent by chance on a small/noisy
    holdout must not be enough on its own."""
    import random

    rng = random.Random(3)
    scores = [rng.random() for _ in range(40)]
    outcomes = [rng.random() > 0.5 for _ in range(40)]  # no real signal
    ci = bootstrap_ic_ci(scores, outcomes, n_trials=300)
    assert ci["low"] < ci["point"] < ci["high"]

    too_few = bootstrap_ic_ci([0.1, 0.2], [True, False])
    assert too_few["low"] is None


# ------------------------------------------------------------ recalibration ---

def test_recalibrate_activates_and_is_deterministic(tmp_path, fitted):
    store, report, log, picks = fitted
    assert report["activated"] is True
    assert report["validation"]["holdout_ic"] > 0
    assert report["validation"]["lift"]["lift"] > 0
    assert "momentum" in (store.get("calibration",
                                    store.latest_pointer("calibration"))
                          ["per_strategy"])
    # determinism: refit into a fresh store -> identical artifact hashes
    store2 = ArtifactStore(tmp_path / "a2")
    report2 = recalibrate(log, picks, store2, FeatureRegistry(),
                          min_pooled=100, min_per_strategy=300,
                          bin_min=30, n0=300, embargo_days=60)
    assert report2["weight_set"] == report["weight_set"]
    assert report2["calibration_table"] == report["calibration_table"]


def test_walk_forward_split_purges_train_rows_whose_outcome_leaks_into_holdout():
    """Regression: embargo_days used to just size the holdout (last N
    calendar days) with no purge gap at all -- a train row's outcome could
    resolve (resolved_on) inside the holdout window, leaking test
    information into training. 10 daily rows, holdout_frac=0.3 -> holdout
    = last 3 dates (Jan 8-10), each row's outcome resolves 3 days later."""
    rows = [
        {"date": f"2025-01-{d:02d}", "resolved_on": f"2025-01-{d + 3:02d}"}
        for d in range(1, 11)
    ]
    train, holdout = walk_forward_split(rows, embargo_days=3, holdout_frac=0.3)
    assert {r["date"] for r in holdout} == {"2025-01-08", "2025-01-09", "2025-01-10"}
    # Jan 3-7 resolve on/after Jan 6, past the Jan 5 embargo cutoff (holdout
    # starts Jan 8, minus 3 days) -- purged. Only Jan 1-2 survive in train.
    assert {r["date"] for r in train} == {"2025-01-01", "2025-01-02"}
    assert len(train) + len(holdout) < len(rows)  # purged rows vanish entirely


def test_recalibrate_refuses_a_holdout_below_the_floor(tmp_path):
    """Regression: a 10-outcome holdout used to be enough to activate new
    production weights. min_holdout now defaults to 30 — 90 rows at the
    default holdout_frac=0.3 gives a holdout of ~27, below the floor, so
    recalibrate must refuse rather than activate on so little evidence."""
    log = EvidenceLog(tmp_path / "e.json")
    rows, picks = synth_dataset(90)
    for pid, ev in rows:
        log.record(pid, "momentum", ev, {}, "s")
    report = recalibrate(
        log, picks, ArtifactStore(tmp_path / "a"), FeatureRegistry(),
        min_pooled=50, min_per_strategy=300, bin_min=30, n0=300,
        embargo_days=60,
    )
    assert report["activated"] is False
    assert "insufficient rows after walk-forward split" in report["reason"]


def test_recalibrate_refuses_small_ledger(tmp_path):
    log = EvidenceLog(tmp_path / "e.json")
    rows, picks = synth_dataset(40)
    for pid, ev in rows:
        log.record(pid, "momentum", ev, {}, "s")
    report = recalibrate(log, picks, ArtifactStore(tmp_path / "a"),
                         FeatureRegistry(), min_pooled=100)
    assert report["activated"] is False
    assert "insufficient evidence" in report["reason"]


def test_holdout_gate_blocks_worse_fit(tmp_path, fitted):
    store, _, log, _ = fitted
    good_w = store.latest_pointer("weights")
    # now try to recalibrate on outcomes with NO signal -> gate must hold
    rows, bad_picks = synth_dataset(400, predictive=False)
    report = recalibrate(log, bad_picks, store, FeatureRegistry(),
                         min_pooled=100, min_per_strategy=300,
                         bin_min=30, n0=300, embargo_days=60)
    assert report["activated"] is False
    assert "holdout gate failed" in report["reason"]
    assert store.latest_pointer("weights") == good_w    # incumbent survives


# -------------------------------------------------------------- the engine ---

def test_calibrated_engine_end_to_end(fitted):
    store, _, _, _ = fitted
    eng = CalibratedEngine(store=store)
    ctx = ScoreContext(strategy="momentum", resolved_outcomes=400)
    strong = eng.score({"sig": {"x": 95.0}, "noise": {"y": 50.0}}, ctx)
    weak = eng.score({"sig": {"x": 5.0}, "noise": {"y": 50.0}}, ctx)
    assert strong.status is ScoreStatus.CALIBRATED
    assert 0 <= weak.probability <= strong.probability <= 1
    assert strong.evidence.n >= 30
    assert strong.evidence.interval_pct[0] < strong.evidence.success_rate_pct
    assert strong.contributions and strong.weight_set
    assert any(b.rank is not None and b.weight is not None
               for b in strong.blocks)
    # determinism
    again = eng.score({"sig": {"x": 95.0}, "noise": {"y": 50.0}}, ctx)
    assert again.probability == strong.probability


def test_calibrated_engine_honest_degradation(tmp_path, fitted):
    empty = CalibratedEngine(store=ArtifactStore(tmp_path / "empty"))
    r = empty.score({"sig": {"x": 50.0}}, ScoreContext(strategy="momentum"))
    assert r.status is ScoreStatus.INSUFFICIENT_EVIDENCE
    store, _, _, _ = fitted
    eng = CalibratedEngine(store=store)
    refused = eng.score({"sig": {"x": None}, "noise": {"y": None},
                         "more": {"z": None}, "b4": {"w": 1.0}},
                        ScoreContext(strategy="momentum"))
    assert refused.status is ScoreStatus.REFUSED


def test_unknown_strategy_falls_back_to_pooled(fitted):
    store, _, _, _ = fitted
    eng = CalibratedEngine(store=store)
    r = eng.score({"sig": {"x": 80.0}, "noise": {"y": 10.0}},
                  ScoreContext(strategy="brand_new_strategy"))
    assert r.status is ScoreStatus.CALIBRATED
    assert "pooled" in r.evidence.cohort