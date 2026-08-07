# MF Data-Source Contract (Phase 0 — verified live 2026-08-07)

Confirmed by fetching both sources live. Only fields **observed in the live payloads** are listed.
No "should-exist" fields. This is the authority for Phases 1–6.

---

## Source A — AMFI `NAVAll.txt`
`https://www.amfiindia.com/spages/NAVAll.txt` — pipe-delimited, grouped by category header lines.

**Observed:** 17,734 lines → 14,252 scheme rows, 90 distinct category-header strings, 1 column header.

**Row format (6 columns, `;`-delimited):**
```
Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Net Asset Value;Date
```
Example: `119551;INF209KA12Z1;INF209KA13Z9;Aditya Birla Sun Life Banking & PSU Debt Fund  - DIRECT - IDCW;107.0834;06-Aug-2026`

**Allowed fields:** `scheme_code` (int), `isin_growth`, `isin_div_reinvest`, `scheme_name`, `nav` (float), `date`.
- **Date format is `dd-Mon-yyyy`** (e.g. `06-Aug-2026`) — NOT `dd-mm-yyyy`. (mfapi differs; see below.)
- **Category comes from grouping header lines**, format `Open Ended Schemes(<Category>)`, `Close Ended Schemes(<Category>)`, etc. A row's category = the most recent header line above it.
- Plan/option (Direct/Regular, Growth/IDCW) are **NOT** structured columns — parse from `scheme_name` (keywords `DIRECT`, `Growth`/`IDCW`).

**Category gotcha (must normalize):** two naming generations coexist —
`Equity Scheme - X` **and** `Equity Schemes - X`, and the sectoral bucket appears as three variants:
`Equity Scheme - Sectoral/ Thematic`, `Equity Schemes - Sectoral Fund`, `Equity Schemes - Thematic Fund`.
Normalize both generations to one canonical set.

**Equity category strings (inner part, canonical set):**
Contra Fund · Dividend Yield Fund · ELSS (a.k.a. `ELSS- Tax Saver Fund`) · Flexi Cap Fund ·
Focused Fund · Large & Mid Cap Fund · Large Cap Fund · Mid Cap Fund · Multi Cap Fund ·
**Sectoral/ Thematic** (a.k.a. `Sectoral Fund` / `Thematic Fund`) · Small Cap Fund · Value Fund.
Also relevant: `Index Funds - Equity Funds`, `Other Scheme - Index Funds`, `Equity ETF`.

---

## Source B — mfapi.in
No key. Two endpoints.

**List** `GET https://api.mfapi.in/mf` → array of 75,486 items.
Keys: `schemeCode` (int), `schemeName` (str), `isinGrowth` (str|null), `isinDivReinvestment` (str|null).

**History** `GET https://api.mfapi.in/mf/{schemeCode}` → `{status, meta, data}`.
- `meta` keys: `fund_house`, `scheme_type`, `scheme_category`, `scheme_name`, `scheme_code`, `isin_growth`, `isin_div_reinvestment`.
  - `meta.scheme_category` = inner category string, e.g. `"Equity Scheme - Value Fund"` (matches AMFI inner part).
- `data`: `[{date: "dd-mm-yyyy", nav: "10.70450"}]`, **newest-first**. **`nav` is a string → parse to float.** **Date format is `dd-mm-yyyy`** (differs from AMFI).

**Verified sample (Quantum Value Fund - Direct Plan Growth Option, code 103490):**
5011 daily points, range 2006-04-03 → 2026-08-06, strictly ascending after sort, nav parses to float,
`meta.scheme_category = "Equity Scheme - Value Fund"`, `scheme_type = "Open Ended Schemes"`. ✅ (>1000)

**Track-record gotcha:** many schemes have tiny histories (a dead close-ended fund returned **35** points).
Ratings must enforce a **min track record** filter (plan already specifies this per screen).

---

## Confirmed absences (documents the v1 drops)
Neither payload contains any of: **holdings, portfolio composition, AUM, expense ratio, sector, turnover**
(string-scanned the full history JSON — all False). Holdings/AUM/expense filters are **not implementable** on
these free sources — do not invent endpoints for them (matches plan anti-pattern guards).

---

## ⚠️ Plan-assumption correction (affects Phase 3 + sector screen)
The plan (lines 11, 87) assumed AMFI exposes per-sector categories "Pharma, Banking & Financial Services,
Technology, Infra, FMCG, Energy, PSU…". **It does not.** AMFI has a **single `Sectoral/ Thematic` bucket** —
the specific sector is **not** a data field.

**Consequence:** the sector leaderboard (Phase 3 `sector_rotation_rating`, Phase 6 sector screen) must derive
the sector by **parsing scheme-name keywords** (Pharma/Banking/Technology/Infra/FMCG/Energy/PSU/Consumption/…),
not by grouping on an AMFI category label. Phase 1 `classify_category(scheme_name, amfi_category)` already plans
name-keyword derivation — this is the correct and only path. Fund-name keyword matching will be imperfect
(e.g. "Manufacturing", "Special Opportunities" don't map to a clean GICS sector) → bucket unmatched thematic
funds as `Thematic (unclassified)` rather than forcing a sector.

---

## Direct-Growth identification (for the "rate Direct-Growth only" rule)
No structured plan/option field on either source. A scheme is Direct-Growth iff its `scheme_name` contains
a Direct marker (`Direct`/`DIRECT`) **and** a Growth marker (`Growth`), and does **not** contain an IDCW/Dividend
marker. 620 equity Direct-Growth candidates found by name-match in the mfapi list — ample universe.

## Fetch note
AMFI/mfapi served fine over plain HTTPS; the sandbox lacked a CA bundle so Phase-0 discovery used an unverified
SSL context. **Phase 1 provider must use proper cert verification** (system CA / `certifi`), not disable it.
