# Quarterly Earnings (Actuals) & Estimates for NSE — a skeptical feasibility report

**Question.** Can we obtain, for ~750 Nifty-Total-Market NSE names, (A) quarterly **actuals** and (B) quarterly **consensus estimates**, and would an earnings-surprise / earnings-momentum overlay realistically improve the repo's momentum, stage, value, swing, breakout, mean-reversion and microcap strategies?

**One-line verdict.** Actuals are cheap and mostly already in the repo; **true point-in-time consensus estimates are the binding constraint and effectively do not exist for free at NSE breadth**. The realistic build is an *actuals-only* time-series-SUE / earnings-acceleration overlay that helps stage/value/compounder screens **a little** and helps intraday/technical strategies **not at all** — and only if the point-in-time backtest harness confirms it net of costs before it gates anything.

---

## 0. What the repo already has (grounding)

Read before writing recommendations — the plumbing already exists and constrains what is worth building.

- **`screener/data/yfinance_provider.py`** — `get_fundamentals()` maps a fixed `_FUNDAMENTAL_FIELDS` dict off `yf.Ticker(...).info`: `returnOnEquity, debtToEquity, operatingCashflow, earningsGrowth (→eps_growth, yoy fraction), revenueGrowth, profitMargins, trailingPE, forwardPE, heldPercentInstitutions, trailingEps, marketCap, sector, industry, dividendYield`. Separately `get_quarterly_financials()`, `get_quarterly_balance_sheet()`, `get_quarterly_cashflow()` return `{row_label: {date: value}}` off `yf.Ticker(...).quarterly_*`. All disk-cached at `cache_ttl*4`. **Note:** `forwardPE`/`forwardEps` are the *only* estimate-derived fields present, and they are a single current snapshot with no history and no point-in-time archive.
- **`screener/fundamentals/engine.py`** — already computes YoY/QoQ from the `.quarterly_financials`-shaped dict, with an explicit `basis: "yoy"|"qoq"` honesty flag (true year-ago same-quarter comparable vs QoQ fallback). This is exactly the substrate a time-series SUE would build on, and it already carries a documented "revenue row resolves to a decoy cost-of-revenue row" needle-precedence caveat.
- **`screener/earnings.py`** + **`earnings.csv`** — the dormant-until-provided convention. Header comment states plainly: *"There is no reliable free earnings API for NSE, so dates are user-supplied."* `auto_populate_earnings_csv()` opportunistically fills from NSE's event-calendar (`nselib.capital_market.event_calendar_for_equity`) but treats failure as "couldn't fetch, keep manual." This is *dates only* — no actual values, no estimates.
- **`screener/data/shareholding_scraper.py`** — the precedent for screener.in scraping: server-rendered `screener.in/company/<SYM>/`, browser UA (python-requests default gets 403), 12h disk cache, fixed inter-request delay, explicitly **"personal-use only; screener.in's ToS restricts automated access."** Already parses the quarterly shareholding table, the Ratios table (ROCE history) and analysis sentences. A quarterly-results parser would be a sibling of this, same ToS posture.
- **`screener/data/nse_provider.py`** — `get_earnings_calendar()` via `nselib`; same "accepted fragility class" (anti-bot, brittle, degrade-gracefully) as its delivery-data / FII-DII scrapers.
- **`screener/backtest/engine.py`** + **`screener/narrative/backtest.py`** — the point-in-time harness. Critical existing decision (engine.py header): *"point-in-time fundamentals are not available from free sources, so fundamental weight is redistributed pro-rata"* — i.e. **the backtest today runs technical-only**. Any earnings overlay that wants to gate decisions must first survive this harness, and the harness cannot currently replay fundamentals point-in-time at all. `narrative/backtest.py` also documents the survivorship caveat (universe = today's survivors unless `data/universe_history/` is populated) and a pre-registration discipline (exploratory findings gate nothing until a pre-registered holdout run).

**Hard constraints (from CLAUDE.md + repo):** free/OSS data only, point-in-time / no look-ahead, deterministic pipeline, `uv` for Python.

The single most important repo fact for this report: **the backtest cannot yet replay point-in-time fundamentals, and there is no point-in-time estimates source to replay even if it could.** Everything below is bounded by that.

---

## Part A — Quarterly ACTUALS: free/cheap sources, ranked by value-per-effort

Ranking is for *this repo* (already has yfinance + a screener.in scraper + nselib).

| Rank | Source | Access | Coverage (large/mid/micro) | Fields | Latency | Historical depth | Point-in-time? | Verdict for repo |
|---|---|---|---|---|---|---|---|---|
| **1** | **screener.in** (already scraped) | Scrape (ToS-restricted, personal-use) | Wide — incl. small/microcap | Quarterly Sales, Expenses, OP, OPM%, PBT, Net Profit, **EPS**; standalone+consolidated; ~10–12 quarters | ~days–2wk after filing (they ingest BSE/NSE) | ~12 quarters on page; ~10yr annual | **No** — shows latest/restated values, no as-first-reported archive | **Best value-per-effort.** Sibling parser to `shareholding_scraper.py`; reuses UA/cache/delay. Personal-use ToS caveat already accepted in-repo. |
| **2** | **yfinance / `.quarterly_financials`** (already wired) | Library (Yahoo, unofficial) | Good large/mid; **sparse & flaky** small/micro | Total Revenue, Net Income, some margins; `trailingEps`, `earningsGrowth`, `revenueGrowth` | Weeks; Yahoo lags | ~4–8 quarters only | **No** — restated, snapshot | Already integrated; keep for majors. Too shallow (4–8 q) for a seasonal SUE and unreliable exactly on microcaps. |
| **3** | **NSE / BSE corporate filings** (`nselib`, `jugaad-data`, `bsedata`) | Semi-official scrape of exchange endpoints | **Widest & most authoritative** (every listed co. must file) | Raw XBRL/financial-results PDFs & structured results feeds; announcement timestamps | **Lowest latency** — the primary filing | Long, but you must archive it yourself | **Yes, if you snapshot at fetch time** — the only realistic PIT actuals path | Highest ceiling, highest effort: XBRL/format drift, anti-bot, per-symbol parsing. The *only* way to get "as first reported." |
| 4 | **Tickertape** (Smallcase) | Scrape (ToS) | Wide (~4,600 stocks) | Quarterly results, EPS, consensus (see Part B) | Days | Several years on page | No | Richer than screener but heavier JS; redundant with #1 for actuals. |
| 5 | **Trendlyne** | Scrape / paid | Wide | Quarterly results, transcripts | Days | Years | No (unless paid archive) | Actuals redundant with #1; its value is *estimates* (Part B). |
| 6 | **MoneyControl** | Scrape (ToS) | Wide | Quarterly P&L | Days | Years | No | No advantage over #1; messier HTML. |
| 7 | **StockEdge** | App/paywall, no clean web scrape | Wide | Results, "results dashboard" | Days | Years | No | App-gated; not worth it for actuals. |

**OSS libraries.** `jugaad-data` (actively maintained, CLI + caching, NSE/RBI) and `nselib` (used in-repo already) are the practical routes to raw NSE feeds; `bsedata` covers BSE; `nsepython`/`nsepy` are lower-maintenance. None ships a clean, structured, historical quarterly-fundamentals table — they give you the *plumbing* to the filing feeds, not a tidy dataset. `yahooquery` exposes `earnings_trend`/`earnings_estimate` (Part B) but coverage is spotty on NSE.

**Bottom line, Part A:** actuals are *solved* for large/mid caps (yfinance) and *cheaply extendable* to small/microcaps (screener.in sibling scraper). The one thing no free source gives you off-the-shelf is **point-in-time "as first reported"** values — you only get that by **snapshotting NSE/BSE filings yourself at ingest time** (rank #3) and never overwriting. Restatements in India are common enough (consolidation shifts, one-offs, auditor changes) that using today's restated screener.in value inside a backtest is a genuine, quantifiable look-ahead trap, not a theoretical one.

Sources: [screener.in export is premium-only, no public API](https://support.screener.in/article/28-export-screen-results) · [jugaad-data](https://github.com/jugaad-py/jugaad-data) · [bsedata (PyPI)](https://pypi.org/project/bsedata/) · [Apify screener.in scraper ($8/1k records) — confirms fields: quarterly results, P&L, BS, CF, shareholding](https://apify.com/shashwattrivedi/screener-in/api)

---

## Part B — Quarterly EXPECTATIONS (the binding constraint — honest read)

**Consensus estimates for Indian equities are a proprietary product.** The genuinely free surface is thin, non-historical, and not point-in-time. Be blunt about this internally: the assumption that we can build a "true earnings surprise" (actual vs consensus) signal for free across 750 NSE names is **false**.

### What is paywalled (institutional)
| Provider | What you get | Rough cost | Notes |
|---|---|---|---|
| **LSEG / Refinitiv I/B/E/S** | The industry-standard consensus + detailed estimates + actuals + history; deep India coverage | Named-user license + entitlements; estimates add-on ~$200–$1,000+/user/mo on top of a terminal/feed | The "real" answer; only sane at fund scale. [IBES](https://www.lseg.com/en/data-analytics/financial-data/company-data/ibes-estimates) · [pricing structure](https://www.vendr.com/marketplace/refinitiv) |
| **Bloomberg (BEST)** | Consensus estimates + history in the terminal | **~$31,980/yr per seat (2026)** | [cost](https://godeldiscount.com/blog/bloomberg-terminal-cost-2026) |
| **S&P Capital IQ / FactSet** | Consensus + estimate history + point-in-time | Institutional (₹ lakhs–crores/yr) | Simply Wall St's Indian estimates are sourced from S&P CapIQ. |
| **ACE Equity (Accord Fintech)** | India-specific consensus + deep fundamentals DB with history | Mid-tier commercial (₹ tens of thousands–lakhs/yr) | The common *domestic* institutional/PMS choice; the most realistic "pay-for-India-estimates" option below Bloomberg. |

### What is "free" or low-cost — and its real limits
- **Trendlyne "Forecaster"** — consensus EPS/revenue/PAT/target/dividend/capex. **Gated to paid**: GuruQ **₹310/mo (~₹2,190/yr)**, StratQ ₹5,900/yr; enterprise/API is custom-quoted. Cheapest broad *estimates* access for retail, but: web/app only, **no clean API on cheap tiers, no point-in-time archive** (you see current consensus, not what consensus was on a past date). [pricing](https://trendlyne.com/subscription/plans/) · [review confirming ₹310/mo + Forecaster](https://www.stockmaniacs.net/trendlyne-review-is-trendlyne-subscription-worth-it/)
- **Tickertape** — shows consensus **target price + EPS estimate + Buy/Hold/Sell** free on the web, aggregated across SEBI-registered analysts. But: scrape-only (ToS), **current snapshot only**, no history, coverage thins on small/microcaps. [analyst forecasts](https://www.tickertape.in/blog/select-stocks-with-analyst-ratings-filters/)
- **yfinance / yahooquery** — `forwardEps`, `forwardPE`, and `earnings_trend`/`earnings_estimate` carry a *single current* consensus for **covered** names. Coverage is decent for large caps and **empty (`--`) for many small/microcaps**; no point-in-time history; Yahoo's India estimate feed is itself thin and lagged. [example NSE analysis page](https://finance.yahoo.com/quote/NAUKRI.NS/analysis/)
- **screener.in** — carries actuals and *guidance-flavored* analysis sentences, **but not a structured analyst-consensus estimate**. Do not treat it as an estimates source.
- **Broker research PDFs / analyst-day guidance** — exist but are unstructured, per-broker, non-consensus, and impossible to assemble deterministically at 750-name breadth for free.

**Verdict, Part B.** There is **no free, historical, point-in-time, broad-coverage consensus-estimate dataset for NSE.** The cheapest thing that even resembles it (Trendlyne ₹2,190/yr, Tickertape free) is a *current snapshot*, scrape-only, ToS-restricted, and **useless for an honest backtest** because you cannot reconstruct what consensus was on a past date. Building a true consensus-surprise signal that the point-in-time harness will accept requires either paying for a history-bearing feed (ACE Equity / CapIQ / IBES) or **forward-collecting your own estimate snapshots week-by-week from now on** (months-to-years before it is backtestable).

### Proxies for "surprise" that need only actuals (the realistic path)
Because true consensus is out of reach, the honest fallback is a **model-based expectation** built from actuals we already have:

1. **YoY earnings/revenue growth** — already in the repo (`eps_growth`, `revenue_growth`, and the `fundamentals/engine.py` YoY calc). Weakest as a "surprise" — it is level, not surprise; heavily priced already.
2. **Growth acceleration (Δ of YoY growth)** — second difference; "growth is speeding up." Closer to what PEAD rewards. Cheap to add on top of #1. Needs ≥5 clean quarters.
3. **Time-series SUE (seasonal random walk)** — `SUE = (EPS_q − EPS_{q−4}) / P` (optionally scaled by trailing σ of the surprise). **This is exactly the definition the India PEAD literature uses** and requires *no consensus at all* (see Part C). This is the strongest actuals-only proxy and the one to build first.
4. **Estimate-revision proxy** — genuinely needs consensus history; **not buildable for free.** A weak stand-in is the drift of yfinance `forwardEps`/`forwardPE` snapshots collected over time, but coverage/PIT problems make it low-conviction.

**How much weaker are proxies than true consensus surprise?** Materially, but not fatally. A time-series SUE captures a large share of the PEAD effect the literature documents (those studies *use* SUE, not consensus). What you lose vs a consensus-based SUE: (a) the "beat/miss vs what the market expected" framing, which is what actually moves price on the announcement day; (b) revision momentum, which is a separate, well-documented alpha you simply cannot access for free. Expect an actuals-SUE overlay to be a **modest, noisy tilt**, not the market-beating surprise engine that consensus-based desks run.

---

## Part C — Does an earnings overlay actually help? (skeptical, per-strategy)

### Evidence base (with the honest magnitude and decay)
- **PEAD exists in India.** Peer-reviewed NSE study (2002–2017): stocks sorted into SUE deciles, the **top-minus-bottom SUE decile earns ~6% over the 64 trading days** post-announcement (sub-period figures 7% then 5%), robust to beta, size, P/B, illiquidity and idiosyncratic vol. Uses the seasonal-random-walk SUE above — **no consensus needed.** [Kumar & Ali, SCIRP](https://file.scirp.org/Html/20-1501629_88060.htm)
- **But the effect concentrates exactly where our data is worst.** The same study finds `SUE×Size` significant (drift larger in small caps); the broader literature (Bhushan; Chordia et al.) attributes much of PEAD to **transaction costs and illiquidity** — "the anomaly was primarily limited to highly illiquid stocks." That ~6% is a **gross, long-short, small-cap-heavy** number; net of the wide spreads and impact costs in NSE microcaps, the realizable slice is far smaller, and it lives in the corner where free actuals coverage and filing latency are worst. [SCIRP, lit review section]
- **Decay & crowding.** A strategy built on the **single latest** earnings surprise has weak/no predictive power in recent samples; the persistent version is the **12-month earnings-announcement return**, not the one-quarter pop. Momentum-family anomalies are more crowded (factor-ETF flows) and **weaker in emerging markets** generally. [Many Facets of Stock Momentum (2025)](https://www.tandfonline.com/doi/full/10.1080/0015198X.2025.2562790) · [EM momentum weaker](https://www.sciencedirect.com/science/article/abs/pii/S0927538X20306983) · [PEAD overview](https://quantpedia.com/strategies/post-earnings-announcement-effect) · [estimate-revision alpha (Causeway)](https://www.causewaycap.com/wp-content/uploads/CCM-Aug2018_Earnings-Estimates-Revisions.pdf)

### Per-strategy: does a quarterly-earnings overlay help?
| Strategy (repo) | Help? | Why |
|---|---|---|
| **Value** (`strategies/value.py`) | **A lot (relatively)** | Value's classic failure mode is value-traps — cheap because deteriorating. An earnings-acceleration / positive-SUE filter is the single best cheap antidote; the strongest actuals-only pairing in the literature ("value + improving earnings"). |
| **Compounder / stage-quality** (`compounder.py`, `stage.py`, `narrative`) | **A little–moderate** | Stage-2 confirmation + earnings acceleration is a coherent CANSLIM-flavored combo; screens out low-quality breakouts. Overlaps with existing `eps_growth`/`revenue_growth` gates, so marginal lift is smaller than it looks. |
| **Momentum** (`momentum.py`, `trend_following.py`) | **A little** | Price momentum and earnings momentum are correlated but not redundant; earnings momentum adds a small independent tilt. But EM-momentum is weaker and crowded — expect modest, not transformative. |
| **Breakout / Swing** (`breakout.py`, `swing.py`) | **A little, mostly as a veto** | Best use is *risk*, not alpha: the repo already flags earnings-date gap risk (`earnings.py`). A "don't hold a swing through a results date with a deteriorating trend" veto is more valuable here than a surprise-alpha signal on a ~20-session hold. |
| **Microcap** (`microcap/`) | **Ambiguous — highest theoretical alpha, worst data** | This is where PEAD is largest *and* where free actuals are latest, sparsest, and most restatement-prone, and spreads are widest. High risk of a backtest mirage that dies on costs and look-ahead. Treat as research-only. |
| **Mean-reversion** (`mean_reversion.py`) | **Not at all / negative** | Post-earnings *drift* is the opposite of reversion; overlaying a drift signal on a reversion strategy is incoherent. At most, use earnings as a *timing veto* (don't fade a stock right before/after results). |
| **Intraday / daytrade** (`daytrade/`, `intraday.py`) | **Not at all** | Quarterly data is ~4 points/yr; the horizon mismatch is total. An earnings-*date* veto is the only relevant hook, and that already exists. |

**Kill the "helps everything hugely" assumption:** it helps **value and quality/stage screens modestly, momentum a little, and technical/intraday strategies not at all.** Its highest-leverage use across the whole repo may actually be the **veto/risk** side (already partially built in `earnings.py`), not new alpha.

### Failure modes (name them plainly)
- **Sparsity:** ~4 observations/yr → a seasonal SUE needs 5+ quarters of clean data before it says anything; slow to react.
- **Coverage worst where inefficiency is highest:** microcaps file late, restate more, and are illiquid — the exact PEAD sweet spot is the exact data desert.
- **Restatement / look-ahead:** screener.in and yfinance show *restated* numbers. Using them in a backtest is look-ahead. Only self-snapshotted NSE/BSE filings avoid it.
- **Survivorship:** already a documented repo caveat (`narrative/backtest.py`); an earnings overlay inherits it and adds delisting/results-stop-filing bias.
- **Crowding & costs:** the gross ~6% is small-cap, long-short, pre-cost; net realizable alpha at retail costs on tradeable liquidity is a fraction of that.

---

## Part D — Recommendation (staged, cheap-first)

**Binding constraint (state it up front):** *point-in-time consensus estimates for NSE breadth do not exist for free.* Do not scope any deliverable around true earnings-surprise (actual vs consensus) until/unless someone pays for a history-bearing estimates feed. Build the actuals-only path.

**Stage 0 — decide it's worth it (½ day).** Reuse the existing `.quarterly_financials` + `fundamentals/engine.py` YoY machinery to compute a **time-series SUE and a growth-acceleration** column for the ~500 names yfinance covers cleanly. No new source. Run it through `narrative/backtest.py` as an **exploratory** factor (gates nothing, per the repo's pre-registration rule). If SUE shows no sign-consistent IC even in-sample on liquid names, **stop here** — the estimates question is moot.

**Stage 1 — extend actuals coverage cheaply (2–3 days, only if Stage 0 is promising).** Add a `quarterly_results` parser as a sibling of `shareholding_scraper.py` (same UA/cache/delay/personal-use posture) to pull screener.in quarterly Sales/PAT/EPS for the small/microcap tail yfinance misses. Feed the same SUE/acceleration columns. This is the highest value-per-effort new build.

**Stage 2 — earn point-in-time honestly (ongoing, low effort, high latency-to-payoff).** Start a **weekly snapshot job** off NSE/BSE filings (`nselib`/`jugaad-data`) that archives each quarter's numbers *as first reported*, never overwritten, into a dated store (mirror the `data/universe_history/` PIT pattern the repo already anticipates). This is the only path to a look-ahead-free earnings backtest; it pays off in quarters, not days. Until it has history, the SUE overlay stays **exploratory / risk-veto only**, never a gate.

**Stage 3 — validate before trusting.** Nothing flips a `calibrated` flag until it survives the repo's holdout gate (plan-10 Phase 7/8 discipline) with: (a) PIT actuals from Stage 2, (b) explicit transaction-cost + liquidity filter (kill the microcap mirage), (c) survivorship bound acknowledged. Pre-register the hypothesis (top-vs-bottom SUE decile, 64-day horizon, liquid subset) before the run.

**Is estimates data worth paying for? Rough cost/benefit.**
- **Free/cheap tier (Trendlyne ₹2,190/yr, Tickertape free):** current-snapshot only, no PIT → **not backtestable, not worth it for signal**. Fine as a live sanity-check display only.
- **ACE Equity (~₹ tens of thousands–lakhs/yr):** the realistic domestic option with India estimate *history*. Worth it **only if** Stage 0/1 shows the *actuals* SUE already has real IC — pay to upgrade a proven signal from "model expectation" to "consensus surprise + revision momentum," not to discover one from scratch.
- **Bloomberg/IBES/CapIQ (₹ lakhs–crores/yr):** irrelevant at this repo's scale unless it becomes a funded strategy.
- **Verdict:** **don't pay yet.** The expected marginal alpha of consensus-based over actuals-based surprise, net of EM weakness / crowding / costs, does not clear even a ₹50k/yr data bill until the free actuals-SUE overlay has demonstrated non-trivial, cost-surviving IC in the existing harness. Prove the cheap version first; let the P&L justify the data spend.

---

### Sources
- PEAD in India (magnitude, SUE definition): https://file.scirp.org/Html/20-1501629_88060.htm
- PEAD & value-glamour, NSE firms: https://www.researchgate.net/publication/352923666
- PEAD overview / decay: https://quantpedia.com/strategies/post-earnings-announcement-effect
- Momentum facets / latest-surprise decay: https://www.tandfonline.com/doi/full/10.1080/0015198X.2025.2562790
- Momentum weaker in EM: https://www.sciencedirect.com/science/article/abs/pii/S0927538X20306983
- Estimate-revision + value pairing: https://www.causewaycap.com/wp-content/uploads/CCM-Aug2018_Earnings-Estimates-Revisions.pdf
- Factor crowding / alpha decay: https://arxiv.org/pdf/2512.11913
- LSEG I/B/E/S estimates: https://www.lseg.com/en/data-analytics/financial-data/company-data/ibes-estimates
- LSEG pricing structure: https://www.vendr.com/marketplace/refinitiv
- Bloomberg terminal cost 2026: https://godeldiscount.com/blog/bloomberg-terminal-cost-2026
- Trendlyne plans (₹310/mo GuruQ, ₹5,900/yr StratQ): https://trendlyne.com/subscription/plans/ ; review: https://www.stockmaniacs.net/trendlyne-review-is-trendlyne-subscription-worth-it/
- Tickertape analyst forecasts/consensus (free web): https://www.tickertape.in/blog/select-stocks-with-analyst-ratings-filters/
- screener.in has no public API, export is premium-only: https://support.screener.in/article/28-export-screen-results
- Apify screener.in scraper (confirms quarterly fields): https://apify.com/shashwattrivedi/screener-in/api
- jugaad-data (NSE OSS): https://github.com/jugaad-py/jugaad-data ; bsedata: https://pypi.org/project/bsedata/
- Yahoo NSE analysis (estimate coverage, spotty on small caps): https://finance.yahoo.com/quote/NAUKRI.NS/analysis/

*Could not confirm:* exact ACE Equity list pricing (quote-only; range stated is indicative), and whether Trendlyne's enterprise API exposes historical (point-in-time) estimate snapshots — their cheap tiers do not.
