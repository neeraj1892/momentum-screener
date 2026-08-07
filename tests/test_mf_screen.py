"""Screen-engine tests: filter/sort behavior that isn't covered by the
metric/rating unit tests. Focus on the None-sort edge that a naive key gets
wrong under reverse=True."""

from __future__ import annotations

from screener.mf import screen as s


def _rows():
    # three funds; one has no 5y SIP (too young)
    return [
        {
            "scheme_code": 1,
            "scheme_name": "A",
            "sip_5y_pct": 8.0,
            "track_record_years": 6,
            "long_label": "Steady",
        },
        {
            "scheme_code": 2,
            "scheme_name": "B",
            "sip_5y_pct": None,
            "track_record_years": 2,
            "long_label": "Neutral",
        },
        {
            "scheme_code": 3,
            "scheme_name": "C",
            "sip_5y_pct": 15.0,
            "track_record_years": 7,
            "long_label": "Strong",
        },
    ]


def test_sort_pushes_none_to_bottom_when_descending():
    out, total = s.apply_filters(_rows(), "long", {"sort": "sip_5y_pct", "limit": 10})
    assert total == 3
    # real values first, in descending order; None-valued fund last
    assert [r["scheme_code"] for r in out] == [3, 1, 2]
    assert out[-1]["sip_5y_pct"] is None


def test_min_filter_and_search():
    out, _ = s.apply_filters(_rows(), "long", {"min_sip_5y": 10})
    assert [r["scheme_code"] for r in out] == [3]  # only C clears 10%
    out2, _ = s.apply_filters(_rows(), "long", {"q": "b"})
    assert [r["scheme_code"] for r in out2] == [2]
