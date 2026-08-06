# Documentation Map: Indian Market Data APIs (free / OSS)

## Scope summary
- **Vendor:** Multiple (NSE India, BSE India, niftyindices.com) via open-source Python wrappers
- **Product:** Freely-available Indian equity market data interfaces
- **Documentation title:** nselib / jugaad-data / nsepython / bsedata package docs
- **Source root:** https://pypi.org/project/nselib/ (primary machine-adjacent reference)
- **Default version:** n/a (multi-library)
- **Documentation version mapped:** nselib 2.5.1, bsedata 0.6.0, jugaad-data (latest docs), nsepython (latest docs)
- **Source version / release:** nselib 2.5.1 (uploaded 2026-05-01); bsedata 0.6.0 (uploaded 2024-03-14)
- **Docs platform:** PyPI README (custom) + GitHub + author docs sites (custom)
- **Mapped on:** 2026-08-06
- **Crawl timestamp:** 2026-08-06T12:23:00Z
- **Sections mapped:** 5 sources (nselib, jugaad-data, nsepython, bsedata, screener.in)
- **Pages fetched:** 7
- **Pages skipped:** 2
- **Mapping depth:** 2
- **Machine-readable sources used:** none (no OpenAPI/GraphQL exists for any target)
- **Batch:** single-pass

> **Why libraries, not "the NSE/BSE API":** NSE India, BSE India, and screener.in publish **no official REST API and no API documentation.** NSE/BSE expose undocumented JSON endpoints on their own sites; the only *documented* freely-available interfaces are the open-source Python wrappers below. Each entry's `Source authority` is the package's own README/docs. Data ultimately originates from NSE/BSE/niftyindices public pages and is subject to change or bot-blocking without notice.

## Top-level structure
Preserves each library's own section order.
- **nselib** — Broadest coverage: capital market (incl. delivery), cash market (FPI/AMFI), derivatives, indices, corporate filings, market activity, utilities — https://pypi.org/project/nselib/
- **jugaad-data** — NSE live + historical stock data and **niftyindices.com historical index OHLC / PE / TRI** — https://marketsetup.in/documentation/jugaad-data/
- **nsepython** — Unofficial NSEIndia API wrapper: live quotes, delivery details, option chains, F&O — https://unofficed.com/nse-python/
- **bsedata** — BSE data package (quote/company) — https://pypi.org/project/bsedata/

## Common Tasks
Mapped directly to the fields this project needs (see `screener/microcap/engine.py` gaps).
- **Delivery % + trend** (`delivery_pct_trend`) — nselib `capital_market.deliverable_position_data()` / `price_volume_and_deliverable_position_data()` / `bhav_copy_with_delivery()`
- **Micro-cap index OHLC for RS** (`index_rs_*`) — jugaad-data `nse.index_raw("NIFTY MICROCAP 250", from, to)`; or nselib `capital_market.index_data(index=..., from_date, to_date)`. Discover exact index name via jugaad-data `index_name_list('Broad Market Indices','Historical Index Data')`
- **Fundamentals / financial results** (partial for `roce_trend`, `ocf_pat_ratio`) — nselib `capital_market.financial_results_for_equity(period, fin_period='Quarterly'|'Annual', fo_sec)`; `pe_ratio(trade_date)`
- **Universe / constituents** — nselib `capital_market.niftysmallcap250_equity_list()`, `indices.constituent_stock_list(index_category, index_name)`
- **FII / DII flows** — nselib `capital_market.fii_dii_trading_activity()`; `cash_market.nsdl_fpi_investment_activity(trade_date)`
- **Corporate actions / event calendar** — nselib `capital_market.corporate_actions_for_equity()`, `event_calendar_for_equity()`
- **Bulk / block deals, short selling** — nselib `capital_market.bulk_deal_data()`, `block_deals_data()`, `short_selling_data()`
- **Promoter %, pledge %, institutional trend, ROCE trend** (`promoter_pct`, `promoter_pledge_data`, `institutional_holding_rising`, `roce_trend`) — **all four implemented** by `screener/data/shareholding_scraper.py` from one server-rendered screener.in page → `shareholding.csv` (7-column superset). Pledge comes from screener's analysis sentence ("Promoters have pledged X% of their holding"), NOT the AJAX expand.
- **OCF/PAT** (`ocf_pat_ratio`) — screener Cash Flows carries CFO/OP history; currently computed live by `derived.py`, screener remains a documented fallback (not yet wired).

## Concept Index
- **Access pattern** — All libraries are Python wrappers making HTTP calls to NSE/BSE/niftyindices public endpoints; no API key. NSE endpoints require a browser-like session (cookie warm-up), handled internally by each library — canonical: https://pypi.org/project/nselib/ — referenced by: nselib, nsepython, jugaad-data
- **Date/period selection** — nselib functions accept either `from_date`/`to_date` (DD-MM-YYYY) OR a `period` shorthand (e.g. `'1W'`, `'6M'`) — canonical: https://pypi.org/project/nselib/ — referenced by: all nselib capital_market/cash_market functions
- **Rate limiting / bot-blocking** — NSE/BSE aggressively throttle non-browser traffic; fetches degrade or fail intermittently (this is the failure mode already seen in `nse_provider.py`). Not formally documented — flagged under Documentation gaps
- **Shareholding pattern** — Quarterly promoter/institutional holding + promoter pledge. Published on NSE/BSE corporate-filings pages but **wrapped by none of these libraries** — canonical: (undocumented NSE/BSE endpoints) — referenced by: Documentation gaps

## nselib

### nselib (PyPI)
- **Canonical URL:** https://pypi.org/project/nselib/
- **Type:** SDK Reference
- **Source authority:** SDK reference (PyPI README)
- **Extraction quality:** Complete
- **Version:** 2.5.1
- **Status:** Stable
- **Importance:** primary — broadest free coverage
- **Last updated:** 2026-05-01 (package upload date)
- **Fetch status:** ok
- **Summary:** "A Python library to fetch publicly available data from NSE India." Install: `pip install nselib`.
- **Keywords:** delivery, bhavcopy, bulk deals, financial results, index data, FII/DII, constituents
- **Primary concepts:** capital_market, cash_market, derivatives, indices modules
- **Code examples:** Python
- **Navigation:**
  - Sidebar group: API Reference → Capital Market / Cash Market / Indices
- **Relationships:**
  - Parent: none stated
  - See also: NSE India (data source), jugaad-data (overlapping historical data)
  - Related: none stated
- **Key items:** see API Reference → nselib groups below

### nselib feature areas
- **Canonical URL:** https://pypi.org/project/nselib/#features
- **Type:** Concept
- **Source authority:** SDK reference (PyPI README)
- **Extraction quality:** Complete
- **Version:** 2.5.1
- **Status:** Stable
- **Importance:** not stated
- **Last updated:** 2026-05-01
- **Fetch status:** ok
- **Summary (verbatim feature list):** Capital Market (price volume, deliverable positions, bhav copies, bulk/block deals, short selling, VaR margins, PE ratios, 52-week highs/lows); Cash Market (NSDL FPI investment & derivative activity, AMFI monthly reports); Derivatives (F&O price volume, bhav copies, participant-wise OI & volume, live option chains, FII statistics, ban period securities); Indices (constituent lists, live index performances across Broad Market/Sectoral/Thematic/Strategy); Debt (securities available for trading); Corporate Filings (financial results, corporate actions, event calendars); Market Activity (top gainers/losers, most active, total traded stocks, FII/DII activity); Utilities (trading holiday calendar, India VIX).
- **Code examples:** none (feature list)
- **Relationships:**
  - Parent: nselib (PyPI)
  - Children: Capital Market group, Cash Market group, Indices group (API Reference)

## jugaad-data

### Jugaad Data
- **Canonical URL:** https://marketsetup.in/documentation/jugaad-data/
- **Type:** SDK Reference
- **Source authority:** SDK reference (author docs site)
- **Extraction quality:** Partial
- **Version:** latest (not versioned on page)
- **Status:** Stable
- **Importance:** primary for historical index data
- **Last updated:** not stated
- **Fetch status:** ok
- **Summary (verbatim):** "`jugaad-data` is a library to fetch live as well as historical stock data."
- **Primary concepts:** NSE historical stock data, niftyindices.com historical index data
- **Code examples:** Python
- **Navigation:**
  - Breadcrumbs: Marketsetup > Documentation > Jugaad Data
  - Alternate paths: GitHub https://github.com/jugaad-py/jugaad-data
- **Relationships:**
  - See also: nselib (overlapping data), niftyindices.com (index source)
  - Related: Jugaad Trader (broker automation, sibling library) — https://marketsetup.in/documentation/jugaad-trader/
- **Key items:** `index_raw`, `index_pe_raw`, `index_tri_raw`, `index_type_list`, `index_subtype_list`, `index_name_list` (from `jugaad_data.nse`); live + historical stock data (functions on GitHub README, not fully extracted this pass)

### jugaad-data (GitHub)
- **Canonical URL:** https://github.com/jugaad-py/jugaad-data
- **Type:** SDK Reference
- **Source authority:** SDK reference (GitHub README)
- **Extraction quality:** Partial
- **Version:** latest
- **Status:** Stable
- **Importance:** not stated
- **Last updated:** not stated
- **Fetch status:** ok
- **Summary:** "Download live and historical data for Indian stock market."
- **Code examples:** Python (historical index example extracted verbatim — see API Reference)
- **Relationships:**
  - Parent: Jugaad Data docs
  - See also: niftyindices.com

## nsepython

### NSEPython — Python Wrapper for NSE Market Data
- **Canonical URL:** https://unofficed.com/nse-python/
- **Type:** SDK Reference
- **Source authority:** SDK reference (author docs site)
- **Extraction quality:** Partial
- **Version:** latest
- **Status:** Stable
- **Importance:** quote / option-chain focused
- **Last updated:** not stated
- **Fetch status:** ok
- **Summary (verbatim):** "NSEPython is a comprehensive Python library designed to facilitate easy access ..." to data from the NSE website. Described on GitHub as "The Unofficial Python Wrapper for NSEIndia API."
- **Primary concepts:** live quotes, delivery details, option chain, F&O
- **Code examples:** Python
- **Navigation:**
  - Alternate paths: GitHub https://github.com/aeron7/nsepython ; sub-docs https://unofficed.com/nse-python/documentation/basic/
- **Relationships:**
  - See also: nselib (overlapping NSE data)
- **Key items (Basic Functions, verbatim list):** Logger Function, Getting the FNO List, Running Status, Getting Option Chain Data, OI Chain Builder Function, Getting live Quotes API, Stocks API, Derivatives API, Quote API, **Quote API Delivery Details**, Quote LTP API, Quote Meta API (`nse_quote_meta`), Expiry List Function

## bsedata

### bsedata (PyPI)
- **Canonical URL:** https://pypi.org/project/bsedata/
- **Type:** SDK Reference
- **Source authority:** SDK reference (PyPI README)
- **Extraction quality:** Partial (function reference not surfaced in fetched README chunk)
- **Version:** 0.6.0
- **Status:** Stable
- **Importance:** BSE-side quote/company data
- **Last updated:** 2024-03-14 (package upload date)
- **Fetch status:** partial
- **Summary (verbatim):** "A package for fetching data from BSE." Install: `pip install bsedata`.
- **Code examples:** not extracted
- **Navigation:**
  - Alternate paths: docs https://bsedata.readthedocs.io/ (fetch failed — HTTP 429)
- **Relationships:**
  - See also: BSE India (data source)
- **Key items:** Not documented in fetched content — README function table did not index; readthedocs rate-limited. Deferred (see Not mapped).

## screener.in

### Reliance Industries Ltd — company page (representative)
- **Canonical URL:** https://www.screener.in/company/RELIANCE/
- **Type:** Reference (HTML data page — no formal API)
- **Source authority:** API reference (HTML) — server-rendered, no login, no JS
- **Extraction quality:** Complete (for the tables below)
- **Version:** n/a
- **Status:** Stable
- **Importance:** richest single free source — covers 4 of this project's gaps in one fetch
- **Last updated:** page shows latest quarter (Jun 2026 at crawl)
- **Fetch status:** ok
- **Summary:** Per-company page with Shareholding Pattern, Ratios (incl. ROCE %), Cash Flows (incl. CFO and CFO/OP), Profit & Loss, Balance Sheet, Quarters, Peers.
- **Access note:** screener.in ToS restricts automated access; returns 403 to the default python-requests UA (a browser UA works). No auth needed for these tables. Symbol in URL = NSE symbol (e.g. `/company/IDEA/`).
- **Code examples:** none (data page)
- **Relationships:**
  - See also: BSE/NSE (screener links out to both per company)
  - Related: `screener/data/shareholding_scraper.py` (this repo's consumer)
- **Key items (tables, each with multi-year history):**
  - **Shareholding Pattern** (quarterly + yearly): rows `Promoters`, `FIIs`, `DIIs`, `Government`, `Public`, `No. of Shareholders`. Promoter-pledge % is NOT in this table — it appears in the page's analysis text ("Promoters have pledged X% of their holding"), and the per-holder promoter breakdown is at `/api/3/{companyId}/investors/promoters/quarterly/` (JSON).
  - **Ratios**: `ROCE %` per year (e.g. Mar 2015 → Mar 2026), Debtor/Inventory/Payable days, Cash Conversion Cycle, Working Capital Days.
  - **Cash Flows**: `Cash from Operating Activity`, Investing, Financing, `Net Cash Flow`, `Free Cash Flow`, `CFO/OP` % (OCF-to-operating-profit, directly printed).
  - Top summary: Market Cap, Current Price, Stock P/E, Book Value, Dividend Yield, ROCE, ROE, Face Value.

## API Reference

### Resource: nselib.capital_market (module)
- **Functions in group:** `price_volume_and_deliverable_position_data()`, `price_volume_data()`, `deliverable_position_data()`, `bulk_deal_data()`, `block_deals_data()`, `short_selling_data()`, `bhav_copy_with_delivery()`, `bhav_copy_equities()`, `bhav_copy_sme()`, `equity_list()`, `fno_equity_list()`, `fno_index_list()`, `nifty50_equity_list()`, `niftynext50_equity_list()`, `niftymidcap150_equity_list()`, `niftysmallcap250_equity_list()`, `india_vix_data()`, `index_data()`, `market_watch_all_indices()`, `daily_volatility()`, `fii_dii_trading_activity()`, `var_begin_day()`, `var_1st_intra_day()`, `var_2nd_intra_day()`, `var_3rd_intra_day()`, `var_4th_intra_day()`, `var_end_of_day()`, `sme_bhav_copy()`, `sme_band_complete()`, `week_52_high_low_report()`, `financial_results_for_equity()`, `corporate_bond_trade_report()`, `pe_ratio()`, `corporate_actions_for_equity()`, `event_calendar_for_equity()`, `top_gainers_or_losers()`, `most_active_equities()`, `total_traded_stocks()`, `category_turnover_cash()`, `business_growth_cm_segment()`
- **Source:** https://pypi.org/project/nselib/#capital-market
- **Import:** `from nselib import capital_market`

### deliverable_position_data / price_volume_and_deliverable_position_data
- **`deliverable_position_data(symbol, from_date/to_date | period)`** — Delivery position data. `price_volume_and_deliverable_position_data(...)` returns OHLCV + delivery together.
- **Authentication:** None (public NSE data)
- **Headers:** Not documented (handled internally)
- **Request body:** params — `symbol`, `from_date`/`to_date` (DD-MM-YYYY) or `period`
- **Response:** DataFrame — Not documented at field level (delivery quantity / %DlyQttoTradedQty per NSE bhavcopy schema)
- **Error codes:** Not documented
- **Pagination:** n/a
- **Rate limits:** Not documented (NSE throttles — see Concept Index)
- **SDK equivalents:** nsepython "Quote API Delivery Details"; jugaad-data bhavcopy (delivery)
- **Related endpoints:** `bhav_copy_with_delivery(trade_date)`
- **Code examples:** Python
- **Sample request:** `capital_market.bhav_copy_with_delivery(trade_date='20-06-2024')`
- **Source:** https://pypi.org/project/nselib/#capital-market

### financial_results_for_equity
- **`financial_results_for_equity(from_date/to_date | period, fin_period, fo_sec)`** — Quarterly/annual financial results (raw filings).
- **Authentication:** None
- **Request body:** `period` (e.g. `'6M'`), `fin_period` (`'Quarterly'`/`'Annual'`), `fo_sec` (bool)
- **Response:** DataFrame — Not documented at field level. NOTE: returns filed financial-results rows, **not computed ROCE/OCF-PAT ratios** — those must be derived downstream.
- **Rate limits:** Not documented
- **Related endpoints:** `pe_ratio(trade_date)`, `corporate_actions_for_equity()`
- **Code examples:** Python
- **Sample request:** `capital_market.financial_results_for_equity(period='6M', fo_sec=True, fin_period='Quarterly')`
- **Source:** https://pypi.org/project/nselib/#capital-market

### index_data (nselib)
- **`index_data(index, from_date/to_date | period)`** — Historical index OHLC data.
- **Sample request:** `capital_market.index_data(index='NIFTY 50', from_date='01-01-2024', to_date='31-03-2024')`
- **Related endpoints:** `market_watch_all_indices()`, jugaad-data `index_raw()`
- **Source:** https://pypi.org/project/nselib/#capital-market

### fii_dii_trading_activity
- **`fii_dii_trading_activity()`** — FII/DII buy-sell activity. No params.
- **SDK equivalents:** nselib `cash_market.nsdl_fpi_investment_activity(trade_date)`
- **Source:** https://pypi.org/project/nselib/#capital-market

### Resource: nselib.cash_market (module)
- **Functions in group:** `nsdl_fpi_investment_activity(trade_date)`, `nsdl_fpi_latest_investment_activity()`, `nsdl_fpi_derivative_activity(trade_date)`, `nsdl_fpi_latest_derivative_activity()`, `amfi_monthly_report_links()`, `amfi_monthly_data(report_month, file_type_priority)`, `amfi_monthly_historical_data(from_month, to_month, file_type_priority)`
- **Source:** https://pypi.org/project/nselib/#cash-market
- **Import:** `from nselib import cash_market`

### Resource: nselib.indices (module)
- **Functions in group:** `index_list(index_category)`, `constituent_stock_list(index_category, index_name)`, `live_index_performances()`
- **Index categories:** `BroadMarketIndices`, `SectoralIndices`, `ThematicIndices`, `StrategyIndices`
- **Sample request:** `indices.constituent_stock_list(index_category='BroadMarketIndices', index_name='Nifty 50')`
- **Source:** https://pypi.org/project/nselib/#indices
- **Import:** `from nselib import indices`

### Resource: jugaad_data.nse — historical index (niftyindices.com)
- **Functions in group:** `index_raw(name, from, to)`, `index_pe_raw(name, from, to)`, `index_tri_raw(name, short_code, from, to)`, `index_type_list()`, `index_subtype_list(type, group)`, `index_name_list(subtype, group)`
- **`index_group` options:** `'Historical Index Data'`, `'Total returns Index Values '`, `'P/E, P/B & Div.Yield values'`
- **Sample request (verbatim):**
```python
from datetime import date
from jugaad_data.nse import (index_raw, index_pe_raw, index_tri_raw,
                             index_type_list, index_subtype_list, index_name_list)
data = index_raw("NIFTY 50", date(2026, 1, 1), date(2026, 7, 31))     # OHLC
pe_data = index_pe_raw("NIFTY 50", date(2026, 1, 1), date(2026, 7, 31))  # P/E, P/B, Div Yield
index_name_list('Broad Market Indices', 'Historical Index Data')      # discover names
```
- **Response:** index OHLC / PE-PB-DivYield / TRI rows — Not documented at field level
- **Rate limits:** Not documented (niftyindices.com source)
- **Related endpoints:** nselib `capital_market.index_data()`
- **Source:** https://github.com/jugaad-py/jugaad-data

### Resource: nsepython — basic functions
- **Functions/areas (verbatim doc labels):** Getting live Quotes API, Stocks API, Derivatives API, Quote API, Quote API Delivery Details, Quote LTP API, Quote Meta API (`nse_quote_meta`), Getting Option Chain Data, OI Chain Builder Function, Getting the FNO List, Expiry List Function, Running Status, Logger Function
- **Detail:** function signatures on sub-page https://unofficed.com/nse-python/documentation/basic/ — not deep-extracted this pass
- **Source:** https://unofficed.com/nse-python/

## Cross-references
- nselib `deliverable_position_data` ↔ nsepython "Quote API Delivery Details" — alternative (same NSE delivery data, two wrappers)
- nselib `index_data` ↔ jugaad-data `index_raw` — alternative (index OHLC; jugaad-data adds PE/PB/TRI + name discovery)
- nselib `fii_dii_trading_activity` ↔ nselib `cash_market.nsdl_fpi_investment_activity` — related (two FPI/FII views)
- nselib `niftysmallcap250_equity_list` ↔ `indices.constituent_stock_list` — alternative (constituent retrieval)

## Documentation gaps
- **Shareholding pattern via libraries — NOT wrapped by any mapped library** (nselib/jugaad-data/nsepython/bsedata). Filled instead from **screener.in** by `screener/data/shareholding_scraper.py` → `shareholding.csv` (promoter %, pledge %, FII+DII latest/prior, ROCE trend).
- **Promoter pledge % — RESOLVED.** Not behind AJAX after all: screener states it in its analysis text ("Promoters have pledged X% of their holding"), a % of promoter holding — exactly what `pledge_veto` needs. Confirmed live (JPPOWER 73%, GMRP&UI 60%). Absence on a parsed page ⇒ no material pledge (`0.0`), safe because the veto only fires ≥20%.
- **Multi-year ROCE trend — RESOLVED** via screener Ratios `ROCE %`; wired into microcap `capital` lens (`engine.py` `roce_trend`).
- **OCF/PAT via screener (Cash Flows `CFO/OP`)** — still a documented fallback; `derived.py` computes it live today, screener wiring deferred.
- **bsedata function reference not captured** — PyPI README function table did not index; https://bsedata.readthedocs.io/ returned **HTTP 429** (rate-limited). Deferred.
- **jugaad-data NSE stock-level functions** (e.g. bhavcopy/stock history helpers) not deep-extracted — https://marketsetup.in/documentation/jugaad-data/nse/ returned **HTTP 404**; functions exist on GitHub README (not fully extracted).
- **NSE/BSE rate limiting & required session/cookie handling** — behavior known and load-bearing (matches this project's `nse_provider.py` failures) but not formally documented on any page.
- **screener.in** — no official API or API documentation exists; data access would require HTML scraping (ToS-restricted). Not fetched this pass.

## Not mapped
- **bsedata full function reference** — deferred: readthedocs HTTP 429 + README table not indexed. Retry https://bsedata.readthedocs.io/ or GitHub next batch.
- **jugaad-data /nse stock functions page** — broken link (HTTP 404) at https://marketsetup.in/documentation/jugaad-data/nse/; retry via GitHub README.
- **NSE India official portal (nseindia.com)** — no API documentation; JS-rendered + bot-blocked. Endpoints only accessible via the wrappers above.
- **BSE India official portal (bseindia.com)** — same as NSE; no documented API.
- **screener.in `/api/3/{companyId}/investors/{classification}/{period}/`** — the promoter-breakdown JSON endpoint (individual holders) was mapped but not consumed; pledge came from the static analysis text instead, so this endpoint is unused.
- **nselib derivatives / debt / utilities modules** — out of scope for this project's data needs (options/OI/debt); feature-listed above, not function-expanded.

## Notes
- **Best fit for this project's gaps:** delivery (`nselib.deliverable_position_data`), micro-cap index RS (`jugaad_data.nse.index_raw` — confirm exact name via `index_name_list`), FII/DII, and constituents are all directly available and free. The **only** field with no free documented API is shareholding/pledge → keep the manual `shareholding.csv` path or build an NSE/BSE corporate-filings scraper (undocumented endpoints).
- nselib is the most actively maintained (2026-05 upload) and broadest; prefer it as the primary wrapper.
- All sources hit NSE/BSE/niftyindices public pages with no API key but are subject to throttling/blocking — design for graceful degradation (as `nse_provider.py` already does).

## Validation checklist
- [x] No duplicate canonical URLs
- [x] No duplicate endpoints at the same version
- [x] Every page has URL and Fetch status
- [x] Every relationship resolves to a mapped page or was dropped
- [x] Counters reconcile (7 fetched + 2 skipped = 9 attempted; NSE/BSE portals listed under Not mapped as never-fetched with reason)
- [x] Every skip has a reason
