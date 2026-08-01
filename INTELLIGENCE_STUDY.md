# Platform Intelligence Expansion Study

*Independent panel: Principal Software Architect, Quantitative Researcher, Professional Trader, Portfolio Manager, Data Engineer, Financial Data Vendor Specialist, Product Manager, Statistician, Cost Optimization Expert.*

*Grounding: this study is written against the platform as it exists — EOD-based, Nifty 500, three enabled strategies (momentum, value, next-day brackets), TQS evidence ledger live, pick history recording daily, Recommendation Analyzer with sheets import, single implemented provider (Yahoo). Pricing marked ✓ was verified July 2026; unmarked figures are indicative and must be re-quoted before purchase. Where evidence for a dataset's predictive value is insufficient, this document says so rather than speculating.*

---

## 1. Executive Summary

The panel's headline conclusions:

1. **The highest-value external data is free and official.** NSE bhavcopy (with delivery %), NSE/NSDL FII-DII flows, India VIX, corporate actions, shareholding patterns, and the earnings calendar are all official-source, zero-license-cost, EOD-frequency datasets that directly feed existing engine inputs which currently run dark or neutral. Nothing on the paid market comes close to their value-per-rupee.
2. **One paid subscription is justified today: Zerodha Kite Connect at ₹500/month** ✓ — it now bundles live *and* historical intraday data with the base subscription, making it simultaneously the second price source (data-quality cross-check), the intraday unlock for the brackets strategy, and the future execution rail. Every other paid vendor is P2 or rejected at the platform's current stage.
3. **Part B matters more than Part A.** The platform's compounding advantage is its own ledger. Roughly 70% of the internal-intelligence wish list already exists (evidence log with version stamps, outcome walker, calibration/validation framework, MFE/MAE, process score); the material gaps are the **trade journal** (user's actual fills — without it, slippage, realized costs, and the behavior loop are unmeasurable), a handful of **lifecycle events** (shown/acted/dismissed-with-reason), and **feature-drift bookkeeping** that the TQS quant layer can already compute but nothing schedules.
4. **Explicit rejections:** tick data, Level-2 depth, social sentiment, Google Trends, ESG, news NLP, earnings-call transcripts, and all enterprise vendors (Bloomberg/Refinitiv/FactSet). Reasons in §19 — mostly determinism violations, absent evidence at a 20–30 day horizon, or cost structures three orders of magnitude beyond value.

Total recommended external spend: **₹500/month** (plus engineering time). Total new storage burden at P0+P1: **< 1 GB/year**.

---

# PART A — EXTERNAL INTELLIGENCE

## 2. Missing External Data Sources (evaluated)

Each dataset: what/why → strategies served → evidence → cadence/history → risks → decision. Deterministic unless noted; all EOD unless noted.

### 2.1 NSE Bhavcopy + Delivery Percentage — **P0**
Official daily file: full-market OHLCV, traded value, and **delivery quantity** (shares actually taken to demat vs intraday churn). *Why:* delivery % is India's best free accumulation signal; it upgrades the volume evidence block from "volume happened" to "owners changed." Serves momentum, breakout (when re-enabled), Reco Analyzer. *Evidence:* moderate — Indian practitioner literature consistently ranks rising delivery-on-up-days among the strongest confirmation signals; must be validated on our own ledger (TQS feature → measured IC) rather than assumed. *Cadence:* daily post-close; *history:* 3–5y backfill from NSE archives. *Risks:* file-format changes (NSE reorganized bhavcopy URLs in 2024 — build format-tolerant parser); symbol renames. *Cost:* free, official. *Storage:* ~30 MB/yr compressed full-market. *Engineering:* Medium (session handling, backfill, joins). **Success metric:** delivery-based feature achieves holdout IC > 0 in TQS calibration within two quarters, else demote.

### 2.2 Earnings / Results Calendar — **P0**
Board-meeting and results dates. *Why:* the platform already flags earnings-in-window but runs dormant without data; the panel's prior reviews rated results-gap risk the single largest unmodeled per-trade risk. Serves every strategy + monitor. *Sources:* NSE corporate announcements (free, official), BSE; paid aggregation via brokers. *Cadence:* daily poll. *Risks:* date revisions (meetings reschedule) — store as versioned facts, never overwrite. *Engineering:* Low-Medium. **Success metric:** ≥90% of picks with in-window earnings carry the flag; measured reduction in stopped-by-gap outcomes among flag-respecting picks vs ledger baseline.

### 2.3 India VIX — **P0**
NSE's implied-volatility index. *Why:* the regime engine's volatility overlay uses 21-day realized vol — backward-looking by construction; IVIX is the forward-looking replacement/companion and is one number per day. Serves regime gating platform-wide. *Evidence:* strong and well-published for vol-regime conditioning. *Source:* NSE (free; also `^INDIAVIX` on Yahoo). *Engineering:* Low. **Success metric:** regime-sliced validation shows IVIX-conditioned calibration tables reduce calibration error vs realized-vol-only.

### 2.4 Point-in-Time Index Constituents — **P0**
Historical Nifty 500 membership by date. *Why:* every backtest and calibration statistic currently carries a printed survivorship warning; the hook (`data/universe_history/`) exists, empty. *Sources:* NSE Indices monthly reshuffle press releases + archived lists (free, manual-ish assembly; one-time effort + monthly append). *Engineering:* Low (ingestion exists). **Success metric:** survivorship warning retired; backtest deltas (biased vs PIT) published — expect reported edges to *drop*, which is the point.

### 2.5 Corporate Actions (splits, bonuses, dividends, buybacks) — **P0 (verification), P1 (full)**
*Why:* the platform trusts Yahoo's adjusted prices with no second source; one bad adjustment silently poisons every indicator for that symbol. Bhavcopy + NSE corporate-action files give an official cross-check (data-quality gate extension: flag symbols where our return series disagrees with official CA-implied adjustment). Dividends matter for value-mode total-return honesty. *Cost:* free. *Engineering:* Medium. **Success metric:** count of adjustment discrepancies caught per quarter (each one is a prevented bad-signal day).

### 2.6 FII/DII Daily Flows — **P1**
Aggregate institutional buy/sell (NSDL/NSE/SEBI, free, official, daily). *Why:* market-level flow regime — evidence for *index-level* short-horizon continuation is moderate; stock-level attribution is NOT available daily (only via quarterly shareholding), so this is a regime feature, not a stock feature. Serves regime engine + Reco Analyzer market-compatibility. *Engineering:* Low. **Success metric:** as a TQS market-context feature: holdout IC > 0, else it stays display-only.

### 2.7 Shareholding Patterns + Promoter Pledging — **P1**
Quarterly filings (NSE/BSE, free). *Why:* pledging is the premier operator-stock red flag in India; institutional-holding *changes* beat the static level Yahoo provides. Quarterly cadence suits the value strategy and Reco Analyzer vetoes more than 20-day momentum. *Risks:* parsing heterogeneous filings; use exchange XBRL where available. *Engineering:* Medium-High. **Success metric:** pledge-veto backtested on ledger: % of losing recommendations that a pledge filter would have excluded, at what cost in excluded winners.

### 2.8 Intraday Bars (5-min) — **P1, via Kite Connect ₹500/mo ✓**
*Why:* makes the brackets strategy honest (real trigger/fill modeling, VWAP, opening range), enables slippage measurement, and provides the second price source. Not needed by positional strategies. *History:* Kite provides ~10y intraday ✓. *Storage:* 500 symbols × 75 bars/day ≈ 25–50 MB/yr compressed — fine. *Engineering:* Medium (provider class already designed for). **Success metric:** day-trade backtest fill assumptions replaced by measured trigger-to-fill distributions; reported expectancy change published.

### 2.9 Mutual Fund Holdings (AMFI monthly) — **P2**
Free, official, monthly, ~45-day lag. Evidence for lagged MF-holding changes predicting 20-30d returns is weak; useful for Reco Analyzer context display. Build only after P0/P1 features prove their pipelines.

### 2.10 Derivatives: Option Chain, OI, PCR, IV/IV-rank, Max Pain — **P2**
*Why deferred despite real value:* OI walls as support/resistance and IV-rank as entry timing have practitioner support, but (a) reliable chains need a licensed feed (NSE option-chain scraping is fragile and ToS-grey), (b) storage/complexity jumps an order of magnitude (full chains ≈ 1–5 GB/yr), (c) no enabled strategy consumes them yet. Revisit when brackets strategy matures on Kite data (Kite includes derivatives quotes ✓). Greeks: computable internally once IV exists — never buy Greeks.

### 2.11 Macro (rates, INR, crude, gold, yields) — **P2**
RBI/FBIL/investing-portals; free. Evidence at stock-selection level for a 20-30d horizon: weak/indirect (regime-level at best). Record for regime research; do not feed scoring without measured IC. Reject inflation prints etc. as features — cadence mismatch.

### 2.12 Analyst Estimates / Targets — **P2/P3**
Paid (Trendlyne API, Refinitiv). Evidence: estimate *revisions* have documented signal; static targets don't. Cost and licensing (redistribution restrictions) defer this until the platform has revenue. The Reco Analyzer treats analyst tips as *inputs to audit*, not features — philosophically consistent.

### 2.13 Market Breadth (A/D, highs/lows, sector breadth) — **Build internally, P0-adjacent**
Once bhavcopy (2.1) lands, full-market breadth is *computed*, not bought: A/D line, 52w highs/lows counts, % above 200DMA on the full market rather than the scanned subset. This retires the breadth-sample limitation. No vendor needed. **This is the "expensive-to-compute" item that becomes free with 2.1** — the only technical indicators genuinely impossible internally are those needing unowned inputs (IV, OI, depth); everything price-derived stays internal by policy.

### 2.14 News / Announcements Feed — **P3 (structured announcements only)**
Exchange corporate announcements (free, official, structured categories) can drive *rule-based* halt/event flags deterministically. Free-text news sentiment: **rejected** (§19).

## 3. Recommended Data Vendors & 4. Cost Comparison

| Vendor | Datasets | Coverage (IN) | API | History | Cost/mo | Redistribution | Verdict |
|---|---|---|---|---|---|---|---|
| **NSE archives/bhavcopy** | EOD OHLCV+delivery, CA, VIX, announcements, constituents | Full NSE | Files/JSON (fragile) | Deep | Free | Display-fair-use; no feed resale | **P0 backbone** |
| **NSDL/SEBI** | FII/DII flows | Aggregate | Files | Deep | Free | Public data | **P1** |
| **AMFI** | MF portfolios | All funds | Files | Deep | Free | Public | P2 |
| **Zerodha Kite Connect** ✓ | Live + 10y intraday + F&O quotes | Full NSE/BSE | Excellent REST/WS, 3 req/s | 10y intraday ✓ | **₹500** ✓ (personal free tier exists, no market data ✓) | Personal use only; no redistribution | **P1 buy** |
| Upstox / Fyers | Similar broker APIs | Full | Good | Moderate | ~Free–₹500 | Personal only | Backup to Kite |
| TrueData | Licensed real-time/EOD, chains | Full | Good | Deep | Quote-based (~₹1–5k indicative) | Licensed, per-seat | P2 (when chains needed) |
| GlobalDataFeeds | Licensed real-time | Full | Good | Deep | Quote-based | Licensed | P2 alternative |
| Yahoo Finance | EOD + basic fundamentals | Good | Unofficial | Deep | Free | Grey; no redistribution | Keep (current), demote to secondary once Kite lands |
| AlphaVantage/TwelveData/Polygon/Tiingo/FMP | Global focus | **Weak/partial NSE** | Good | Varies | $0–$100+ | Varies | Reject for India core |
| Trendlyne/Screener.in/Tickertape | Curated fundamentals, estimates | Good | No official public API | — | Subscription | Scraping = ToS breach | Reject scraping; P3 if official API |
| Bloomberg/Refinitiv/FactSet/CapIQ | Everything | Full | Enterprise | Deep | $1–2k+ USD/seat | Strict | **Reject** — 100–400× value mismatch |

**Suitability ranking:** *Hobby:* NSE-free + Yahoo (₹0). *Professional (this platform today):* NSE-free + Kite (₹500/mo) — recommended. *Commercial SaaS:* licensed vendor (TrueData/GDF) + exchange redistribution agreements — required, budget ₹25k+/mo + exchange fees. *Institutional:* enterprise vendors; out of scope.

## 5. Licensing Considerations

The critical line: **personal analysis vs redistribution.** Everything recommended is legal for a single-user local platform. The moment this becomes multi-user SaaS showing quotes/derived-but-reversible data to others: NSE real-time redistribution requires exchange agreements and fees; broker-API ToS prohibit serving data to third parties; Yahoo scraping is indefensible commercially. Derived *scores* on delayed/EOD data are generally safer than raw quote redistribution, but a commercial pivot requires a licensing review as a P0 of that pivot. Cache-and-redistribute answer per source is in the table; the platform should stamp data provenance per artifact now (cheap) so a future audit is mechanical.

## 6–8. Integration, Storage, Historical Strategy

All P0/P1 sources are **daily batch** (post-close poll with retry/backoff; no streaming anywhere until brackets go live-intraday). Pattern per source: fetch → validate against the existing data-quality gate (extended with cross-source price checks) → normalize to canonical schemas → land as immutable dated raw files (replayable) → derive into query tables. Dedup by (source, symbol, date); schema-versioned parsers (bhavcopy formats change); backfill jobs idempotent; monitoring = the existing scan-error surface plus a daily "data freshness" line in the dashboard. **Storage:** move the growing stores (bhavcopy joins, evidence, journal) to SQLite as already roadmapped; raw files stay files. Sizing: P0+P1 ≈ 100–200 MB backfill + <1 GB/yr growth — trivial. **Historical depth targets:** prices 10y (Kite), bhavcopy/delivery 5y, CA 10y, flows 5y, VIX full history, constituents from 2015. Replay: every derived table must be reconstructible from raw files + parser version — same rule the TQS artifacts already follow.

---

# PART B — INTERNAL INTELLIGENCE

## 9–10. Event Recording & Recommendation Lifecycle

**Already recorded (keep, it's the moat):** created (pick history with full reasoning, plan, regime, config-hash), evidence snapshot (TQS log: oriented features, schema version), outcome sequence (T1/T2/stop/expired via shared walker, MFE/MAE, returns), calibration lineage (artifact hashes, version stamps), reco-analyzer timelines and service analytics.

**Add — P0:**
- **`acted` / trade journal:** user records actual fills (symbol, qty, entry, exit, fees) against a pick id. *This is the single highest-value internal addition:* it unlocks realized slippage (fill vs plan), realized costs, the advisory-vs-system comparison for the user's own book, an honest circuit-breaker reference, and the behavioral half of the process score. Engineering: Low (one store + 2 endpoints + form). **Success metric:** measured median slippage published within one quarter; circuit breaker rewired to journal outcomes.
- **`dismissed(reason)`:** one-click reasons (too extended / sector full / don't trust / earnings). Costs the user nothing, and the reasons become filterable evidence about which vetoes *users* apply that the system doesn't. **Success metric:** ≥1 gate-improvement proposal per quarter sourced from dismissal reasons.
- **`shown`:** pick surfaced in UI (timestamp). Needed to distinguish "system was right but user never saw it" from "user saw and skipped." Trivial.

**Add — P1:** `superseded` (newer pick replaces open one), `gap_event` on outcomes (entry/exit crossed by opening gap — sizes the stop-is-executable assumption), corporate-action annotation on outcomes (return adjusted through a CA = audit flag).

**Rejected lifecycle events:** bookmarked/opened-count/time-spent — single-user local product; this is telemetry theater with no decision it could change (Product + Cost, unanimous).

## 11. Feature Intelligence Model

The TQS quant layer already computes IC, correlation clusters, and PSI drift — what's missing is *bookkeeping*: persist per-feature `{quarter, IC, missing-rate, drift-PSI, cluster-membership}` as artifacts at every recalibration (Low effort — the numbers already exist in the fit report). Rules, deterministic: two consecutive quarters of IC ≤ 0 → feature flagged "retire candidate" in the report; missing-rate > 30% → data-quality investigation; new-feature candidates (delivery %, IVIX) enter as **display-only for one quarter** before weight eligibility. **Success metric:** every feature in the registry has a measured, dated IC history; zero folklore features by year-end.

## 12. Strategy Intelligence Model

Per strategy per quarter, from ledger (mostly computable today): resolved n, win rate, expectancy, median return, MFE/MAE profile, profit-factor, max drawdown, hit rate by regime/sector/month/holding-bucket, capital efficiency (from journal). Deterministic deterioration rule (already designed in TQS §14): realized base rate below calibration-implied rate for two consecutive cycles → strategy auto-flagged for freeze review. **Success metric:** the four frozen strategies each get an evidence-based enable/kill decision within two quarters of being trialed, instead of opinions.

## 13. Calibration Intelligence Model

Already designed and partially built (validation reports stored as artifacts). Add the **calibration-curve dashboard panel** (predicted vs realized per bin, per quarter, from ledger) — the single accountability chart — plus recalibration history (every attempt, pass or fail, is already stored; surface it). **Success metric:** any user can answer "when the platform said 65%, how often did it happen?" in one click.

## 14. Product Analytics Model

For a local single-user tool the panel recommends almost nothing: `shown/acted/dismissed` (above) double as product analytics; add an **opt-in monthly usage summary** (which commands/screens ran, counts only, stored locally, viewable by the user). Reject: session recording, click streams, scroll depth, per-explanation dwell time — no decision they'd change justifies the complexity. Revisit entirely if the platform becomes multi-user.

## 15. Platform Self-Learning Roadmap (no ML, all deterministic)

Quarter 1: journal + lifecycle events + bhavcopy/delivery/VIX/earnings/constituents ingestion; new features display-only. Quarter 2: first TQS recalibration with delivery/IVIX candidates; feature IC ledger begins; slippage report v1; PIT backtests published. Quarter 3: calibration-curve dashboard; strategy deterioration reviews; trial-enable one frozen strategy with its own walk-forward. Quarter 4: options-chain decision (evidence from brackets strategy), pledge-veto backtest, annual audit (§18). The learning loop is closed and mechanical: record → resolve → measure IC/calibration → re-weight/retire → repeat — no model, no ML, no discretion.

## 16. Prioritized Implementation Roadmap

| # | Item | Priority | Eng cost | Storage | Success metric |
|---|---|---|---|---|---|
| 1 | Trade journal + acted/dismissed/shown events | **P0** | Low | ~MB/yr | slippage measured; breaker on real outcomes |
| 2 | NSE bhavcopy + delivery % (+ breadth internally) | **P0** | Med | 30MB/yr | delivery IC measured; full-market breadth live |
| 3 | Earnings calendar auto-ingest | **P0** | Low-Med | ~MB | 90% flag coverage |
| 4 | India VIX → regime | **P0** | Low | ~KB | calibration error ↓ in vol slices |
| 5 | PIT constituents backfill | **P0** | Low | ~MB | survivorship warning retired |
| 6 | CA verification gate | **P0/P1** | Med | ~MB | discrepancies caught > 0 |
| 7 | Kite Connect provider (intraday+backup EOD) | **P1** | Med | 50MB/yr | ₹500/mo ✓; fills modeled from data |
| 8 | FII/DII flows | **P1** | Low | ~KB | IC measured or display-only |
| 9 | Shareholding/pledging | **P1** | Med-High | ~MB | pledge-veto backtest |
| 10 | Feature/strategy/calibration intelligence bookkeeping | **P1** | Low | ~MB | dated IC history for every feature |
| 11 | MF holdings, macro series, chains/OI/IV | **P2** | Med-High | up to GB/yr | gated on P0/P1 evidence |
| 12 | Analyst estimates, structured announcements rules | **P3** | Med | — | revisit with revenue |

## 17. Quarterly Intelligence Review Checklist

Recalibrate TQS (gate-checked); publish calibration curve vs claims; feature IC/drift table — flag retire candidates; strategy deterioration check vs implied rates; slippage/cost report from journal; data-freshness and discrepancy counts per source; dismissal-reason review → one gate proposal; storage growth check; verify all artifacts reproduce (spot-check one historical score).

## 18. Annual Data Audit Checklist

Re-quote all vendor pricing/licenses; ToS re-review per source (especially Yahoo, broker APIs); survivorship coverage of constituent history; parser-version vs raw-file replay test (full rebuild of one year); retire features/datasets with two failed quarters; privacy/telemetry audit (still minimal?); backup-and-restore drill of ledgers; licensing posture review if any multi-user ambitions.

## 19. Features & Datasets to Remove or Avoid

**Rejected with reasons:** *Tick data / L2 depth / order book* — TB-scale cost, no EOD strategy consumes it, evidence at this horizon nil. *Social sentiment / Google Trends* — non-deterministic pipelines, unfalsifiable retro-fitted evidence, licensing mess; violates platform philosophy. *ESG* — no credible evidence at 20–30d horizon. *Free-text news NLP / earnings-call analysis* — requires ML/LLM judgment, banned by charter; structured exchange announcements cover the deterministic subset. *Enterprise vendors* — cost/value mismatch of 100×+. *Auction/pre-open data* — niche, no consumer. *Buying Greeks or breadth* — computable internally once inputs exist; never pay for derivable data. *Behavioral telemetry beyond acted/dismissed/shown* — no decision improved. **Insufficient evidence (honest unknowns):** delivery %, FII/DII, and IVIX plausibly help but their ICs *on this platform's picks* are unmeasured — that is precisely why they enter as display-only features first; if quarters of ledger data show IC ≤ 0, this study's own P0 items get demoted, and that outcome is a success of the process, not a failure.

## 20. Final Recommendation

Spend ₹500/month, ingest five free official datasets, and build the trade journal — then stop acquiring and start measuring. The platform's decade-scale advantage will not come from buying more data than competitors; it comes from being the only tool whose every claim is scored against its own recorded history. Part A fills the few genuine blind spots (delivery, earnings, forward vol, survivorship); Part B closes the loop that turns those inputs into measured, dated, falsifiable evidence. Everything else on the market is either derivable, unproven at this horizon, or priced for institutions. **Approve items 1–6 immediately; item 7 with the ₹500 subscription; re-review at the Quarterly Intelligence Review.**

---
*Pricing sources (verified July 2026):* [Zerodha Kite Connect pricing](https://zerodha.com/products/api/) · [historical data bundled announcement](https://kite.trade/forum/discussion/14806/historical-data-is-now-free-with-base-kite-connect-subscription) · [free personal API tier](https://zerodha.com/z-connect/updates/free-personal-apis-from-kite-connect) · [TrueData pricing (quote-based)](https://www.truedata.in/price) · [GlobalDataFeeds API pricing (quote-based)](https://globaldatafeeds.in/global-datafeeds-apis/global-datafeeds-apis/pricing-sales/api-pricing/)
