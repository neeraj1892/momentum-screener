from datetime import datetime, timedelta

import pytest

from screener.config import load_config
from screener.core.utils import config_fingerprint
from screener.strategies.momentum import MomentumStrategy
from screener.validation import (
    auto_enable_conditions,
    build_validation_artifact,
    should_auto_enable,
    simulate_strategy,
)
from tests.conftest import make_bull_benchmark, make_uptrend


def test_simulate_strategy_momentum_produces_records_and_is_deterministic(cfg):
    hist = {"AAA": make_uptrend(days=500, seed=71), "BBB": make_uptrend(days=500, seed=72)}
    bench = make_bull_benchmark(days=500)
    strat = MomentumStrategy(cfg)
    r1 = simulate_strategy(hist, bench, cfg, strat)
    r2 = simulate_strategy({k: v.copy() for k, v in hist.items()}, bench.copy(), cfg, strat)
    assert r1 == r2
    for r in r1:
        assert set(r) == {
            "symbol", "date", "resolved_date", "strategy", "band",
            "hit_t1", "hit_t2", "stopped", "ret_pct",
        }
        assert r["strategy"] == "momentum"


def test_build_validation_artifact_shape(cfg):
    hist = {"AAA": make_uptrend(days=500, seed=71), "BBB": make_uptrend(days=500, seed=72)}
    bench = make_bull_benchmark(days=500)
    artifact = build_validation_artifact(hist, bench, cfg, "momentum")
    assert artifact["strategy"] == "momentum"
    assert "gate" in artifact and isinstance(artifact["gate"]["passed"], bool)
    assert artifact["gate"]["reason"]
    assert "holdout" in artifact and "bootstrap_ci_pct" in artifact["holdout"]
    assert "band_fdr" in artifact and len(artifact["band_fdr"]["bands"]) == 4
    # tiny synthetic universe: nowhere near the evidence floor -> gate withholds judgment honestly
    assert artifact["gate"]["passed"] is False


def test_validate_unknown_strategy_raises(cfg):
    with pytest.raises(ValueError):
        build_validation_artifact({}, make_bull_benchmark(), cfg, "not_a_real_strategy")


def test_validate_strategy_swing_runs_even_though_disabled_in_config(cfg):
    """The harness must instantiate strategies directly from the registry,
    not via build_strategies() (which skips config-disabled strategies) —
    validating a strategy BEFORE it's enabled is the whole point."""
    hist = {"AAA": make_uptrend(days=500, seed=71)}
    bench = make_bull_benchmark(days=500)
    artifact = build_validation_artifact(hist, bench, cfg, "swing")
    assert artifact["strategy"] == "swing"


# --------------------------------------------- should_auto_enable (step 31) ---

def _auto_enable_cfg(**overrides):
    return load_config(overrides={
        "providers": {"nse": {"enabled": False}},
        "strategies": {"auto_validate": {"auto_enable": True, **overrides}},
    })


def _passing_artifact(cfg, **overrides) -> dict:
    artifact = {
        "strategy": "swing",
        "generated": datetime.now().isoformat(timespec="seconds"),
        "config_hash": config_fingerprint(cfg),
        "gate": {"passed": True, "reason": "holdout beats a zero-edge incumbent"},
    }
    artifact.update(overrides)
    return artifact


def test_should_auto_enable_passes_all_four_conditions():
    cfg = _auto_enable_cfg()
    ok, reason = should_auto_enable(_passing_artifact(cfg), cfg)
    assert ok is True
    assert reason


def test_should_auto_enable_rejects_a_failed_gate():
    cfg = _auto_enable_cfg()
    artifact = _passing_artifact(
        cfg, gate={"passed": False, "reason": "insufficient holdout evidence"}
    )
    ok, reason = should_auto_enable(artifact, cfg)
    assert ok is False
    assert "gate" in reason and "insufficient holdout evidence" in reason


def test_should_auto_enable_rejects_a_stale_config_hash():
    cfg = _auto_enable_cfg()
    artifact = _passing_artifact(cfg, config_hash="not-the-real-hash")
    ok, reason = should_auto_enable(artifact, cfg)
    assert ok is False
    assert "config_hash" in reason


def test_should_auto_enable_rejects_an_old_artifact():
    cfg = _auto_enable_cfg(max_artifact_age_days=90)
    stale_ts = (datetime.now() - timedelta(days=200)).isoformat(timespec="seconds")
    artifact = _passing_artifact(cfg, generated=stale_ts)
    ok, reason = should_auto_enable(artifact, cfg)
    assert ok is False
    assert "days old" in reason


def test_should_auto_enable_rejects_when_auto_enable_flag_is_off():
    cfg = load_config(overrides={
        "providers": {"nse": {"enabled": False}},
        "strategies": {"auto_validate": {"auto_enable": False}},
    })
    ok, reason = should_auto_enable(_passing_artifact(cfg), cfg)
    assert ok is False
    assert "auto_enable is off" in reason


# ----------------------------------------- auto_enable_conditions (step 34) ---

def test_auto_enable_conditions_reports_all_four_independently_even_after_a_failure():
    """Unlike `should_auto_enable` (short-circuits on the first failed
    condition), the step-34 audit trail needs every condition's own
    pass/fail -- a failed gate must not hide whether the OTHER three would
    have passed."""
    cfg = _auto_enable_cfg()
    artifact = _passing_artifact(
        cfg, gate={"passed": False, "reason": "insufficient holdout evidence"},
        config_hash="not-the-real-hash",
    )
    conditions = auto_enable_conditions(artifact, cfg)
    assert conditions == {
        "gate_passed": False,
        "config_hash_matched": False,
        "artifact_fresh": True,
        "auto_enable_on": True,
    }


def test_auto_enable_conditions_all_true_when_everything_passes():
    cfg = _auto_enable_cfg()
    conditions = auto_enable_conditions(_passing_artifact(cfg), cfg)
    assert all(conditions.values())


# ----------------------------------------- build_strategies remedy a' (33) ---

def test_build_strategies_evidence_enables_a_config_disabled_strategy(tmp_path):
    """Plan 11 review remediation step 33 (remedy a'): a config-disabled
    strategy (trend_following ships `enabled: false`) also counts as
    enabled once its own artifact is passing/fresh/config-hash-matched
    AND it's named in `auto_validate.strategies` -- with NOTHING written
    to config.user.yaml or config.yaml."""
    from screener.core.utils import config_fingerprint
    from screener.strategies import build_strategies

    cfg = load_config(overrides={
        "providers": {"nse": {"enabled": False}},
        "strategies": {
            "auto_validate": {
                "enabled": True, "auto_enable": True,
                "strategies": ["trend_following"],
                "validation_file_pattern": str(tmp_path / "strategy_validation_{name}.json"),
            },
        },
    })
    fingerprint_before = config_fingerprint(cfg)

    import json

    from screener.validation import validation_path

    artifact = {
        "strategy": "trend_following",
        "generated": datetime.now().isoformat(timespec="seconds"),
        "config_hash": config_fingerprint(cfg),
        "gate": {"passed": True, "reason": "holdout beats a zero-edge incumbent"},
    }
    validation_path(cfg, "trend_following").write_text(json.dumps(artifact))

    strategies = build_strategies(cfg)
    assert "trend_following" in strategies
    # config_fingerprint must be UNCHANGED by the presence of the artifact
    # or by consulting it -- the whole point of remedy a' is that nothing
    # in cfg.as_dict() ever moves.
    assert config_fingerprint(cfg) == fingerprint_before


def test_build_strategies_ignores_a_failing_artifact():
    cfg = load_config(overrides={
        "providers": {"nse": {"enabled": False}},
        "strategies": {
            "auto_validate": {"enabled": True, "auto_enable": True,
                              "strategies": ["trend_following"]},
        },
    })
    from screener.strategies import build_strategies

    assert "trend_following" not in build_strategies(cfg)  # no artifact at all yet


def test_build_strategies_never_disables_a_manually_enabled_strategy(tmp_path):
    """A manually-enabled strategy (momentum, value, swing all ship
    enabled) must never be turned off by artifact state -- automation may
    only ever ENABLE a config-disabled strategy, never override a human's
    explicit choice."""
    import json

    from screener.strategies import build_strategies
    from screener.validation import validation_path

    cfg = load_config(overrides={
        "providers": {"nse": {"enabled": False}},
        "strategies": {
            "auto_validate": {
                "enabled": True, "auto_enable": True, "strategies": ["swing"],
                "validation_file_pattern": str(tmp_path / "strategy_validation_{name}.json"),
            },
        },
    })
    failing_artifact = {
        "strategy": "swing",
        "generated": datetime.now().isoformat(timespec="seconds"),
        "config_hash": config_fingerprint(cfg),
        "gate": {"passed": False, "reason": "insufficient holdout evidence"},
    }
    validation_path(cfg, "swing").write_text(json.dumps(failing_artifact))

    assert "swing" in build_strategies(cfg)  # manually enabled in config.yaml -- unaffected


def test_auto_enable_never_disturbs_momentum_calibration(tmp_path):
    """Plan 11 review remediation step 33 acceptance: after an auto-enable,
    a momentum pick's `attach_evidence` must still report
    `calibrated: True`, and `config.user.yaml`/`config.yaml` are both
    untouched -- remedy a' means enablement never touches
    `cfg.as_dict()`, so nothing that keys off it (calibration's own
    config-hash discipline, or anything else) can go stale as a side
    effect."""
    import json

    from screener.calibration import attach_evidence
    from screener.strategies import build_strategies
    from screener.validation import validation_path

    cfg = load_config(overrides={
        "providers": {"nse": {"enabled": False}},
        "strategies": {
            "auto_validate": {
                "enabled": True, "auto_enable": True,
                "strategies": ["trend_following"],
                "validation_file_pattern": str(tmp_path / "strategy_validation_{name}.json"),
            },
        },
    })
    cal = {"positional": {
        "overall": {"n": 100, "p_t1": 0.8, "p_t2": 0.6, "p_stop": 0.2,
                    "p_win": 0.7, "avg_win_pct": 5.0, "avg_loss_pct": -2.5,
                    "ev_pct": 2.75},
        "bands": {"80+": {"n": 50, "p_t1": 0.85, "p_t2": 0.65, "p_stop": 0.15,
                          "p_win": 0.75, "avg_win_pct": 5.5, "avg_loss_pct": -2.2,
                          "ev_pct": 3.58}},
    }}
    pick = {"score": {"total": 86.0}}
    attach_evidence(pick, cal, cfg)
    assert pick["evidence"]["calibrated"] is True  # before any auto-enable

    artifact = {
        "strategy": "trend_following",
        "generated": datetime.now().isoformat(timespec="seconds"),
        "config_hash": config_fingerprint(cfg),
        "gate": {"passed": True, "reason": "holdout beats a zero-edge incumbent"},
    }
    validation_path(cfg, "trend_following").write_text(json.dumps(artifact))
    assert "trend_following" in build_strategies(cfg)  # the auto-enable actually fires

    pick_after = {"score": {"total": 86.0}}
    attach_evidence(pick_after, cal, cfg)
    assert pick_after["evidence"] == pick["evidence"]  # byte-identical, unaffected

    assert not (tmp_path / "config.user.yaml").exists()  # nothing written anywhere
