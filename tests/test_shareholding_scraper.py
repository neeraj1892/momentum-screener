"""Offline parser tests for the screener.in shareholding scraper — no network.
The live fetch is exercised separately by running the module; these lock the
HTML-parsing and pledge-honesty behaviour that a screener markup change would
break."""

from screener.data.shareholding_scraper import (
    _quarter_to_iso,
    parse_shareholding,
)

# Minimal screener-shaped shareholding table: promoter row present, a pledge
# sub-row present, quarter columns with the latest last.
_HTML_WITH_PLEDGE = """
<section id="shareholding"><table>
<tr><th></th><th>Mar 2026</th><th>Jun 2026</th></tr>
<tr><td class="text">Promoters <button>+</button></td><td>45.00%</td><td>44.50%</td></tr>
<tr><td class="text">Pledged percentage</td><td>30.00%</td><td>35.00%</td></tr>
<tr><td class="text">FIIs <button>+</button></td><td>10.00%</td><td>11.00%</td></tr>
<tr><td class="text">Public <button>+</button></td><td>45.00%</td><td>44.50%</td></tr>
</table></section>
"""

# The common case: no pledge row in the static page (screener hides it behind
# the AJAX "Promoters +" expand). pledged_pct MUST come back None, never 0.
_HTML_NO_PLEDGE = """
<table>
<tr><th></th><th>Sep 2025</th><th>Dec 2025</th></tr>
<tr><td>Promoters +</td><td>50.10%</td><td>50.00%</td></tr>
<tr><td>FIIs +</td><td>19.00%</td><td>19.09%</td></tr>
</table>
"""


def test_parses_promoter_and_pledge_latest_quarter():
    out = parse_shareholding(_HTML_WITH_PLEDGE)
    assert out == {"promoter_pct": 44.50, "pledged_pct": 35.00, "as_of": "2026-06-30"}


def test_pledge_absent_is_none_never_zero():
    out = parse_shareholding(_HTML_NO_PLEDGE)
    assert out["promoter_pct"] == 50.00
    assert out["pledged_pct"] is None  # the honesty invariant: unknown != 0
    assert out["as_of"] == "2025-12-31"


def test_no_promoter_row_returns_none():
    assert (
        parse_shareholding("<table><tr><td>FIIs</td><td>1%</td></tr></table>") is None
    )


def test_quarter_to_iso():
    assert _quarter_to_iso("Jun 2026") == "2026-06-30"
    assert _quarter_to_iso("Mar 2015") == "2015-03-31"
    assert _quarter_to_iso("garbage") is None
