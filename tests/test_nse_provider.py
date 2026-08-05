"""Plan 11 step 33: NSE earnings-calendar fetch — degrade-gracefully,
column-name-defensive parsing, purpose filtering, and date-format handling.
Stubs nselib's `event_calendar_for_equity` rather than hitting the network
(same convention as the existing delivery/FII-DII fragility class)."""

import pandas as pd
import pytest

from screener.data.nse_provider import NSEProvider


def test_get_earnings_calendar_filters_to_results_and_parses_dates(tmp_path, monkeypatch):
    df = pd.DataFrame(
        [
            {"symbol": "RELIANCE", "purpose": "Financial Results", "date": "17-Oct-2026"},
            {"symbol": "TCS", "purpose": "Board Meeting", "date": "09-Oct-2026"},
            {"symbol": "INFY", "purpose": "Financial Results", "date": "12-10-2026"},
        ]
    )
    import nselib.capital_market as cm

    monkeypatch.setattr(cm, "event_calendar_for_equity", lambda **kw: df, raising=False)
    p = NSEProvider(cache_dir=tmp_path)
    out = p.get_earnings_calendar()
    assert {"symbol": "RELIANCE", "date": "2026-10-17"} in out
    assert {"symbol": "INFY", "date": "2026-10-12"} in out
    # "Board Meeting" (not a results purpose) is filtered out
    assert not any(r["symbol"] == "TCS" for r in out)


def test_get_earnings_calendar_degrades_gracefully_on_exception(tmp_path, monkeypatch):
    import nselib.capital_market as cm

    def _boom(**kw):
        raise RuntimeError("nse anti-bot block")

    monkeypatch.setattr(cm, "event_calendar_for_equity", _boom, raising=False)
    p = NSEProvider(cache_dir=tmp_path)
    assert p.get_earnings_calendar() is None


def test_get_earnings_calendar_none_on_empty_dataframe(tmp_path, monkeypatch):
    import nselib.capital_market as cm

    monkeypatch.setattr(
        cm, "event_calendar_for_equity", lambda **kw: pd.DataFrame(), raising=False
    )
    p = NSEProvider(cache_dir=tmp_path)
    assert p.get_earnings_calendar() is None


def _delivery_df(pcts: list[float]) -> pd.DataFrame:
    dates = pd.bdate_range(end="2026-08-01", periods=len(pcts))
    return pd.DataFrame(
        {
            "Date": [d.strftime("%d-%b-%Y") for d in dates],
            "%DlyQttoTradedQty": pcts,
            "TradedQty": ["1,000"] * len(pcts),
            "DeliverableQty": ["500"] * len(pcts),
        }
    )


def test_get_delivery_data_reports_rising_trend(tmp_path, monkeypatch):
    """Plan 11 step 34: delivery % now carries a 5d/20d trend, not just
    the single latest day's reading."""
    import nselib.capital_market as cm

    pcts = [30.0] * 15 + [60.0] * 5  # rising: last 5 sessions much higher
    monkeypatch.setattr(
        cm, "deliverable_position_data", lambda **kw: _delivery_df(pcts), raising=False
    )
    p = NSEProvider(cache_dir=tmp_path)
    out = p.get_delivery_data("RELIANCE")
    assert out["trend"] == "rising"
    assert out["avg_5d_pct"] > out["avg_20d_pct"]
    assert out["pct"] == 60.0  # latest single-day reading still present


def test_get_delivery_data_reports_falling_trend(tmp_path, monkeypatch):
    import nselib.capital_market as cm

    pcts = [60.0] * 15 + [30.0] * 5
    monkeypatch.setattr(
        cm, "deliverable_position_data", lambda **kw: _delivery_df(pcts), raising=False
    )
    p = NSEProvider(cache_dir=tmp_path)
    out = p.get_delivery_data("RELIANCE")
    assert out["trend"] == "falling"


def test_get_delivery_data_flat_when_stable(tmp_path, monkeypatch):
    import nselib.capital_market as cm

    monkeypatch.setattr(
        cm, "deliverable_position_data", lambda **kw: _delivery_df([45.0] * 20), raising=False
    )
    p = NSEProvider(cache_dir=tmp_path)
    out = p.get_delivery_data("RELIANCE")
    assert out["trend"] == "flat"


def test_get_earnings_calendar_caches_across_calls(tmp_path, monkeypatch):
    df = pd.DataFrame(
        [{"symbol": "RELIANCE", "purpose": "Financial Results", "date": "17-Oct-2026"}]
    )
    calls = {"n": 0}
    import nselib.capital_market as cm

    def _fetch(**kw):
        calls["n"] += 1
        return df

    monkeypatch.setattr(cm, "event_calendar_for_equity", _fetch, raising=False)
    p = NSEProvider(cache_dir=tmp_path)
    p.get_earnings_calendar()
    p.get_earnings_calendar()
    assert calls["n"] == 1  # second call served from cache
