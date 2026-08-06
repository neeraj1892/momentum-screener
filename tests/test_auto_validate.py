"""Plan 11 review remediation Phase 7: post-scan deep-data stage +
evidence-gated auto-enablement. Both `auto_validate.enabled` and
`auto_validate.auto_enable` default false, so no existing install's
behaviour changes; producing evidence and acting on it are separate,
deliberately independent risk decisions."""
from __future__ import annotations

from screener.config import load_config


def test_auto_validate_config_defaults_are_all_off():
    cfg = load_config(overrides={"providers": {"nse": {"enabled": False}}})
    av = cfg.strategies.auto_validate
    assert av.enabled is False
    assert av.auto_enable is False
    assert av.auto_disable_on_fail is True
    assert list(av.strategies) == ["swing"]
    assert int(av.years) == 5
    assert int(av.max_artifact_age_days) == 90
    assert int(av.min_days_between_runs) == 7
