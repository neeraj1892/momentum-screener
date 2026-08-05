"""Plan 11 step 33: the `scan` CLI command's earnings-calendar auto-
populate hook. Uses a tmp_path-scoped earnings.csv throughout — this must
NEVER touch the real project-root earnings.csv during a test run."""

from screener.cli import _auto_populate_earnings_calendar
from screener.config import load_config


def test_skips_when_auto_populate_disabled(tmp_path):
    cfg = load_config(overrides={"earnings": {"auto_populate": False}})
    path = tmp_path / "earnings.csv"
    _auto_populate_earnings_calendar(cfg, path=path)
    assert not path.exists()


def test_skips_when_nse_provider_disabled(tmp_path):
    cfg = load_config(overrides={"providers": {"nse": {"enabled": False}}})
    path = tmp_path / "earnings.csv"
    _auto_populate_earnings_calendar(cfg, path=path)
    assert not path.exists()


def test_degrades_gracefully_when_nse_fetch_is_blocked(tmp_path):
    """nselib calls are blocked in every test (conftest.py's autouse
    fixture, simulating the real anti-bot fragility) — the auto-populate
    attempt itself must complete without raising, per the acceptance
    criterion ("the auto-fetch attempt itself is the thing being tested,
    with a stubbed NSE response")."""
    cfg = load_config(overrides={"providers": {"nse": {"enabled": True}}})
    path = tmp_path / "earnings.csv"
    _auto_populate_earnings_calendar(cfg, path=path)  # must not raise
    assert path.exists()  # NSEProvider degrades to None -> still writes (empty) file


def test_merges_with_existing_manual_file(tmp_path, monkeypatch):
    """A stubbed NSE response merges with an existing manual entry."""
    path = tmp_path / "earnings.csv"
    path.write_text("symbol,date\nINFY,2026-11-01\n")

    import pandas as pd

    import nselib.capital_market as cm

    df = pd.DataFrame(
        [{"symbol": "TCS", "purpose": "Financial Results", "date": "09-Oct-2026"}]
    )
    monkeypatch.setattr(cm, "event_calendar_for_equity", lambda **kw: df, raising=False)

    cfg = load_config(
        overrides={"providers": {"nse": {"enabled": True}}, "data": {"cache_dir": str(tmp_path / ".cache")}}
    )
    _auto_populate_earnings_calendar(cfg, path=path)

    from screener.earnings import load_earnings

    merged = load_earnings(path)
    assert merged["INFY"] == ["2026-11-01"]
    assert merged["TCS"] == ["2026-10-09"]
