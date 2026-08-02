# Plan 04: Recommendation Analyzer — Score-Driven Verdicts, Earnings Signal, Real Data

**Status:** Draft — ready for Phase 1 execution
**Precondition:** none blocking (independent of Plans 01–03; touches `screener/recoanalyzer/*`, `config.yaml` `reco_analyzer` block, and `screener/web/static/reco.html` only)
**Goal:** Stop gating verdicts on stop-loss, replace the "just show a number/Avoid badge" experience with a real 0–100 investment score a layperson can read, add real quarterly-earnings trend to that score, and load two real Google Sheets (a portfolio and an analyst-call tracker) into a clean Recommendation Analyzer, replacing whatever test data is there now.
**Source:** Direct read of `screener/recoanalyzer/{engine.py,repository.py,models.py}`, `screener/recoanalyzer/importer/{sources.py,headers.py,pipeline.py,resolver.py,learning.py}`, `screener/core/{utils.py,risk.py}`, `screener/data/{provider.py,yfinance_provider.py}`, `screener/web/static/reco.html`, `config.yaml`, `tests/test_recoanalyzer.py`, plus live inspection of both source Google Sheets (this session, 2026-08-01). User confirmed 4 scoping decisions below before this plan was written (see Phase 0).

---

## Phase 0: Diagnosis

| plan.txt complaint | Root cause | File(s) |
|---|---|---|
| #1 "Do not consider stoploss in the formula and in recommendations" | `overall` (the weighted score) never uses stop-loss — but `rr` (reward:risk, derived from `eff_stop`) gates verdict tiers (`Strong Buy` needs `rr>=1.5`), `buy_today` (`rr>=1.2`), and 20 of `confidence`'s 100 points. `entry_validation.stop_loss`/`distance_from_stop_pct` are shown to the user. A `"Hit stop loss"` health state is declared but never produced — dead code left behind. | `engine.py:284,290-292,331-336,390-396,464-479`; dead code `engine.py:53`, `reco.html:121` |
| #2 "Why avpid in every recommendation, give a proper score" | `avpid` = typo for **"Avoid"** (confirmed by user). `_verdict()` returns `"Avoid"` for anything scoring `<45` or vetoed — the majority of unscreened external tips. The real 0–100 `overall` score exists but is buried as small text next to a letter grade; the loud element is the red badge. | `engine.py:464-465`; display `reco.html:117-118,215,221` |
| #3 "Include earnings/quarterly/concall in formula" | Quarterly YoY revenue/profit (`_quarterly_language`, real yfinance data) is fetched but only attached as a display-only `quarterly_results` block — never scored. Concall/annual-report summarization (`get_concall_text`/`get_annual_report_text`) is an explicit no-op scaffold (`return None`) with zero providers implementing it — cannot be turned on today regardless of config. | `engine.py:179-190,431-436,557-610`; `screener/data/provider.py:53-72` |
| #4 "UI just shows numbers with small text, too jargon-heavy" | 16-column dense table, all-numeric with 10px headers; a partial `GLOSSARY` already relabels *some* verdict/health strings but every numeric column (score, ATR%, sub-scores, `P(T1)/P(T2)/EV`) is unglossed raw numbers with only hover `title=""` tooltips (invisible on mobile). | `reco.html:178-236` |
| #5 "Two sheets, find tickers, load properly, clear old data" | A real Google-Sheets importer already exists (public export URL, no OAuth) with a fuzzy company→NSE-ticker resolver — but the generic header-auto-detection silently **drops** a column's data when two columns resolve to the same field and the second-comer isn't recorded anywhere (`infer_columns`). One of the two target sheets (portfolio holdings) has exactly this collision. | `importer/headers.py:127-137`; `importer/pipeline.py:60-165` (import machinery, works); `recommendations.json` (the one file to reset) |

### Sheet field mapping (verified by direct download this session)

**Sheet A** — `docs.google.com/spreadsheets/d/12cgALnsMP1x329D1hoEcsiseBDnDQkurnFp-VESNgRU`, tab **Sheet3** — personal portfolio holdings, 12 rows, header at row 10:
`Name | Ticker | Current Price (Rs.) | Avg Buy Price (Rs.) | Returns (%) | Weightage | Shares`
Tickers are already clean bare NSE symbols (`ZOMATO`, `COALINDIA`, `IRFC`, `MEDANTA`, …) — no fuzzy resolution needed. Tabs Sheet1/Sheet2 in the same workbook are unknown content and were not part of the ask.

**Sheet B** — `docs.google.com/spreadsheets/d/1JAUAiA3RkNDn_mWQx9gozllF49qcBhswRBJaxC35T4o`, tab **Sheet1** (`gid=0`) — analyst buy/sell call tracker, ~40 rows in **two stacked tables** (open calls, then a second header row + closed/"Target Achieved" calls) separated by one blank row:
`Stock name | Buy | Sell | Expected Return | Expected Time | Current Rate | Date First Update | AnyOther Update | Target Related Notes`
Only full company names, no ticker column — needs the existing fuzzy resolver.

### User decisions locked in for this plan

1. **"avpid" = "Avoid"** — confirmed.
2. **Stop-loss removal:** verdict tiers and `buy_today` gate purely on the `overall` score (drop the `rr>=X` condition); do **not** rip out `eff_stop`/`rr` internals wholesale — `screener/core/risk.py:116-121` (`RiskEngine.build_portfolio` → `size_position`) genuinely needs a stop-loss value to size positions in `portfolio_fit`, so that computation stays alive internally. It just stops being shown as part of "the recommendation" and stops driving the verdict.
3. **Earnings scope:** add quarterly YoY revenue/profit as a **new 10th scored component** (real data, already fetched). Concall/annual-report analysis is **out of scope** — no provider exists for it; `_active_dimensions()`'s existing `earnings_transcript_summary` dark-flag documentation already explains why, left untouched.
4. **Portfolio holdings → scored recommendations:** Sheet A's 12 holdings get imported as first-class recommendations (`service="My Portfolio"`, `entry`=avg buy price) so they get the same score/verdict as external tips.

**Allowed APIs / tools:** the existing `ImportPipeline`/`GoogleSheetsSource`/`TextSource`/`TickerResolver` (`screener/recoanalyzer/importer/*`) — reuse as-is, no new import mechanism, no new dependency (no `gspread`, no OAuth). `Config.as_dict()` is a generic deep-copy of arbitrary YAML (`screener/config.py:39-40`) — adding a new `reco_analyzer.weights.earnings` key in `config.yaml` is picked up with **no code change** to the `Config` class. **Anti-patterns to avoid:** don't add a database or SQLite (that's an unrelated, unimplemented proposal in `RECOMMENDATION_ARCHITECTURE.md` — different feature, do not touch); don't build a concall/transcript pipeline (no provider exists, scoped out); don't hand-roll a new Google Sheets client.

---

## Phase 1: Score-driven formula — drop stop-loss gating, add earnings component

**Goal:** `overall` and `verdict` never depend on stop-loss; a real quarterly-earnings signal joins the other 9 components.
**Precondition:** none.

### 1.1 — `config.yaml:71-80` — reweight for a 10th component

**Problem:** 9 weights sum to 1.00; there's no `earnings` weight.

**Fix:** scale every existing weight by 0.90 (preserves relative importance) and give the freed 0.10 to `earnings`:
```yaml
# BEFORE (config.yaml:71-80)
  weights:                       # component weights for the overall score
    technical: 0.18
    momentum: 0.14
    volume: 0.08
    relative_strength: 0.10
    fundamentals: 0.14
    volatility: 0.08
    risk: 0.10
    sector: 0.08
    market_compatibility: 0.10

# AFTER
  weights:                       # component weights for the overall score
    technical: 0.16
    momentum: 0.13
    volume: 0.07
    relative_strength: 0.09
    fundamentals: 0.13
    volatility: 0.07
    risk: 0.09
    sector: 0.07
    market_compatibility: 0.09
    earnings: 0.10                # yoy quarterly revenue/profit trend (new)
```
(Sums to exactly 1.00.)

**Verify:** `python -c "import yaml; w=yaml.safe_load(open('config.yaml'))['reco_analyzer']['weights']; assert abs(sum(w.values())-1.0)<1e-9, w"`

### 1.2 — `engine.py:238-268` — compute and score the earnings component

**Problem:** quarterly data is fetched only at the end of `_analyze_one` (`engine.py:431-436`), for display, never scored.

**Fix:** move the fetch earlier (once — no duplicate call), score it, add it to `components`:
```python
# BEFORE (engine.py:238-268), component scores block ends at line 246, then weights/components at 255-268
        r_score, r_reasons = risk_quality_score(df, snap, cfg)
        fq = feats.get("fundamental_quality")
        f_score = fq["score"] if fq else 50.0
        ...
        w = {k: float(v) for k, v in ra.weights.as_dict().items()}
        components = {
            "technical": round(t_score, 1),
            ...
            "market_compatibility": round(compat, 1),
        }

# AFTER
        r_score, r_reasons = risk_quality_score(df, snap, cfg)
        fq = feats.get("fundamental_quality")
        f_score = fq["score"] if fq else 50.0
        ...
        qr = None
        if dims["analysis_quarterly_results"]["enabled"]:
            qr = _quarterly_language(self.stack.primary.get_quarterly_financials(rec.symbol))
        e_score = _earnings_trend_score(qr)

        w = {k: float(v) for k, v in ra.weights.as_dict().items()}
        components = {
            "technical": round(t_score, 1),
            ...
            "market_compatibility": round(compat, 1),
            "earnings": round(e_score, 1),
        }
```
Add the helper near `_quarterly_language` (module level, `engine.py` around line 555):
```python
def _earnings_trend_score(qr: dict | None) -> float:
    """0-100 from YoY quarterly revenue/profit trend. Neutral 50 when the
    flag is off, the provider lacks the capability, or data is thin —
    same fallback pattern as the fundamentals/sector components."""
    if not qr:
        return 50.0
    pcts = [p for p in (qr.get("revenue_yoy_pct"), qr.get("profit_yoy_pct")) if p is not None]
    if not pcts:
        return 50.0
    return _clamp(50 + (sum(pcts) / len(pcts)) * 2)  # +/-25% yoy -> +/-50 pts from neutral
```
Then delete the now-duplicate fetch at the bottom and reuse `qr`:
```python
# BEFORE (engine.py:431-436)
        if dims["analysis_quarterly_results"]["enabled"]:
            qr = _quarterly_language(
                self.stack.primary.get_quarterly_financials(rec.symbol)
            )
            if qr:
                result["quarterly_results"] = qr

# AFTER
        if qr:
            result["quarterly_results"] = qr
```
Also add a reason line to `component_reasons` (`engine.py:355-371`) so the "why" text isn't silent for the new component:
```python
"earnings": ([qr["summary"]] if qr else ["quarterly data unavailable — neutral 50"]),
```

**Verify:** `tests/test_recoanalyzer.py` — add a case with a mocked provider returning `get_quarterly_financials` data with clear YoY growth; assert `a["scores"]["components"]["earnings"] > 50` and it appears in `factor_contributions`. Existing tests must still pass — `python -m pytest tests/ -v`.

### 1.3 — `engine.py:390-396,464-479` — verdict/`buy_today` gate on score only

**Problem:** `Strong Buy` requires `rr>=1.5`; `buy_today` requires `rr>=1.2` — both stop-loss-derived.

**Fix:** drop the `rr` conditions; keep everything else (`in_zone`, `compat`, entry-zone checks are about price positioning and regime fit, not stop-loss):
```python
# BEFORE (engine.py:390-396)
                "buy_today": bool(
                    in_zone
                    and overall >= float(ra.min_score_buy)
                    and compat >= 50
                    and not target_hit
                    and rr >= 1.2
                ),

# AFTER
                "buy_today": bool(
                    in_zone
                    and overall >= float(ra.min_score_buy)
                    and compat >= 50
                    and not target_hit
                ),
```
```python
# BEFORE (engine.py:466-472), inside _verdict()
        if (
            overall >= float(ra.min_score_strong_buy)
            and in_zone
            and compat >= 60
            and rr >= 1.5
        ):
            return "Strong Buy"

# AFTER
        if (
            overall >= float(ra.min_score_strong_buy)
            and in_zone
            and compat >= 60
        ):
            return "Strong Buy"
```
`_verdict()`'s `rr` parameter becomes unused — drop it from the signature and its call site (`engine.py:322-324`); `rr` itself stays a local variable in `_analyze_one` (still needed for `entry_validation.reward_risk` / portfolio sizing context, see 1.4).

**Verify:** `tests/test_recoanalyzer.py::test_*` verdict assertions (`Expired`, `Too Late` at lines 141,149) are health-driven, not `rr`-driven — must still pass unchanged. Add one new case: a recommendation with `overall>=80`, in zone, `compat>=60`, but a very tight/no stop-loss (previously would have failed the `rr>=1.5` gate) — assert it now gets `"Strong Buy"`.

### 1.4 — `engine.py:331-336` — confidence formula drops the `rr` term

**Problem:** 20 of `confidence`'s 100 points come from `min(rr/3,1.0)*20`.

**Fix:** redistribute those 20 points into the two remaining terms (40→50 each) rather than shrinking the scale:
```python
# BEFORE (engine.py:331-336)
        confidence = round(
            (sum(1 for v in components.values() if v >= 60) / len(components)) * 40
            + overall / 100 * 40
            + min(rr / 3, 1.0) * 20,
            1,
        )

# AFTER
        confidence = round(
            (sum(1 for v in components.values() if v >= 60) / len(components)) * 50
            + overall / 100 * 50,
            1,
        )
```

**Verify:** `confidence` stays in `[0,100]` — add an assertion in `tests/test_recoanalyzer.py` if none exists.

### 1.5 — `engine.py:52-61` — remove the dead `"Hit stop loss"` health state

**Problem:** declared in `HEALTH_ORDER` but no branch in the health-assignment `if/elif` chain (`engine.py:300-319`) ever produces it — confirmed dead.

**Fix:**
```python
# BEFORE (engine.py:52-61)
HEALTH_ORDER = [
    "Hit stop loss",
    "Already achieved target",
    ...

# AFTER
HEALTH_ORDER = [
    "Already achieved target",
    ...
```
**Verify:** `grep -rn "Hit stop loss" screener/` returns nothing after this fix + Phase 3's `reco.html` cleanup.

**Note — what does NOT change in this phase:** `eff_stop` (`engine.py:284`), `rr` (`engine.py:292`), and `entry_validation.stop_loss`/`distance_from_stop_pct`/`reward_risk` (`engine.py:384-388`) stay in the code and in the JSON API response — `_portfolio_fit` (`engine.py:483-554`) reads `entry_validation.stop_loss` to size positions via `RiskEngine.build_portfolio` → `size_position` (`screener/core/risk.py:116-121`), which requires a stop-loss to do risk-based sizing. Removing it there would break portfolio construction for no benefit — it is no longer part of "the formula" or "the recommendation" the user sees; Phase 3 hides these fields from the UI table specifically.

### Verification Checklist — Phase 1
- [ ] `python -c "..."` weight-sum check (1.1) passes
- [ ] New `earnings` component appears in `scores.components` and `factor_contributions` for a symbol with quarterly data
- [ ] `earnings` defaults to `50.0` when `analysis_quarterly_results` flag is off (toggle it off in test config, assert)
- [ ] `Strong Buy`/`buy_today` no longer reference `rr` — grep `engine.py` for `rr >=` returns nothing
- [ ] `grep -rn "Hit stop loss" screener/` → no hits
- [ ] `python -m pytest tests/ -v` — 0 new failures

---

## Phase 2: Load the two real sheets, drop the old data

**Goal:** `recommendations.json` starts clean, then holds the 12 real portfolio holdings + the real analyst calls from Sheet B, correctly ticker-resolved.
**Precondition:** Phase 1 optional but recommended first (so first analysis run already reflects the new formula).

### 2.1 — `importer/headers.py:127-137` — fix silent column-drop

**Problem:** when a header's inferred `target` field is already claimed by an earlier column, the row is silently dropped — not even recorded as `unknown`/metadata. Confirmed to hit Sheet B's `"Target Related Notes"` column (word `"target"` resolves to the field already claimed by the `"Sell"` column) and, more importantly, Sheet A's `"Avg Buy Price (Rs.)"` column (word `"price"`/`"buy"` resolves to `entry`, already claimed by the earlier `"Current Price (Rs.)"` column) — real data loss on both target sheets, not hypothetical.

**Fix:**
```python
# BEFORE (importer/headers.py:132-136)
        if target and target not in field_map:
            field_map[target] = idx
        elif target is None:
            unknown.append((idx, str(raw).strip()))

# AFTER
        if target and target not in field_map:
            field_map[target] = idx
        elif target is None or target in field_map:
            unknown.append((idx, str(raw).strip()))
```
This is a general correctness fix (benefits any future import, not just these two sheets) — a column that would have been silently discarded is now preserved as metadata instead.

**Verify:** new case in `tests/test_importer.py` — a header row with two columns that both resolve to `entry` (e.g. `"Current Price", "Avg Buy Price"`); assert the second column's values land in each row's `metadata` dict instead of vanishing.

### 2.2 — Reset old Recommendation Analyzer data

**Problem:** `recommendations.json` (project root, gitignored, the live store read by `RecommendationRepository`) holds whatever test/sample data exists today.

**Fix:** truncate to the same empty shape `RecommendationRepository._load()` already falls back to when the file is missing:
```bash
echo '{"recommendations": {}, "last_analysis": null, "last_analyzed_at": null}' > recommendations.json
rm -f recommendations.json.lock   # lock handle only, regenerates automatically
```
**Do not delete** `recommendations_fixed.json` as part of this automated step — confirmed via `git ls-files` + full-repo grep that no code path reads it (it's an inert, git-tracked leftover), but it's tracked history someone may have committed intentionally; call it out to the user for a manual decision rather than deleting silently.
Optionally clear `.state/import_learning.json` (learned company-alias/column mappings) for a fully fresh import — its own docstring says it's designed to be user-resettable — but this is not required for a clean recommendations slate.

**Verify:** `GET /api/reco/state` (or `screener reco list`) returns zero recommendations.

### 2.3 — Import Sheet B (analyst calls) via the existing importer, unchanged

**Problem/context:** generic header inference already works for this sheet (`Buy`→`entry`, `Sell`→`target` exact alias, `Stock name`→`stock` exact alias, `Expected Time`→`horizon` exact alias, `Date First Update`→`date` via word-fallback) — no code change needed beyond 2.1's bugfix for the `"Target Related Notes"` column.

**Steps (via the existing `/reco` UI or CLI — no new code):**
1. `screener reco preview "https://docs.google.com/spreadsheets/d/1JAUAiA3RkNDn_mWQx9gozllF49qcBhswRBJaxC35T4o/edit?gid=0#gid=0" --service "Analyst Calls"` (or the UI's `gs-url` field + `imp-service`).
2. Expect ~40 rows. **Known review items, not bugs:**
   - The sheet has a second literal header row (`"Stock name,Buy,Sell,..."`) before the "Target Achieved" block — it will parse as a bogus data row (company="Stock name"); mark it `user_action=skip` in the preview UI/CLI.
   - A handful of `REQUIRES_REVIEW` rows are expected for entries the fuzzy resolver can't confidently place against the NSE-500 universe (e.g. `"Nippon India ETF Nifty Next 50 Junior BeES"` is an ETF, not a Nifty-500 constituent) — type the correct symbol manually per the existing review flow, or skip.
   - Rows with a blank `Buy` price (e.g. `"Tata Motors Ltd"` in the closed-calls block) come back `PARTIAL` — the pipeline already handles this by falling back to price-on-recommendation-date; this is expected, not an error.
   - Duplicate rows across the two stacked tables (same company + same `Date First Update`, e.g. `"Angel One Ltd"`, `"Tata Power Company Ltd"`) are auto-caught by the pipeline's `seen_ids` de-dup — no action needed.
3. `screener reco import <same-url> --service "Analyst Calls"` (or "Import selected rows" in the UI) to commit.

**Verify:** `report.rows_valid + rows_with_warnings + rows_partial` importable rows actually land in `recommendations.json` under `service="Analyst Calls"`; `ticker_resolution_success_pct` from the preview report should be high (>85%) after manual review of the ETF-type edge cases.

### 2.4 — Import Sheet A / Sheet3 (portfolio holdings) as normalized JSON

**Problem/context:** the sheet's own headers collide even after 2.1's fix (`"Current Price"` still wins the `entry` slot over `"Avg Buy Price"` by column order, since both plausibly mean "entry" to the generic word-fallback) — and semantically we want `entry` = avg buy price (cost basis), not the current market price the engine already fetches live. Rather than fighting the generic header heuristic on an inherently ambiguous two-price-column sheet, build the row data directly in the pipeline's canonical field vocabulary and import via the existing JSON/clipboard path (`TextSource`, `screener/recoanalyzer/importer/sources.py:134-153`) — this reuses the exact same resolver/validation/commit machinery, it just skips header-guessing because the field names are already canonical.

**Fix — construct once, from the 12 already-verified rows (Ticker, Name, Avg Buy Price, Shares, Weightage):**
```python
import json
holdings = [
    {"service": "My Portfolio", "symbol": "ZOMATO", "stock": "Zomato Ltd",
     "rec_type": "hold", "entry": 194.37, "quantity": 10, "weight": 1.73,
     "notes": "Portfolio holding — 10 shares, avg buy Rs 194.37"},
    # ... one dict per row from Sheet3 (Ticker, Name, Avg Buy Price (Rs.), Shares, Weightage) ...
]
print(json.dumps({"recommendations": holdings}))
```
Feed the resulting JSON through the same import path as any pasted JSON: `screener reco preview - --format json` (stdin) or the UI's paste box with format `JSON`, then commit. `date` is intentionally omitted (`"unknown"`) — the sheet gives no acquisition date, so `timeline.age_days`/`current_gain_pct` will read from "today" rather than a real purchase date; call this limitation out in the UI copy if it matters later (out of scope here, since no date exists to import).

**Verify:** all 12 symbols resolve at `status="resolved"` with `confidence=100` (exact NSE ticker match, no fuzzy matching needed); `recommendations.json` contains 12 records under `service="My Portfolio"`.

### Verification Checklist — Phase 2
- [ ] `tests/test_importer.py` new dual-entry-column case passes
- [ ] `recommendations.json` reset to empty before import (2.2)
- [ ] Sheet B: all non-skipped rows imported under `service="Analyst Calls"`, duplicate/header-echo rows excluded
- [ ] Sheet A: 12 holdings imported under `service="My Portfolio"` with `entry` = avg buy price (not current price)
- [ ] `POST /api/reco/analyze` runs clean over the combined ~40–50 recommendations with no `status:"error"` rows beyond genuine no-market-data cases
- [ ] `python -m pytest tests/ -v` — 0 new failures

---

## Phase 3: Plain-language UI

**Goal:** the default view is score + one-word verdict + a one-line plain-English reason + prices — everything else (sub-scores, contributions, `P(T1)/P(T2)/EV`, ATR%) moves behind a "details" disclosure. No stop-loss/reward-risk numbers on screen (Phase 1's decision).
**Precondition:** Phase 1 (new `earnings` component + score-only verdict) so the UI reflects the final formula.

### 3.1 — `reco.html:117-121` — retire the dead health class + broaden the glossary

```javascript
// BEFORE (reco.html:119-121)
const HEALTH_CLASS = {'Improved':'g','Still attractive':'g','Neutral':'n',
  'Deteriorated':'r','Expired':'r','Already achieved target':'b',
  'Hit stop loss':'r','Too extended':'a'};

// AFTER
const HEALTH_CLASS = {'Improved':'g','Still attractive':'g','Neutral':'n',
  'Deteriorated':'r','Expired':'r','Already achieved target':'b','Too extended':'a'};
```
Extend `GLOSSARY.verdict`/`GLOSSARY.health` (`reco.html:125-136`) to cover every remaining value, not just some (currently `'Strong Buy'`, `'Buy'`, `'Avoid'`, `'Expired'`, `'Improved'`, `'Neutral'` fall through to their raw jargon-free-enough English already — only add glosses where the raw word is still confusing, e.g. none strictly required here since the harder ones are already covered; verify by eye once 3.2 ships).

### 3.2 — `reco.html:178-236` — restructure the row from "16 numeric columns" to "score card + optional details"

**Problem:** every sub-score, ATR%, and `P(T1)/P(T2)/EV` renders as raw small-font numbers by default.

**Fix:** collapse the table to the columns a layperson reads at a glance, move the rest behind a native `<details>` (zero new JS, matches Plan 02's established pattern of preferring `<details>/<summary>` over custom JS toggles):
```javascript
// BEFORE (reco.html:199-202) — 16 columns
    const cols = [['rank','#'],['service','Service'],['symbol','Stock'],['score','Grade'],
      ['risk','Volatility %'],['expret','Exp. return %'],['compat','Market fit'],
      ['trend','Trend'],['mom','Mom'],['age','Age(d)'],['entry','RecEntry'],
      ['current','Now'],['dist','vs entry %'],['prog','Target progress %'],['health','Health'],['verdict','Verdict']];

// AFTER — primary columns only; drop stop-loss/reward-risk entirely (never shown),
// drop raw sub-scores from the default row (moved into <details> below)
    const cols = [['rank','#'],['symbol','Stock'],['score','Score'],
      ['expret','Potential upside %'],['current','Price now'],['dist','vs your entry %'],
      ['health','Status'],['verdict','What to do']];
```
Row markup: make the score itself the loud element (was small text next to the letter grade), and push the technical jargon into a `<details>` per row instead of an always-visible `.reasons` sub-row:
```javascript
// BEFORE (reco.html:215) — score is the small text, grade is loud
<td><b style="font-size:15px">${x.grade||'—'}</b> <span class="reasons">${fmt(x.score)}</span></td>

// AFTER — score is the loud element; grade becomes a small annotation
<td><b style="font-size:20px">${fmt(x.score)}</b> <span class="reasons">${x.grade||'—'}</span></td>
```
```javascript
// BEFORE (reco.html:224-235) — always-visible sub-row with raw contributions + P(T1)/P(T2)/EV
if (x.r) {
  const ev = x.r.historical_evidence;
  const contrib = Object.entries(x.r.scores.factor_contributions)
    .map(([k,v])=>`${componentLabel(k)} ${v}`).join(' · ');
  const reasons = reasonText((x.r.component_reasons.technical||[]).concat(x.r.component_reasons.market_compatibility||[]).join(' · '));
  h += `<tr><td></td><td colspan="17" class="reasons">
    contributions: ${contrib}<br>
    ${reasons}
    ${ev&&ev.calibrated?`<br>evidence (${ev.note}): P(T1) ${ev.p_t1_pct}% · P(T2) ${ev.p_t2_pct}% · EV ${ev.ev_pct>=0?'+':''}${ev.ev_pct}%`:''}
    ${x.r.risk_metrics.risk_vetoes.length?`<br><span style="color:var(--amber)">flags: ${reasonText(x.r.risk_metrics.risk_vetoes.join('; '))}</span>`:''}
  </td></tr>`;
}

// AFTER — plain-language reason always visible; the numeric breakdown behind <details>
if (x.r) {
  const reasons = reasonText((x.r.component_reasons.technical||[]).concat(x.r.component_reasons.market_compatibility||[]).join(' · '));
  const contrib = Object.entries(x.r.scores.factor_contributions)
    .map(([k,v])=>`${componentLabel(k)} ${v}`).join(' · ');
  const ev = x.r.historical_evidence;
  h += `<tr><td></td><td colspan="8" class="reasons">
    ${reasons}
    ${x.r.risk_metrics.risk_vetoes.length?`<br><span style="color:var(--amber)">flags: ${reasonText(x.r.risk_metrics.risk_vetoes.join('; '))}</span>`:''}
    <details><summary>Show score breakdown</summary>
      contributions: ${contrib}
      ${ev&&ev.calibrated?`<br>historically similar setups: hit first target ${ev.p_t1_pct}% of the time, hit second target ${ev.p_t2_pct}% of the time, average result ${ev.ev_pct>=0?'+':''}${ev.ev_pct}%`:''}
    </details>
  </td></tr>`;
}
```
(`P(T1)/P(T2)/EV` relabeled to plain English even inside the details disclosure — no reason to keep the statistical shorthand once it's not competing for space.)

**Verify — manual, in-browser (project convention: verify UI changes in the running app, not just tests):** run the local web server, load `/reco` with the Phase-2 imported data, confirm: (a) no stop-loss/reward-risk number appears anywhere on the page, (b) the score is the largest, first-read number per row, (c) `<details>` correctly expands/collapses the technical breakdown, (d) sorting (`sortBy`) still works against the trimmed `cols` array.

### Verification Checklist — Phase 3
- [ ] `grep -n "stop_loss\|reward_risk" screener/web/static/reco.html` → no hits
- [ ] `grep -n "Hit stop loss" screener/web/static/reco.html` → no hits
- [ ] Manual browser check of `/reco` against Phase-2 data: score is the loudest number, verdict reads in plain English, details disclosure works
- [ ] Existing sort-by-column behavior unaffected for the columns that remain

---

## Phase 4: Final Verification

1. `python -m pytest tests/ -v` — full suite green, 0 regressions from Phases 1–3.
2. `grep -rn "Hit stop loss" screener/` and `grep -rn "rr >= " screener/recoanalyzer/engine.py` — both empty.
3. `python -c "import yaml; w=yaml.safe_load(open('config.yaml'))['reco_analyzer']['weights']; assert abs(sum(w.values())-1.0)<1e-6"` — weights still sum to 1.0.
4. Fresh end-to-end run: reset `recommendations.json` (2.2) → import Sheet B (2.3) → import Sheet A (2.4) → `POST /api/reco/analyze` → load `/reco` in a browser and visually confirm Phase 3's simplified card view with real data, including at least one `"Strong Buy"`/`"Buy"` and one `"Avoid"` verdict driven purely by score (no stop-loss involved).
5. Confirm `recommendations_fixed.json` disposition was explicitly decided by the user (kept or deleted) rather than silently left as an inert leftover.
