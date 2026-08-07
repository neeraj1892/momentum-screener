"""Offline parser tests for the screener.in market-cap scraper — no network.
Locks the top-ratios "Market Cap" parse (Indian-format commas, the ₹/Cr.
wrapper) that a screener markup change would break."""

from screener.data.marketcap_scraper import parse_market_cap

# Shape of screener's top-ratios "Market Cap" row (see a real page).
_PAGE = """
<ul id="top-ratios">
  <li class="flex flex-space-between">
    <span class="name">Market Cap</span>
    <span class="nowrap value">
      ₹
      <span class="number">17,88,189</span>
      Cr.
    </span>
  </li>
  <li class="flex flex-space-between">
    <span class="name">Current Price</span>
    <span class="nowrap value">₹ <span class="number">1,320</span></span>
  </li>
</ul>
"""


def test_parses_market_cap_with_indian_commas():
    assert parse_market_cap(_PAGE) == 1788189.0


def test_small_cap_value():
    html = '<span class="name">Market Cap</span><span class="value">₹ <span class="number">842</span> Cr.</span>'
    assert parse_market_cap(html) == 842.0


def test_absent_market_cap_returns_none():
    assert parse_market_cap("<span class='name'>Current Price</span>") is None
