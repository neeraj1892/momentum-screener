# B0 — Point-in-time quarterly SUE for NSE from free data: feasibility spike

**Question.** Can we build a point-in-time quarterly earnings-surprise (SUE) factor
for NSE stocks using only free data, clean enough to backtest without look-ahead?

**One-line verdict.** **Yes, for the liquid universe** — `yfinance`'s
`Ticker.get_earnings_dates()` returns, per quarter, the **announcement date**, the
**reported EPS**, a **consensus EPS estimate** and **surprise%**, ~15–20 years deep for
large/mid caps. That is enough to gate each quarter by its report date and compute a
look-ahead-free seasonal SUE `(EPS_q − EPS_{q−4})/scale`. **The blocker is the
small/microcap tail**, where the same endpoint is sparse, stale, or empty — so a clean
PIT-SUE panel is feasible for the *liquid Stage-2 names the IC panel already uses*, not
for the full ~750-name Nifty Total Market breadth.

This **revises Part B of `research/quarterly-earnings-and-estimates.md`**, which
concluded free consensus estimates for NSE "effectively do not exist." For covered
(liquid) names they *do* exist via Yahoo/Zacks with history and dates — see caveats.

---

## 1. What the repo already pulls (grounding)

- `yfinance_provider.py::get_quarterly_financials` / `get_fundamentals` map
  `yf.Ticker(...).quarterly_financials` → `{row_label: {period_end_date: value}}` and
  `.info` scalars. Both key quarters by **period-end date, never report date**, so
  neither is point-in-time on its own.
- `shareholding_scraper.py` is the screener.in precedent: server-rendered page, browser
  UA, 12h cache, 1.5s delay, personal-use ToS. It parses quarter tables keyed by
  **period-end** (`Jun 2026 → 2026-06-30`) — again, no report date.
- Neither path used by the repo today exposes a filing/announcement date. The one API
  that does — `get_earnings_dates()` — is **not currently called anywhere in the repo**.

## 2. Evidence — what yfinance actually returns (pulled live, 2026-08)

Probe scripts in scratchpad (`sue_probe.py`, `sue_probe2.py`, `sue_coverage.py`).

### 2a. `quarterly_income_stmt` / `quarterly_financials` — shallow & gappy
Per-quarter EPS/net income, but keyed by **period-end** and only **3–7 quarters** deep,
with **missing quarters** (e.g. INFY missing 2025-09-30; HDFCBANK only 3 quarters,
skipping periods; TCS oldest column all-NaN). Restated/snapshot. **Too shallow and too
gappy for a seasonal SUE**, which needs ≥5 consecutive comparable quarters, and carries
no report date. Not the path.

### 2b. `get_earnings_dates()` — the point-in-time source (needs `lxml` installed)
Index = **announcement datetime** (US/Eastern in the raw frame); columns =
`EPS Estimate`, `Reported EPS`, `Surprise(%)`. Future rows carry NaN reported (upcoming),
so past-vs-future split is trivial. Depth (with `limit=60`), reported quarters:

| symbol | tier | #reported q | oldest | newest | est populated |
|---|---|--:|---|---|--:|
| TCS | large | 87 | 2005-01 | 2026-07 | 87 |
| HDFCBANK | large | 85 | 2004-10 | 2026-07 | 85 |
| RELIANCE | large | 78 | 2007-04 | 2026-07 | 77 |
| PERSISTENT | mid | 65 | 2010-07 | 2026-08 | 65 |
| GRANULES | mid | 55 | 2007-10 | 2026-07 | 55 |
| ABCAPITAL | mid | 35 | 2018-02 | 2026-07 | 35 |
| GATEWAY | small | 17 | 2022-04 | 2026-05 | 17 |
| CDSL | small | 9 | 2024-05 | 2026-05 | 9 |
| TIMETECHNO | small | 20 | 2013-05 | **2020-02** (stale) | 20 |
| KIRLOSBROS | small | 6 | 2009-07 | **2023-08** (stale) | 6 |
| RSSOFTWARE | micro | 9 | 2013-01 | **2015-04** (stale) | 9 |
| RAILTEL | micro | 1 | — | — | 1 |
| SHAILY | micro | 2 | 2026-02 | 2026-05 | 2 |
| DIACABS / KILITCH | micro | **0** ("may be delisted") | — | — | 0 |

The **estimate column is populated for essentially every reported quarter that exists** —
i.e. where coverage exists at all, actual+estimate+date all come together.

### 2c. `earnings_history` — only last 4 quarters (actual/estimate/surprise), keyed by
period-end. Redundant with `get_earnings_dates` but far shallower. Ignore.

## 3. PIT SUE prototype (works)

`sue_probe2.py` computes, for RELIANCE and ABCAPITAL, at two past as-of dates, a seasonal
SUE using **only quarters whose announcement date ≤ as-of** (gate = look-ahead guard):

```
RELIANCE as-of 2025-09-30: EPS_q=19.95 EPS_q-4=11.19 px=1357.7 -> SUE=+0.0065
RELIANCE as-of 2026-01-31: EPS_q=13.78 EPS_q-4=13.70 px=1389.0 -> SUE=+0.0001
ABCAPITAL as-of 2025-09-30: EPS_q=3.17  EPS_q-4=2.84  px=292.4  -> SUE=+0.0011
ABCAPITAL as-of 2026-01-31: EPS_q=3.24  EPS_q-4=2.68  px=339.8  -> SUE=+0.0016
```

The gate is the whole point: at as-of 2025-09-30 the newest *known* quarter is the one
announced 2025-07-18 (period Jun-25), **not** the Sep-25 quarter that only becomes public
on 2025-10-17. Using announcement date, never period-end, keeps it clean.

## 4. Sources ranked by point-in-time-ability

| Rank | Source | Report date? | Depth | Coverage | PIT verdict |
|---|---|---|---|---|---|
| **1** | **yfinance `get_earnings_dates()`** | **Yes — announce datetime** | 15–20y liquid, thin tail | large/mid strong, micro sparse | **Best free PIT path.** Reported EPS + estimate + surprise, gate by announce date. |
| 2 | Self-snapshotted NSE/BSE filings (`nselib`/`jugaad-data`) | Yes (filing ts) | build-forward only | widest/authoritative | Highest ceiling, only true "as first reported"; high effort, pays off in quarters. |
| 3 | screener.in scrape (repo precedent) | **No** (period-end only) | ~12q on page | wide incl. micro | Fills tail actuals, but **not PIT** — needs a filing-lag assumption; restated values. |
| 4 | `quarterly_financials` (repo today) | No | 3–7q, gappy | large/mid | Too shallow/gappy for seasonal SUE. |

## 5. Caveats (honest — the residual look-ahead risks)

1. **Tail coverage is the blocker.** Below mid-cap, `get_earnings_dates` goes sparse
   (1–2 q), stale (ends years ago), or empty. A full ~750-name PIT panel is **not**
   feasible from this source alone. The liquid Stage-2 universe the Phase-0 IC panel runs
   on (8,752 obs, already liquidity-screened) is the tractable target.
2. **Split-adjustment of Reported EPS.** Yahoo back-adjusts historical EPS for later
   splits/bonuses. Scaling `(EPS_q − EPS_{q−4})` by an *unadjusted* as-of price is then a
   subtle look-ahead. **Mitigation: use the σ-scaled SUE** `(EPS_q − EPS_{q−4}) /
   σ(trailing surprises)` (the unit-free form the India PEAD literature uses), which is
   invariant to consistent split-adjustment and avoids the price mismatch entirely.
3. **Reported-EPS restatement.** Not directly verifiable without our own historical
   snapshots; Yahoo's column is a captured snapshot but could be revised. Low risk for a
   difference-based SUE; the split issue in (2) is the concrete one to handle.
4. **Estimate column PIT integrity is unverified.** The `EPS Estimate` is Yahoo/Zacks
   consensus and *may be backfilled* rather than the true as-of-announcement consensus.
   **Recommendation: build the actuals-only seasonal SUE first** (needs only Reported EPS
   + announce date, whose PIT status is sound); treat the estimate/surprise column as an
   exploratory bonus, not a gate, until its PIT integrity is validated.
5. **Endpoint fragility.** `get_earnings_dates` is an unofficial Yahoo (Zacks) endpoint:
   requires `lxml`, is rate-limited, and returns "may be delisted" on ticker-resolution
   misses. Same "accepted fragility" class as the repo's other scrapers; needs the same
   disk-cache + polite-delay + per-symbol try/except treatment.
6. **Announce timestamps** are US/Eastern and are Yahoo's, accurate to ~the day —
   immaterial for a 60-day-forward IC test; normalize to IST date when gating.

## 6. Verdict + what B1 needs

**Feasible for the liquid universe, free, look-ahead-free — via `get_earnings_dates()`.**
Not feasible at full 750-name breadth (tail data desert); screener.in can extend actuals
coverage but is not PIT (period-end only). Build the **actuals-only σ-scaled seasonal
SUE** first; the estimate/surprise columns are a validate-then-maybe bonus.

**To wire into `build_dataset` (B1):**
- Add `get_earnings_dates(symbol)` to `YFinanceProvider` (sibling of the quarterly
  getters): fetch, keep `{announce_date: {reported_eps, estimate, surprise}}`, disk-cache
  at `cache_ttl*4`, `lxml` dependency, try/except → None like the others. `lxml` must be
  added to deps.
- At each sample date `t` in the panel, select quarters with **announce_date ≤ t**, take
  the newest as `EPS_q` and the 4th-prior as `EPS_{q−4}`, compute σ-scaled SUE over
  trailing surprises. Skip names with <5 gated quarters (the tail) → NaN factor, don't
  fabricate.
- Recompute within-Stage-2 IC exactly as Phase 0 did. **Decision gate unchanged:** SUE
  earns nothing until sign-consistent IC clears multiple-testing on the embargoed holdout.
- Survivorship caveat inherited (`narrative/backtest.py`): today's `get_earnings_dates`
  returns nothing for delisted names, so the panel is survivor-biased unless universe
  history is populated.
