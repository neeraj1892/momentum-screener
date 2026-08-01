# Plan 03: UX Clarity — Honest Regime Display, Every-Regime Picks, Scan History & Earnings Datasource

**Status:** Draft — ready for Phase 1 execution
**Precondition:** Plan 01 complete (179/180 green, `experimental.*` flag pattern in place). Plan 02 partially applied — `index.html` already has the Sanzo Wada palette + native `<details>` disclosure + poll guard + typed `StateOut`/`RecoStateOut`; `reco.html` has **only** the palette (its IA/readability redesign was explicitly deferred by Plan 02 and is picked up here).
**Goal:** Make the dashboard *honest and legible to a non-expert*: show the auto-detected regime as its own thing separate from a user override (with a warning when they differ), show both momentum and value picks for every regime with plain-language reasons, surface the scan history that is already being written to disk, translate the analyzer's jargon to layman terms with tooltips, redesign cross-page navigation, and scaffold an earnings/results analysis datasource behind a feature flag.
**Source (this session, 2026-08-01):** Direct read of `screener/web/{app.py,static/index.html,static/reco.html}`, `screener/registry.py`, `screener/pipeline.py:296-312`, `README.md`; three Explore-agent surveys of `regime.py`/`core/regime_engine.py`/`pipeline.py` (regime flow), `history.py`/`web/state.py`/`paths.py` (scan storage), `data/*`/`fundamentals/*`/`recoanalyzer/engine.py` (fundamentals + analyzer jargon). Every file:line below is from those reads — re-open the cited lines before editing; a few line numbers will have drifted if earlier phases already landed.

---

## Phase 0: Diagnosis (root causes, cited)

| # | User-reported issue | Root cause | File:line |
|---|---|---|---|
| 1 | Auto-detected regime not shown properly / not separate from user choice; nav info scattered | `run_scan` computes the detected regime (`assess_regime`, `pipeline.py:116`) then the user override **overwrites `label`+`mode` in place** (`pipeline.py:118-126`), discarding the detected values. Only one merged `regime` dict reaches `state`/API/UI. The UI crams regime + both timestamps + scan-state into one `#meta` string | `pipeline.py:116-128`; `index.html:212-217,51` |
| 2 | User-selected regime should update picks **and warn** it's not the auto-detected one | The override does drive picks (`mode` flows to strategy select at `pipeline.py:224`), but because the detected regime is destroyed, the UI has nothing to compare against, so no "you overrode the market" warning is possible | `pipeline.py:118-126,224`; `index.html:414-418` |
| 3 | Show momentum **and** value picks for every regime + empty states + plain reasons | Default scan runs **exactly one** strategy — `all_strategies.get(result.regime["mode"])` (`pipeline.py:224`) — momentum XOR value. Both only run under the off-by-default orchestration flag. UI renders one flat picks list with jargon-only `.reasons` | `pipeline.py:224`; `strategies/momentum.py:132`, `strategies/value.py:97`; `index.html:254-283` |
| 4 | Make strategy/invest analysis understandable in layman terms | Analyzer emits quant jargon verbatim: verdicts (`Too Late`, `Wait for Pullback`), health (`Too extended`, `Deteriorated`), components (`market_compatibility`, `relative_strength`), reasons (`ADX confirms trend strength`, `distribution days`, `MFE/MAE`) | `recoanalyzer/engine.py:257-260,325-345`; `scoring/scorer.py:30-135`; `filters/risk.py:29-102` |
| 5 | Everything reads like fine print; add tooltips to columns/scores | Body/reason text at 11–12px `--dim`; 16-column comparison table in `reco.html` with cryptic headers (`Compat`, `TgtProg%`, `ExpRet%`) and **zero** tooltips anywhere | `reco.html:20,22,32,40,163-166`; `index.html:257,285-311` |
| 6 | Regime scan status (scanning/scanned/not available + reason) + keep & reuse scan history | Full scan history **is already written** on every scan — `JsonScanRegistry.save_scan(result, cfg)` at `pipeline.py:311` → `.state/scan_registry.json` (`registry.py:47-67`: id, timestamp, config_hash, regime, candidates, errors). There is **no read/query API and no UI** over it. `state`/`ui_state.json` keeps only the latest scan (`state.py:103-108`). Label namespaces differ: auto `"Bull / Low"` vs override `"strong bull"` | `registry.py:47-67`; `pipeline.py:311`; `state.py:103-108` |
| 7 | Redesign to-and-fro navigation between recommendation ↔ analysis pages | Navigation is a single inline text link each way (`index.html:50`, `reco.html:55`); no persistent header/tab bar, no active-page indication | `index.html:50`; `reco.html:55` |
| 8 | Add concall / quarterly / annual-results analysis? | Repo is price-only: yfinance `.download` + `.info` (`yfinance_provider.py:67,86`); **no** access to `.quarterly_financials`/transcripts/annual text (grep-confirmed). Clean seams exist: `MarketDataProvider` capability system (`data/provider.py:21-39`, `PROVIDER_REGISTRY` `providers.py:22-42`) + `experimental.*` flag (`config.yaml:36`, gated at `pipeline.py:167`) + `reco_analyzer.flags.analysis_*` auto-on-with-capability (`config.yaml:64-68`, `engine.py:107-123`) | `data/provider.py:21-39`; `config.yaml:36,64-68`; `earnings.py:4-5` |

**Allowed APIs / mechanisms (reuse — do not reinvent):**
- FastAPI `response_model` (already used, `app.py:63-84`) — extend the existing Pydantic models, don't add new frameworks.
- `JsonScanRegistry` + `.state/scan_registry.json` (already written every scan) — add a **read** method, don't build a second store.
- `paths.file_lock` / `atomic_write_json` (`paths.py:29-66`) — for any new write.
- Native HTML `<details>/<summary>` (already the disclosure idiom in `index.html`) and the native `title=""` attribute for tooltips — **zero JS, zero tooltip library**.
- Capability flags (`PROVIDER_REGISTRY`, `_active_dimensions` `engine.py:107-123`) + `experimental.*` gate — the documented, test-covered way to add a datasource dark-by-default.
- Existing `--green/--red/--amber/--accent` tokens and `.badge`/`.reasons`/`.empty` classes — restyle, don't add new color meanings.

**Anti-patterns to avoid:** no new JS framework / build step / CSS framework; no second scan store when `scan_registry.json` exists; no new locking primitive; no LLM client or scraping dependency added in this plan (Phase 5 scaffolds the seam only, OFF); no new color hue beyond the 4 tokens; do not "fix" the orchestration flag path — leave `experimental.strategy_orchestration` untouched.

**Ordering rationale (dependency-first):** Phases 1–3 are backend-root-cause + the UI that depends on them (1 and 2 share the same pipeline root cause, so they're one phase). Phase 4 is pure frontend clarity/nav and depends on nothing. Phase 5 is an independent, flag-gated feature. Run 1→3 in order; 4 and 5 can run in parallel with each other.

---

## Phase 1: Honest regime — separate auto-detected from user-selected (issues 1 & 2)

**Goal:** The pipeline preserves the auto-detected regime as its own field even when the user overrides; the dashboard shows the detected regime under its own heading, shows the user's override separately, and warns when picks are based on an override instead of the detected market. De-clutter the scattered `#meta` line into a labeled status strip.
**Verify:** `python -m pytest tests/ -v` (no regressions) + per-step checks. Add one pipeline test for the new field.

### 1.1 — `pipeline.py:116-128` preserve the detected regime (root cause)

**Problem:** `assess_regime` runs first (`:116`) but override mutates `label`/`mode` on the same dict (`:118-126`), so the detected regime is gone before `result.regime` is set (`:128`).

**Fix — keep the detected dict intact, apply the override to a copy, expose both:**
```python
# BEFORE (pipeline.py:116-128, abridged)
old_regime = assess_regime(benchmark, cfg, breadth)
if regime_override:
    old_regime = dict(old_regime)
    old_regime["label"] = regime_override.lower()
    old_regime["mode"] = "momentum" if regime_override.lower() in ("bull","caution") else "value"
    old_regime.setdefault("notes", []).append(f"Regime overridden by user to: {regime_override}")
result.regime = old_regime

# AFTER
detected_regime = assess_regime(benchmark, cfg, breadth)   # never mutated
effective_regime = detected_regime
if regime_override:
    effective_regime = dict(detected_regime)
    effective_regime["label"] = regime_override.lower()
    effective_regime["mode"] = "momentum" if regime_override.lower() in ("bull","caution") else "value"
    effective_regime.setdefault("notes", []).append(f"Regime overridden by user to: {regime_override}")
result.regime = effective_regime
result.detected_regime = detected_regime          # NEW
result.regime_overridden = bool(regime_override)  # NEW convenience flag
```
Add `detected_regime: dict | None = None` and `regime_overridden: bool = False` to the `ScanResult` dataclass (find its definition near the top of `pipeline.py` — read it before editing). **Note the pre-existing bug to leave alone unless trivial:** `assess_regime` drops `confidence`/`transition_probability` from the 7-class engine (Explore finding), so downstream `confidence` fallbacks are always defaults — out of scope here, do not chase it.

**Verify:** `tests/test_pipeline_regime.py::test_override_preserves_detected` — call `run_scan(..., regime_override="Bear")` with a stub benchmark that detects Bull; assert `result.detected_regime["label"]` is the detected (bull-ish) value, `result.regime["label"]=="bear"`, `result.regime_overridden is True`.

### 1.2 — persist and expose both regimes (`state.py` + `app.py`)

**Problem:** `set_picks(picks, regime=...)` stores one regime (`state.py:103-108`); `StateOut` exposes one `regime` (`app.py:63-78`).

**Fix:** thread `detected_regime`/`regime_overridden` through:
- `web/app.py:142` — `state.set_picks(picks, regime=result.regime, detected_regime=result.detected_regime, overridden=result.regime_overridden)`.
- `state.py:103-108` — store `_data["detected_regime"]` and `_data["regime_overridden"]` alongside the existing keys.
- `app.py:63-78` — extend `StateOut`: add `detected_regime: RegimeOut | None = None` and `regime_overridden: bool = False` (reuse the existing `RegimeOut` model at `app.py:63`).

**Verify:** `GET /api/state` via `TestClient` after a stubbed override scan returns both `regime` and `detected_regime`; `/openapi.json` shows the two new fields.

### 1.3 — `index.html` dedicated regime panel + de-scattered status strip

**Problem:** regime + both timestamps + scan-state are concatenated into one `#meta` string (`:212-217`); the override `<select>` (`:56-70`) gives no feedback about detected-vs-chosen.

**Fix (frontend only, reuse existing classes):**
- Replace the single `#meta` line with a small labeled strip — each datum in its own `<span>` with a `title=` tooltip, e.g. `Positions checked · Last scan · Scan state` as separate cells (use existing `.sub`/`.reasons` styling, a flex row with gaps — same idiom as `.bar`).
- Add a **Market regime** panel above "Latest top picks":
  - Line 1 (heading): **Auto-detected regime** — `detected_regime.trend_regime` + `vol_regime`, with breadth and a plain-language one-liner (map: Strong Bull/Bull → "Uptrend — momentum favored"; Sideways/Correction → "Choppy — be selective"; Bear → "Downtrend — value/defensive favored"). Tooltip on the heading explaining what regime means in one sentence.
  - Line 2: **Your selection** — the dropdown (moved here from the action bar, it's a regime control not an action). Default label "Auto-detect (follow the market)".
  - When `regime_overridden` is true **and** the chosen mode differs from the detected mode, render a `--amber` warning banner: *"Picks below are forced to your selected regime (X). This is NOT what the market is currently showing (auto-detected: Y). Switch to Auto-detect to follow the market."* Reuse the existing amber inline style (e.g. `style="color:var(--amber)"` as at `index.html:269`).
- `load()` (`:210-225`): read `s.detected_regime`, `s.regime_overridden`, render the panel; drop the `reg` string concatenation.

**Verify:** load `/`; with Auto-detect selected the panel shows the detected regime and no warning; pick "Bear" from the dropdown, run scan, confirm the amber warning appears and names both regimes; the status strip shows the three timestamps/states visually separated.

**Verification checklist (end of Phase 1):**
- [ ] `result.detected_regime` survives an override (unit test green)
- [ ] `/api/state` + `/openapi.json` expose `detected_regime`, `regime_overridden`
- [ ] Regime panel shows auto-detected regime as its own heading with plain-language meaning
- [ ] Override that changes mode shows the amber "not the detected market" warning
- [ ] Status strip is visually separated (no single crammed line)
- [ ] `pytest tests/ -v` — 0 new failures

---

## Phase 2: Momentum **and** value picks for every regime, with plain reasons (issue 3)

**Goal:** Every scan produces both momentum and value candidates (regime still decides *ranking emphasis*, not *which single list exists*); the UI shows two labeled sections with explicit empty states and a plain-language "why this was picked" for each, plus column tooltips.
**Precondition:** Phase 1 landed.
**Verify:** scan output contains both modes; empty state renders when one mode has no qualifiers.

### 2.1 — `pipeline.py:224` run both strategies, not the mode-selected one

**Problem:** `strat = all_strategies.get(result.regime.get("mode","momentum"))` selects a single strategy.

**Fix (lazy, no orchestration flag):** evaluate both `momentum` and `value` strategies over the already-computed feature set and concatenate, tagging each candidate's `mode` (already set inside each strategy — `momentum.py:132`, `value.py:97`). Keep the regime's `mode` as a **sort/emphasis** hint (put the regime-favored mode first), not a filter. Roughly:
```python
wanted = ("momentum", "value")
result.candidates = []
for name in wanted:
    strat = all_strategies.get(name)
    if strat is None:
        continue
    result.candidates.extend(strat.evaluate(...))   # match the existing evaluate(...) call signature at :224 exactly
# stable: regime-favored mode ranks first, then by score
favored = result.regime.get("mode", "momentum")
result.candidates.sort(key=lambda c: (c.get("mode") != favored, -float(c.get("score", {}).get("total", 0))))
```
**Before editing:** read the exact `evaluate(...)` call and the surrounding top-N truncation (`cfg.scoring.top_n`, used at `:305`) — apply top-N **per mode** so one mode can't starve the other. **Cost note:** both strategies score the same pre-computed features, so this is cheap — no second data fetch. **Correctness note:** the value strategy self-disables without `fundamentals_basic`; yfinance supplies it, but keep the empty-state path (2.3) for when it's dark. `ponytail:` per-mode top-N is a simple slice; revisit only if picks-per-mode needs to be independently configurable.

**Verify:** `tests/test_pipeline_both_modes.py` — a scan on a stub universe yields candidates with `mode=="momentum"` **and** `mode=="value"` present (given fundamentals available); favored mode sorts first.

### 2.2 — keep the day-trade / history record paths intact

`web/app.py:139-147` strips `snapshot` and records to `PickHistory`. No change needed — records now include both modes automatically. (Issue 6 dedup interaction: `PickHistory` key is `source:symbol:as_of` — a stock qualifying in both modes the same day keeps only the first; acceptable, note it, don't fix here.)

### 2.3 — `index.html:254-283` split picks into Momentum / Value sections with reasons + tooltips

**Problem:** one flat `renderPicks` list, jargon-only `.reasons`, no empty states per category.

**Fix (frontend only):**
- Split rendering by `p.mode` into two labeled blocks: **Momentum picks** and **Value picks**, each its own `<table>` under an `<h2>`.
- Each block **always renders**; when a mode has zero picks show the existing `.empty` panel with a plain reason, e.g. *"No value picks this scan — either no stock is cheap enough on the quality/valuation screen right now, or fundamentals data is unavailable."* (momentum equivalent for its case).
- Add a plain-language **"Why picked"** line as the first thing inside each pick's `<details>` (before the existing `factorLine/evLine/tqsLine`), composed from `p.explanation.why_selected` already present (`:275`) but prefixed with a one-sentence lead the layperson reads first, e.g. Momentum → *"This stock is trending up strongly and outperforming the market."*; Value → *"This stock looks cheap relative to its quality and financials."* Derive the lead from `p.mode`.
- Add `title=` tooltips to every column header in the picks table (`Grade`, `Buy zone`, `Stop`, `T1 / T2`, `Upside`, `R:R`, `Exit window`) — plain definitions (e.g. `R:R` → "Reward-to-risk: how many rupees you could gain for each rupee you're risking"). One small `COL_HELP` map + `<th title="${COL_HELP.rr}">`.

**Verify:** load `/` after a scan — two sections visible; force a no-value scenario (e.g. bull regime, tight value screen) and confirm the value section shows its empty explanation, not a blank; hover a header and see the definition; expand a pick and the plain "why" reads first.

**Verification checklist (end of Phase 2):**
- [ ] Scan output contains both `momentum` and `value` candidates when data allows (unit test)
- [ ] UI shows two always-present sections with per-category empty explanations
- [ ] Each pick opens with a one-sentence plain-language reason
- [ ] Every picks-table header has a tooltip
- [ ] `pytest tests/ -v` — 0 new failures

---

## Phase 3: Scan status & history — surface what's already stored (issue 6)

**Goal:** When a user selects a regime (or on load), tell them plainly whether a scan for that regime exists — **scanned (with date & count) / scanning… / not yet scanned** — and let historical scan data be reused instead of always re-scanning. Built entirely on the already-populated `.state/scan_registry.json`.
**Precondition:** Phase 1 (detected/effective regime split) so status can key on a normalized regime.
**Verify:** status reflects the registry contents; reuse returns stored picks without a new scan.

### 3.1 — `registry.py` add a read/query layer (the store already writes)

**Problem:** `JsonScanRegistry` only has `save_scan` (`registry.py:47-67`); nothing reads `.state/scan_registry.json`.

**Fix:** add read methods on `JsonScanRegistry`:
```python
def all_scans(self) -> list[dict]:
    return sorted(self._data["scans"].values(), key=lambda s: s["timestamp"], reverse=True)

def latest_for_regime(self, regime_key: str) -> dict | None:
    for s in self.all_scans():                       # newest first
        if _regime_key(s.get("regime") or {}) == regime_key:
            return s
    return None
```
Add a module-level `_regime_key(regime: dict) -> str` that **normalizes the two label namespaces** (auto `"Bull / Low"` from `regime_engine.py:132`, override `"strong bull"` from `pipeline.py:118`) into one canonical token — normalize on the legacy `mode` + a coarse trend bucket, or lowercase+strip the trend portion. This normalization is the real work (Explore flagged it); write a tiny unit test table for it. `ponytail:` key on `(mode, coarse-trend)`; upgrade to finer buckets only if users need per-sub-regime history.

**Verify:** `tests/test_registry_read.py` — seed a registry file with two scans under different regimes; `latest_for_regime` returns the newest matching one; `_regime_key` maps both `"Bull / Low"` and `"bull"` to the same token.

### 3.2 — `app.py` scan-status + reuse endpoints

**Fix:** two small routes (reuse `JsonScanRegistry`, no new store):
- `GET /api/scan/status?regime=<label>` → `{status: "scanning"|"scanned"|"not_available", regime_key, last_scan_at, pick_count, reason}`. Compute: if `scan_running.is_set()` → `scanning`; else `latest_for_regime(key)` → `scanned` (+ timestamp/count) or `not_available` (+ reason "no scan recorded for this regime yet").
- `POST /api/scan/reuse?regime=<label>` → load `latest_for_regime(key)`, push its `candidates` into `state.set_picks(...)` **without** re-running `run_scan`; return `{ok, reused_from: timestamp}`. Guard: if none, `{ok:false, reason}`.

**Verify:** `TestClient`: status is `not_available` on an empty registry, `scanned` after one save; `reuse` populates `/api/state` picks from stored data and does not set `scan_running`.

### 3.3 — `index.html` show status by the regime selector + a "reuse last" affordance

**Fix (frontend only):**
- On dropdown change (and on load), call `/api/scan/status?regime=<selected>` and render a badge next to the selector: **Scanned · <date> · N picks** (green), **Scanning…** (amber, when running), or **Not scanned yet** (dim). Reuse `.badge`/`.reasons`.
- When status is `scanned` for the selection, show a ghost button **"Use last scan (<date>)"** that calls `/api/scan/reuse` — so historical data is reused instead of a 10–20 min re-scan. Keep the existing "Run full scan" button for a fresh one.
- Add a **Scan history** `<details>` section (closed by default, same idiom as "Pick history") listing recent scans from a new `GET /api/scan/history` (thin wrapper over `all_scans()`, return id/timestamp/regime/pick_count) — date, regime, count.

**Verify:** select a regime with no stored scan → "Not scanned yet"; run a scan → badge flips to "Scanned · today · N"; click "Use last scan" for a different stored regime → picks repopulate instantly with no scan spinner; Scan history lists the runs.

**Verification checklist (end of Phase 3):**
- [ ] `latest_for_regime` + `_regime_key` unit tests green (both label namespaces normalize equal)
- [ ] `/api/scan/status` returns scanning/scanned/not_available correctly
- [ ] `/api/scan/reuse` repopulates picks from stored history with no re-scan
- [ ] UI badge by the selector reflects real registry state; "Use last scan" works
- [ ] Scan history section lists past scans
- [ ] `pytest tests/ -v` — 0 new failures

---

## Phase 4: Plain-language analysis, readability, tooltips & navigation (issues 4, 5, 7)

**Goal:** Make the Recommendation Analyzer and the whole UI legible to someone with limited market knowledge — translate jargon, raise text legibility, add tooltips everywhere terms/scores appear, and give both pages a real shared nav.
**Precondition:** none — pure frontend, independent of Phases 1–3.
**Verify:** manual QA + a jargon-coverage check (grep the templates for the raw jargon tokens).

### 4.1 — jargon → layman glossary (shared, single source)

**Problem:** the analyzer's labels/reasons are shown verbatim (Phase 0 #4 citations).

**Fix:** add one small JS glossary map (inline in `reco.html`, and reuse the pattern in `index.html`) mapping raw tokens to plain phrases + a one-line tooltip. Translate at render time — **display-only, never change the stored/scored values** (the service-name-neutrality and scoring tests must stay green). Coverage set (from Explore):
- Verdicts: `Too Late`→"Already ran up — entry looks late", `Wait for Pullback`→"Good stock, wait for a dip", `Accumulate`→"Buy gradually", `Watchlist`→"Keep an eye on it".
- Health: `Too extended`→"Stretched — risen a lot fast", `Deteriorated`→"Weaker than when recommended", `Still attractive`→"Still looks good".
- Components: `market_compatibility`→"Fits current market?", `relative_strength`→"Beating the index?", `technical`→"Chart trend", `momentum`→"Recent strength".
- Reason phrases: `distribution days`→"heavy selling days", `MFE/MAE`→"best/worst it reached after the call", `reward_risk`→"gain per rupee risked", `ADX confirms trend strength`→"trend is strong and steady".
- Column headers (`reco.html:163-166`): `Compat`, `ExpRet%`, `TgtProg%`, `vs Entry%`, `ATR%` → readable labels + `title=` tooltips.

**Verify:** open `/reco`; every verdict/health badge and column header reads in plain English or has a hover definition; grep confirms no raw `market_compatibility`/`Too extended` string renders unwrapped. Run `pytest tests/` — analyzer/scoring tests unchanged (we only relabeled the view).

### 4.2 — readability pass (both templates)

**Problem:** reason/body text at 11–12px `--dim` reads as fine print (`reco.html:20,22,40`; `index.html:39`).

**Fix (restraint, per Plan 02's spirit):** bump `.reasons`/body base from 11–12px to 13px, lift `--dim` reason text to a slightly darker readable tone **only where it's primary content** (keep truly secondary metadata dim), and give the dense `reco.html` comparison table more row padding. No new type system, no webfont. Wrap the 16-column table's cryptic cells so the important columns (Stock, Grade, Verdict, Health) are visually primary and the rest sit behind the existing sortable table / a `<details>` "more columns" if needed.

**Verify:** side-by-side visual check; no horizontal scroll at laptop width for the primary columns.

### 4.3 — shared navigation (issue 7)

**Problem:** one inline text link each way (`index.html:50`, `reco.html:55`).

**Fix:** add the same compact top nav bar to both pages — two tabs, **Screener** and **Recommendation Analyzer**, with the current page marked active (accent underline/weight), reusing `--accent`/`--line`. Keep it a plain `<nav>` with two `<a>`s (zero JS). Remove the ad-hoc inline links they replace.

**Verify:** both pages show the same nav; the active tab is visually distinct; clicking moves between pages and back with the tab state correct on each.

**Verification checklist (end of Phase 4):**
- [ ] No raw jargon token renders unwrapped (grep check) and analyzer/scoring tests still green
- [ ] Reason/body text legible (≥13px) — no fine-print reasons
- [ ] Tooltips present on all analyzer column headers and score labels
- [ ] Shared nav on both pages with correct active state
- [ ] `pytest tests/ -v` — 0 new failures

---

## Phase 5: Earnings / results analysis datasource — scaffold behind a flag (issue 8)

**Goal:** Answer the "can we add concall/quarterly/annual analysis?" honestly and lay the integration seam **without** shipping fragile scraping or an LLM dependency. Ship the free, dependency-free slice (yfinance quarterly financials) behind a flag, scaffold the transcript/LLM path OFF, and document the upgrade path in the README.
**Precondition:** none — independent, gated OFF by default.
**Verify:** flag OFF = zero behavior change and all tests green; flag ON (with data) surfaces a results block; transcript path is a documented stub only.

### Feasibility verdict (write this into the README, Phase 5.4)

- **Quarterly/annual financials — free, low effort, no new deps:** yfinance (already imported, `yfinance_provider.py:65`) exposes `.quarterly_financials` / `.income_stmt` / `.balance_sheet`. NSE coverage is patchy but it's free and installed. **Ship this slice.**
- **Concall transcripts — expensive/brittle:** only via NSE/BSE announcement-PDF scraping (anti-bot, per-company PDF discovery) or a paid aggregator (Trendlyne/Tijori). Needs a PDF-parse dep **and** an LLM client for summarization (no LLM exists in the repo — the README explicitly touts "No AI or LLM in stock selection"). **Scaffold only, OFF; do not implement in this plan.**
- **Annual reports:** same class as transcripts (large PDFs → parse → summarize). Same OFF scaffold.

### 5.1 — capability + provider seam (reuse the documented pattern)

**Fix:** following README §"How to enable / add a provider" and `data/provider.py:21-39`:
- Add a capability token `fundamentals_detailed` (quarterly financials) to the capability enum (`provider.py:23-27`).
- Add an **optional** method `get_quarterly_financials(symbol) -> dict | None` to `MarketDataProvider` (default returns `None`), and implement it on `YFinanceProvider` using `.quarterly_financials`, cached via the existing disk-cache pattern (`yfinance_provider.py:104-128`). Declare the new capability on `YFinanceProvider`.
- Scaffold-only (raise `NotImplementedError`/return `None`, no network): `get_concall_text(symbol)` and `get_annual_report_text(symbol)` on the base class + a docstring pointing at NSE/BSE/aggregator sources — **no implementation**.

### 5.2 — flags (reuse both existing systems)

**Fix:**
- `config.yaml` — add `experimental.earnings_analysis: false` (mirrors `strategy_orchestration` at `:36`), gating the LLM/transcript path.
- `config.yaml` — add `reco_analyzer.flags.analysis_quarterly_results: auto` in the `:64-68` block that "auto-enables only when a provider supplies the capability" — so the quarterly slice lights up when `fundamentals_detailed` is present and stays dark otherwise via `_active_dimensions()` (`engine.py:107-123`). **No engine branching needed.**

### 5.3 — analyzer dimension (thin, capability-gated)

**Fix:** register a new dimension in `_active_dimensions()` (`engine.py:107-123`) that, **only when** `fundamentals_detailed` is active, adds a plain-language quarterly block to the analyzer output (e.g. "Latest quarter revenue/profit vs a year ago: up/down X%") — reusing the layman-phrasing approach from Phase 4. Transcript/annual summarization dimension is declared but reports "dark — needs transcript provider + `experimental.earnings_analysis`". Keep OFF-path output byte-identical to today.

**Verify:** `tests/test_earnings_flag.py` — with the capability absent, analyzer output equals the current output (dimension dark); with a stub provider supplying `get_quarterly_financials`, the quarterly block appears; `experimental.earnings_analysis` OFF keeps the transcript dimension dark.

### 5.4 — README update

**Fix:** in README §"Data Sources & Providers" and a new short "Earnings & results analysis (experimental)" subsection:
- State the feasibility verdict above (free quarterly via yfinance; transcripts/annual = scrape-or-pay + LLM, deliberately OFF).
- Document the two flags and how to turn the quarterly slice on, and exactly what a future contributor must supply to light up transcripts (a provider implementing `get_concall_text` declaring a `concall_transcripts` capability + an LLM summarization step + `experimental.earnings_analysis: true`), mirroring the existing "config-flip away, implementation pending" table style (`README.md:42-57`).

**Verification checklist (end of Phase 5):**
- [ ] Flag/capability OFF → analyzer output unchanged, `pytest tests/` green
- [ ] Stub provider with `get_quarterly_financials` → plain-language quarterly block appears
- [ ] Transcript/annual methods are documented stubs only (no network, no new deps)
- [ ] README documents feasibility + both flags + the upgrade path
- [ ] `experimental.strategy_orchestration` path untouched

---

## Phase 6: Final verification

1. `python -m pytest tests/ -v` — 179/180 baseline preserved (no new failures); new tests from Phases 1–5 green.
2. Anti-pattern grep: no new JS framework/CDN added beyond the existing lightweight-charts tag; no second scan store (`scan_registry.json` is the only one); no scraping/LLM/PDF dependency in `requirements.txt`/`pyproject.toml`; no new color hue in the templates.
3. Manual QA (dev server, both pages cold):
   - [ ] Auto-detect regime shows as its own heading with a plain-language meaning; overriding to a different mode shows the amber warning naming both regimes.
   - [ ] Both momentum and value sections render every scan with per-category empty states and a plain "why" per pick.
   - [ ] Selecting a regime shows scanned/scanning/not-scanned status; "Use last scan" reuses stored data with no spinner; scan history lists runs.
   - [ ] `/reco` reads in plain English with tooltips on every header/score; text is legible (not fine print).
   - [ ] Shared nav on both pages, correct active tab, to-and-fro works.
   - [ ] Earnings flag OFF by default; README documents the path.

---

## Files touched (by phase)
- **P1:** `screener/pipeline.py` (preserve detected regime), `screener/web/state.py` (store both), `screener/web/app.py` (`StateOut` fields, `set_picks` call), `screener/web/static/index.html` (regime panel + status strip), `tests/test_pipeline_regime.py` (new)
- **P2:** `screener/pipeline.py` (run both strategies, per-mode top-N), `screener/web/static/index.html` (two pick sections + reasons + tooltips), `tests/test_pipeline_both_modes.py` (new)
- **P3:** `screener/registry.py` (read methods + `_regime_key`), `screener/web/app.py` (status/reuse/history routes), `screener/web/static/index.html` (status badge, reuse button, scan-history section), `tests/test_registry_read.py` (new)
- **P4:** `screener/web/static/reco.html` (glossary, readability, nav), `screener/web/static/index.html` (nav, shared tooltips)
- **P5:** `screener/data/provider.py` (capability + optional methods), `screener/data/yfinance_provider.py` (`get_quarterly_financials`), `screener/recoanalyzer/engine.py` (capability-gated dimension), `config.yaml` (two flags), `README.md`, `tests/test_earnings_flag.py` (new)

## Deliberately NOT in this plan
- No fix for `assess_regime` dropping `confidence`/`transition_probability` (pre-existing, unrelated to these 8 issues).
- No touching the `experimental.strategy_orchestration` fusion/orchestrator path — Phase 2 gets both modes with a plain two-strategy loop, not by enabling orchestration.
- No concall-transcript scraping, no PDF parser, no LLM client — Phase 5 scaffolds the seam and ships the free yfinance quarterly slice only.
- No websocket/live-push; polling is not the reported problem.
- No `reco.html` full rewrite — readability + glossary + nav on the existing structure (a deeper redesign is a separate plan if wanted).
