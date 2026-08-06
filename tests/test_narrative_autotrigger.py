"""Auto-trigger for narrative recalibration (plan 13).

Covers the one piece of real logic in the trigger: the staleness decision
(`_narrative_calibration_is_current`) and that the scan-time trigger stays a
no-op while calibration is current. No network, no file writes — the artifact
loader and config fingerprint are patched at their source modules.
"""

from __future__ import annotations

import os
import subprocess
import time

from screener import cli
from screener.core import utils as core_utils
from screener.narrative import backtest as nb


def _patch(monkeypatch, tmp_path, artifact, fingerprint, age_days=0.0):
    """Point the staleness check at a real temp artifact whose mtime we control."""
    p = tmp_path / "narrative_backtest.json"
    p.write_text("{}", encoding="utf-8")
    if age_days:
        old = time.time() - age_days * 86400
        os.utime(p, (old, old))
    monkeypatch.setattr(nb, "load_narrative_backtest", lambda cfg: artifact)
    monkeypatch.setattr(nb, "narrative_backtest_path", lambda cfg: p)
    monkeypatch.setattr(core_utils, "config_fingerprint", lambda cfg: fingerprint)


def test_current_when_hash_matches_and_fresh(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, {"config_hash": "abc"}, "abc", age_days=0)
    assert cli._narrative_calibration_is_current(object()) is True


def test_stale_when_hash_differs(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, {"config_hash": "old"}, "new")
    assert cli._narrative_calibration_is_current(object()) is False


def test_stale_when_artifact_missing(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, None, "whatever")
    assert cli._narrative_calibration_is_current(object()) is False


def test_current_when_within_max_age(monkeypatch, tmp_path):
    # 10-day-old artifact, config unchanged -> still current (default max 30)
    _patch(monkeypatch, tmp_path, {"config_hash": "abc"}, "abc", age_days=10)
    assert cli._narrative_calibration_is_current(object()) is True


def test_stale_when_older_than_max_age(monkeypatch, tmp_path):
    # 40-day-old artifact -> refit owed even though config_hash still matches
    _patch(monkeypatch, tmp_path, {"config_hash": "abc"}, "abc", age_days=40)
    assert cli._narrative_calibration_is_current(object()) is False


class _FakeCfg:
    def get(self, key, default=None):
        return (
            {"file": "narrative_backtest.json"}
            if key == "narrative_backtest"
            else default
        )


def test_autotrigger_spawns_nothing_when_current(monkeypatch):
    monkeypatch.setattr(cli, "_narrative_calibration_is_current", lambda cfg: True)
    spawned = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: spawned.append(a))
    cli._maybe_trigger_narrative_recal(_FakeCfg())
    assert spawned == []


def test_autotrigger_spawns_when_stale_and_not_running(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "_narrative_calibration_is_current", lambda cfg: False)
    # a path whose .running marker does not exist -> no refit in flight
    monkeypatch.setattr(
        nb, "narrative_backtest_path", lambda cfg: tmp_path / "narrative_backtest.json"
    )
    spawned = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: spawned.append(a))
    cli._maybe_trigger_narrative_recal(_FakeCfg())
    assert len(spawned) == 1
    assert "--if-stale" in spawned[0][0]


def test_autotrigger_skips_when_refit_in_flight(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "_narrative_calibration_is_current", lambda cfg: False)
    monkeypatch.setattr(
        nb, "narrative_backtest_path", lambda cfg: tmp_path / "narrative_backtest.json"
    )
    (tmp_path / "narrative_backtest.running").write_text("running", encoding="utf-8")
    spawned = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: spawned.append(a))
    cli._maybe_trigger_narrative_recal(_FakeCfg())
    assert spawned == []
