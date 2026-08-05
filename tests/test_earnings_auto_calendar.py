"""Plan 11 step 33: NSE earnings-calendar auto-population, merged with
(never replacing) any manually-maintained earnings.csv."""

from screener.earnings import auto_populate_earnings_csv, load_earnings


class _StubProvider:
    def __init__(self, rows=None, raise_exc=False):
        self.rows = rows
        self.raise_exc = raise_exc

    def get_earnings_calendar(self):
        if self.raise_exc:
            raise RuntimeError("nse fetch failed")
        return self.rows


def test_fresh_install_gets_populated_from_auto_fetch(tmp_path):
    """No manual earnings.csv present — the auto-fetch attempt populates
    the calendar from a stubbed NSE response."""
    path = tmp_path / "earnings.csv"
    provider = _StubProvider(
        rows=[{"symbol": "RELIANCE", "date": "2026-10-17"}, {"symbol": "TCS", "date": "2026-10-09"}]
    )
    merged = auto_populate_earnings_csv(provider, path=path)
    assert merged == {"RELIANCE": ["2026-10-17"], "TCS": ["2026-10-09"]}
    assert path.exists()
    assert load_earnings(path) == merged


def test_manual_entries_are_kept_as_override_not_replaced(tmp_path):
    path = tmp_path / "earnings.csv"
    path.write_text("symbol,date\nINFY,2026-11-01\n")
    provider = _StubProvider(rows=[{"symbol": "TCS", "date": "2026-10-09"}])
    merged = auto_populate_earnings_csv(provider, path=path)
    assert merged["INFY"] == ["2026-11-01"]  # manual entry survives
    assert merged["TCS"] == ["2026-10-09"]  # auto-fetched entry added


def test_auto_fetch_never_drops_an_existing_manual_date_for_the_same_symbol(tmp_path):
    path = tmp_path / "earnings.csv"
    path.write_text("symbol,date\nRELIANCE,2026-07-01\n")
    provider = _StubProvider(rows=[{"symbol": "RELIANCE", "date": "2026-10-17"}])
    merged = auto_populate_earnings_csv(provider, path=path)
    assert set(merged["RELIANCE"]) == {"2026-07-01", "2026-10-17"}


def test_fetch_failure_degrades_gracefully_keeps_manual_only(tmp_path):
    """A crashing NSE fetch must never raise — the manual calendar (if
    any) is kept unchanged, with a clearly-logged reason."""
    path = tmp_path / "earnings.csv"
    path.write_text("symbol,date\nWIPRO,2026-09-15\n")
    provider = _StubProvider(raise_exc=True)
    merged = auto_populate_earnings_csv(provider, path=path)
    assert merged == {"WIPRO": ["2026-09-15"]}


def test_fetch_returning_none_degrades_gracefully(tmp_path):
    path = tmp_path / "earnings.csv"
    provider = _StubProvider(rows=None)
    merged = auto_populate_earnings_csv(provider, path=path)
    assert merged == {}
    assert path.exists()  # still writes the (empty) header row, no crash
