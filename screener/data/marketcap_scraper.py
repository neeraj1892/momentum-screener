"""Market cap in crore from screener.in company pages.

The micro-cap engine's `classify_cap_tier` needs a real market cap to demote
oversized Nifty-Microcap-250 members below the Rs 1000 Cr micro ceiling. Its
only prior source — yfinance's `info['marketCap']` — is frequently None, so
the tier fell back to raw index membership and the index's small-caps leaked
through as "micro". This adds a reliable second source.

Same source, discipline, and on-disk cache as `shareholding_scraper.py`
(browser UA, ~12h HTML cache, polite delay, personal-use ToS, never fatal):
it reuses that module's cached `_fetch_html`, so a page already fetched for
shareholding is not re-fetched here. The company page's top-ratios block
carries "Market Cap ₹ N Cr." — parsed to a float in crore.
"""

from __future__ import annotations

import argparse
import sys

from bs4 import BeautifulSoup

from .shareholding_scraper import _fetch_html


def parse_market_cap(html: str) -> float | None:
    """Rs-crore market cap from a screener company page, or None if absent.
    Pure — no I/O — so it is unit-testable offline. Reads the top-ratios
    "Market Cap" row (`<span class="name">Market Cap</span>` followed by a
    `<span class="number">17,88,189</span> Cr.`), stripping the Indian-format
    commas."""
    soup = BeautifulSoup(html, "html.parser")
    for name_span in soup.find_all("span", class_="name"):
        if name_span.get_text(strip=True) != "Market Cap":
            continue
        num = name_span.find_next("span", class_="number")
        if num is None:
            return None
        raw = num.get_text(strip=True).replace(",", "")
        try:
            val = float(raw)
        except ValueError:
            return None
        return val if val == val else None
    return None


def get_market_cap_crore(symbol: str) -> float | None:
    """Cached market cap in Rs crore for an NSE symbol, or None on any fetch
    or parse failure (caller falls back to yfinance — never fatal). Shares
    `shareholding_scraper`'s on-disk HTML cache."""
    html = _fetch_html(symbol)
    if html is None:
        return None
    return parse_market_cap(html)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Print screener.in market cap (Rs Cr)")
    ap.add_argument("symbols", nargs="+", help="NSE symbols, e.g. RELIANCE TCS")
    args = ap.parse_args(argv)
    ok = 0
    for sym in args.symbols:
        mc = get_market_cap_crore(sym)
        if mc is None:
            print(f"{sym.upper()}: unavailable", file=sys.stderr)
        else:
            print(f"{sym.upper()}: Rs {mc:,.0f} Cr")
            ok += 1
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
