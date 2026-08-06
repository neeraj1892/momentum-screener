"""Offline parser tests for the screener.in shareholding scraper — no network.
The live fetch is exercised by running the module; these lock the HTML-parsing,
the pledge-from-analysis-sentence extraction, the FII+DII institutional trend,
and the ROCE-trend derivation that a screener markup change would break."""

from screener.data.shareholding_scraper import (
    _trend,
    parse_shareholding,
    _quarter_to_iso,
)

# A screener-shaped page: shareholding table (promoter/FII/DII, latest col
# last), a Ratios table with a ROCE % row, and the pledge analysis sentence.
_PAGE = """
<section id="shareholding"><table>
<tr><th></th><th>Mar 2026</th><th>Jun 2026</th></tr>
<tr><td class="text">Promoters <button>+</button></td><td>45.00%</td><td>44.50%</td></tr>
<tr><td class="text">FIIs <button>+</button></td><td>10.00%</td><td>12.00%</td></tr>
<tr><td class="text">DIIs <button>+</button></td><td>8.00%</td><td>9.00%</td></tr>
<tr><td class="text">Public <button>+</button></td><td>37.00%</td><td>34.50%</td></tr>
</table></section>
<section id="ratios"><table>
<tr><th></th><th>Mar 2023</th><th>Mar 2024</th><th>Mar 2025</th><th>Mar 2026</th></tr>
<tr><td>ROCE %</td><td>8%</td><td>10%</td><td>12%</td><td>15%</td></tr>
</table></section>
<p>Promoters have pledged 73.0% of their holding.</p>
"""

# Common case: parsed page, no pledge sentence -> 0.0 (screener surfaces any
# material pledge; absence means none), NOT None.
_PAGE_NO_PLEDGE = """
<table>
<tr><th></th><th>Sep 2025</th><th>Dec 2025</th></tr>
<tr><td>Promoters +</td><td>50.10%</td><td>50.00%</td></tr>
<tr><td>FIIs +</td><td>19.00%</td><td>18.00%</td></tr>
<tr><td>DIIs +</td><td>20.00%</td><td>20.50%</td></tr>
</table>
"""


def test_parses_all_fields():
    out = parse_shareholding(_PAGE)
    assert out["promoter_pct"] == 44.50
    assert out["pledged_pct"] == 73.0  # from the analysis sentence
    assert out["as_of"] == "2026-06-30"
    assert out["inst_pct"] == 21.00  # FII 12 + DII 9, latest quarter
    assert out["inst_pct_prev"] == 18.00  # FII 10 + DII 8, prior quarter
    assert out["roce_trend"] == "rising"  # 8 -> 15


def test_pledge_absent_is_zero_on_parsed_page():
    out = parse_shareholding(_PAGE_NO_PLEDGE)
    assert out["promoter_pct"] == 50.00
    assert out["pledged_pct"] == 0.0  # parsed page, no sentence -> no material pledge
    # FII 18 + DII 20.5 = 38.5 latest vs 39.0 prior -> not rising
    assert out["inst_pct"] == 38.5
    assert out["inst_pct_prev"] == 39.0
    assert out["roce_trend"] is None  # no ratios table


def test_no_promoter_row_returns_none():
    assert (
        parse_shareholding("<table><tr><td>FIIs</td><td>1%</td></tr></table>") is None
    )


def test_trend_deadband_and_direction():
    assert _trend([8.0, 10.0, 12.0, 15.0]) == "rising"
    assert _trend([15.0, 12.0, 10.0, 8.0]) == "falling"
    assert _trend([10.0, 10.5, 10.2, 10.4]) == "flat"  # within 1.0 deadband
    assert _trend([10.0]) is None  # too few points


def test_quarter_to_iso():
    assert _quarter_to_iso("Jun 2026") == "2026-06-30"
    assert _quarter_to_iso("Mar 2015") == "2015-03-31"
    assert _quarter_to_iso("garbage") is None
