# Plan 02: Minimalist UI Redesign — Sanzo Wada Palette, Clean Backend Contract

**Status:** Draft — ready for Phase 1 execution
**Precondition:** Plan 01 complete (179/180 tests green, evidence-gating flag in place)
**Goal:** Turn `screener/web/*` into a single-view, progressively-disclosed dashboard — restrained Sanzo Wada palette, exactly one signal accent, native `<details>` disclosure over custom JS, and a typed response contract for the two highest-traffic endpoints — without adding a frontend framework, build step, or new dependency.
**Source:** Direct read of `screener/web/{app.py,state.py,static/index.html}` + `screener/paths.py`; Explore-agent survey of `static/reco.html`, `settings.py`, `reporting/report.py`, `monitor.py`, `recoanalyzer/repository.py` (this session, 2026-08-01)

---

## Phase 0: Diagnosis

| Symptom (user-reported) | Root cause | File(s) |
|---|---|---|
| Values scattered, not understandable | Every pick renders as 5 stacked `<tr>`s (headline / why / factors / evidence / TQS) at equal visual weight, no hierarchy; `reco.html` renders 16 columns + a second contributions row per record | `index.html:243-259`, `reco.html:154-181` |
| UI breaks / misfires unpredictably | `scan_running` check-then-start race (a `scan_lock` exists but is never used); `positions.yaml` written with plain `write_text()` guarded only by an in-process lock, no cross-process guard, while `/api/state` reads it on every poll; per-symbol monitor errors become synthetic `ERROR` rows missing fields the template assumes exist | `app.py:76,150-155`; `state.py:91-118`; `monitor.py` (ERROR rows) + `index.html:222-230` |
| Backend integration is hacky | `/api/state` and `/api/reco/state` return raw untyped dicts read straight off disk/state every poll, no declared schema — any internal rename silently breaks the frontend at render time, not at the API boundary; many route handlers do the internal-module import inline in the handler body | `app.py:132-137,269-272`; inline imports e.g. `92,103,160-161,245,276` |
| Not navigable / understandable | Single long page, no primary/secondary distinction between daily-use sections (positions, picks) and occasional-use ones (brackets, history); 4 badge colors (green/blue/amber/red) each carry two meanings at once — severity AND category label | `index.html:8-9,25-27,76-98` |

**Allowed APIs / tools for this plan:** FastAPI's built-in `response_model` (already a dependency, no addition); `paths.file_lock` (already built, reuse as-is); native HTML `<details>/<summary>` (zero JS). **Anti-patterns to avoid:** no new JS framework, no CSS framework, no websocket layer, no new locking primitive when `file_lock` already does the job.

---

## Phase 1: Stop the breakage

**Goal:** Eliminate the two confirmed race conditions and the silent-failure path that make the dashboard misbehave unpredictably. No visual change in this phase.
**Verify:** `python -m pytest tests/ -v` (no regressions) + the per-fix checks below. `screener/web` has no existing automated coverage — Fix 1.2 adds the first one.

### Fix 1.1 — `app.py:150-155` unused `scan_lock`, non-atomic check-then-start

**Problem:** `scan_lock = threading.Lock()` is created at `app.py:76` but never referenced anywhere. `api_scan` checks `scan_running.is_set()` and starts a thread with no lock around the check, so two near-simultaneous `POST /api/scan` calls can both pass the check and start two concurrent scans.

**Fix:**
```python
# BEFORE (app.py:150-155)
@app.post("/api/scan")
def api_scan(regime: str | None = None):
    if scan_running.is_set():
        return {"ok": False, "message": "scan already running"}
    threading.Thread(target=run_scan_background, args=(regime,), daemon=True).start()
    return {"ok": True, "message": "scan started"}

# AFTER
@app.post("/api/scan")
def api_scan(regime: str | None = None):
    with scan_lock:
        if scan_running.is_set():
            return {"ok": False, "message": "scan already running"}
        scan_running.set()
    threading.Thread(target=run_scan_background, args=(regime,), daemon=True).start()
    return {"ok": True, "message": "scan started"}
```
`run_scan_background` still calls `scan_running.set()` at line 104 — harmless (Event.set is idempotent); the lock only closes the check-then-set race.

**Verify:** two `POST /api/scan` fired back-to-back (curl or a 2-thread TestClient call) — the second must return `{"ok": false, ...}`.

### Fix 1.2 — `state.py:91-118` unguarded `positions.yaml` writes

**Problem:** `add_position`/`remove_position` hold only `self._lock` (in-process only) and write with plain `Path.write_text()` — no protection against the CLI or `monitor.py` touching the same file from another process, and no atomic rename, so a concurrent read (`read_positions_raw`, hit on every `/api/state` poll) can see a half-written file.

**Fix:** reuse `paths.file_lock` — already built for this exact problem and already used by `settings.py` for `config.user.yaml` — plus tmp+rename, instead of adding new locking machinery:
```python
# BEFORE (state.py:103-104 and 112-113, both call sites)
self.positions_file.write_text(
    yaml.safe_dump({"positions": positions}, sort_keys=False))

# AFTER — add once, call from both add_position and remove_position
def _write_positions(self, positions: list[dict]) -> None:
    from ..paths import file_lock
    import tempfile, os
    with file_lock(self.positions_file):
        fd, tmp = tempfile.mkstemp(dir=str(self.positions_file.parent),
                                   prefix=self.positions_file.name, suffix=".tmp")
        with os.fdopen(fd, "w") as fh:
            fh.write(yaml.safe_dump({"positions": positions}, sort_keys=False))
        os.replace(tmp, self.positions_file)
```

**Verify:** new `tests/test_web_state.py::test_concurrent_position_writes` — two threads calling `add_position` for different symbols concurrently; assert `positions.yaml` parses cleanly afterward and contains both.

### Fix 1.3 — silent per-symbol monitor errors render as blank rows

**Problem:** a per-symbol fetch failure in `monitor.py` becomes a synthetic `{"verdict": "ERROR", ...}` row missing `current_price`/`stop_loss`/etc. `index.html:223` doesn't special-case it, so `fmt()` prints `₹—` for every field — a real data error is visually identical to "nothing fetched yet."

**Fix:** branch on `ERROR` before the generic render:
```javascript
// BEFORE (index.html:223)
<td>${r.verdict?`<span class="badge ${r.verdict}">${r.verdict}</span>`:'<span class="reasons">pending…</span>'}</td>

// AFTER
<td>${r.verdict==='ERROR'
      ? `<span class="badge ERROR">ERROR</span><br><span class="reasons">${(r.reasons||['fetch failed'])[0]}</span>`
      : (r.verdict?`<span class="badge ${r.verdict}">${r.verdict}</span>`:'<span class="reasons">pending…</span>')}</td>
```
**Before implementing:** read `monitor.py:130-139` to confirm the synthetic ERROR row already sets `reasons`; if it doesn't, add `"reasons": [str(exc)[:150]]` where that row is built — that's the actual root cause, this frontend branch is just where it becomes visible.

**Verify:** force a bad/delisted symbol into `positions.yaml`, confirm the row shows an `ERROR` badge with a real message instead of a row of `₹—`.

## Verification Checklist (end of Phase 1)
- [ ] Two rapid `POST /api/scan` — second rejected
- [ ] `tests/test_web_state.py` concurrent-write test passes
- [ ] Bad symbol renders `ERROR` + reason, not blank fields
- [ ] `python -m pytest tests/ -v` — 0 new failures

---

## Phase 2: Typed backend contract

**Goal:** Give the two highest-traffic, currently-untyped endpoints a declared Pydantic response shape via FastAPI's native `response_model` — no new dependency, no service-layer rewrite.
**Precondition:** Phase 1 landed (state write path stable).

### 2.1 `app.py:132-137` — `/api/state` returns a raw untyped dict

**Problem:** `api_state()` returns `state.snapshot()` merged with two ad-hoc extra keys; nothing declares the shape, so any rename inside `StateStore` silently changes the payload with no error until the frontend breaks at render time.

**Fix:**
```python
class RegimeOut(BaseModel):
    label: str
    mode: str
    breadth_pct: float | None = None

class StateOut(BaseModel):
    monitor: list[dict]
    picks: list[dict]
    alerts: list[dict]
    regime: RegimeOut | None
    daytrades: list[dict]
    last_monitor: str | None
    last_scan: str | None
    scan_running: bool
    positions_raw: list[dict]

@app.get("/api/state", response_model=StateOut)
def api_state():
    snap = state.snapshot()
    snap["scan_running"] = scan_running.is_set()
    snap["positions_raw"] = state.read_positions_raw()
    return snap
```
`monitor`/`picks`/`daytrades` stay `list[dict]` deliberately — those originate from the strategy/TQS layers with their own evolving shapes; typing the outer envelope is the useful boundary here. Fully typing pick internals is a separate, larger effort (see "not in scope").

**Verify:** `GET /api/state` via `TestClient`, assert 200; confirm `/openapi.json` now includes `StateOut`.

### 2.2 `app.py:269-272` — `/api/reco/state` has the same gap

Same pattern: `RecoStateOut(recommendations: list[dict], last_analysis: str | None)`.

**Verify:** same `TestClient` check against `/api/reco/state`; `/openapi.json` includes `RecoStateOut`.

## Verification Checklist (end of Phase 2)
- [ ] `/openapi.json` lists `StateOut` and `RecoStateOut`
- [ ] `/` and `/reco` still render identically from the frontend's point of view (response shape unchanged, just declared)

---

## Phase 3: Sanzo Wada design tokens

**Goal:** Replace the existing dark, arbitrary `:root` palette with a restrained warm-neutral scheme in the Wada tradition — paper ground, ink text, and exactly one signal accent — reusing the *same* CSS variable names so no other markup or JS line has to change.
**Precondition:** none — independent of Phases 1–2, can run in parallel.

### 3.1 `index.html:8-9` `:root` block (and `reco.html`'s equivalent block — confirm its exact line before editing, not yet read line-by-line)

**Problem:** current palette (`--bg:#0f1115`, four saturated badge colors of equal weight) is arbitrary — color carries no consistent meaning. `--blue` is both "primary button" (line 16) and the "BOOK/VALUE" category badge (line 25) and the nav link (line 40).

**Fix:**
```css
/* BEFORE (index.html:8-9) */
:root { --bg:#0f1115; --card:#181b22; --line:#262b36; --text:#e8eaf0; --dim:#8b93a7;
        --green:#2fbf71; --red:#e5484d; --amber:#f5a524; --blue:#4f8cff; }

/* AFTER — warm-neutral paper ground + 4 desaturated accents, one meaning each */
:root {
  --bg:    #F7F5F0;  /* gofun 胡粉 — shell-white paper */
  --card:  #EDEAE2;  /* usuzumi 薄墨 — one step off paper, not a boxed panel */
  --line:  #DBD5C7;  /* soft warm rule */
  --text:  #23211D;  /* sumi 墨 — ink */
  --dim:   #85806F;  /* nezumi 鼠 — secondary text only */
  --green: #4B5F43;  /* matsuba 松葉 — gains, nothing else */
  --red:   #9C3B32;  /* enji 臙脂 — losses/exits, nothing else */
  --amber: #B08830;  /* kohaku 琥珀 — warnings, nothing else */
  --accent:#2F4858;  /* ai 藍 — the one signal color: primary actions + focus */
}
```
Rename every `var(--blue)` to `var(--accent)` (button at line 16, nav link at line 40, select border-focus if any). Change `.BOOK`/`.HOLD` (lines 25-26) from filled color chips to plain `--dim`-colored text labels — color stays reserved strictly for verdict severity (gain/warn/loss/error), never for a mode/category label.

**Verify:** open `/` and `/reco`; confirm exactly one saturated color (indigo accent) plus the three severity colors appear anywhere on screen — no other hue.

### 3.2 Typography/spacing — trim, don't add

**Problem:** nothing structurally broken; Pawson/Ando call for restraint, not a new type system.

**Fix:** keep the existing system-font stack and `14px/1.5` base as-is (already correct, free, native). Only widen breathing room: `h1`/`h2` margin `34px 0 14px` (was `26px 0 10px`), body `padding: 40px` (was `24px`). No webfont, no type-scale system, no CSS framework.

**Verify:** visual check only.

---

## Phase 4: Information architecture — one primary view, native disclosure

**Goal:** Apply "reduce the surface, disclose progressively" to the page structure using native `<details>/<summary>` — zero new JS state.
**Precondition:** Phase 3 tokens in place (restructure is styled correctly the first time).

### 4.1 `index.html:237-262` — collapse 5 stacked rows per pick into one row + native disclosure

**Problem:** every pick renders as 5 separate `<tr>`s (headline, why-selected, factors, evidence, TQS) at equal weight — the one number that matters (grade/score) has no more visual prominence than a debug line.

**Fix:**
```html
<tr>
  <td>${i+1}</td>
  <td><b>${p.symbol}</b> <span class="reasons">${p.mode}</span></td>
  <td><b>${p.score.grade}</b></td>
  <td>₹${fmt(t.current_price)}</td>
  <td>₹${fmt(t.buy_zone[0])}–${fmt(t.buy_zone[1])}</td>
  <td>${t.expected_upside_pct}% · ${t.reward_risk}R</td>
  <td><button class="ghost" onclick="toggleChart(...)">chart</button></td>
</tr>
<tr><td></td><td colspan="6">
  <details><summary class="reasons">details</summary>
    <div class="reasons">${(p.explanation.why_selected||[]).slice(0,3).join(' · ')}</div>
    <div class="reasons">${factorLine(p)}</div>
    <div class="reasons">${evLine(p)}</div>
    <div class="reasons">${tqsLine(p)}</div>
  </details>
</td></tr>
```
`factorLine`/`evLine`/`tqsLine` (lines 264-290) are unchanged — just relocated inside the `<details>`.

**Verify:** picks table is roughly a third the vertical height of the current version; clicking "details" expands inline, no console errors.

### 4.2 `index.html:87-98` — demote occasional-use sections behind disclosure

**Problem:** "Open positions" and "Latest top picks" (checked/acted-on daily) sit at the same level as "Next-day brackets," "Pick history," and "Alerts" (checked occasionally) — no hierarchy, full-page scroll every visit.

**Fix:**
```html
<h2>Open positions</h2> ... <!-- unchanged, always visible -->
<h2>Latest top picks</h2> ... <!-- unchanged, always visible -->
<details open><summary><h2 style="display:inline">Alerts</h2></summary><div id="alerts"></div></details>
<details><summary><h2 style="display:inline">Next-day brackets</h2></summary>...</details>
<details><summary><h2 style="display:inline">Pick history</h2></summary>...</details>
```
Alerts default open (actionable); brackets/history default closed.

**Verify:** first load shows positions + picks + alerts with no scroll on a standard laptop viewport for a 5-position/10-pick portfolio.

### 4.3 `index.html:399-408,428` — collapse the double poll

**Problem:** the 2s scan-poll loop and the 60s background loop both independently hit `/api/state`; during an active scan they can fire in the same tick.

**Fix:**
```javascript
// BEFORE (index.html:427-428)
load();
setInterval(load, 60000);

// AFTER
let scanPolling = false;
load();
setInterval(() => { if (!scanPolling) load(); }, 60000);
// in scan(): set scanPolling = true right before starting the 2s poll,
// and scanPolling = false in the same branch that clearInterval(poll)s
```

**Verify:** start a scan, confirm the network tab shows only the 2s poll firing, never overlapping with a 60s tick.

## Verification Checklist (end of Phase 4)
- [ ] Initial load shows positions + picks + alerts only, no scroll for a typical portfolio
- [ ] Pick details collapsed by default, expand with no console errors
- [ ] Only one poll cadence active at a time during a scan

---

## Phase 5: Rollout

**Goal:** Ship directly — this is a template/CSS change with no parallel code path (unlike Plan 01's orchestrator engines), so a runtime feature flag is overkill for a single-operator dashboard.
**Precondition:** Phases 1–4 complete.

**Skipped: runtime toggle/flag.** Add one only if this ever needs to roll out gradually across multiple users; today it's one operator hitting `localhost`.

### 5.1 Manual QA pass
- [ ] `uvicorn` dev server up, load `/` and `/reco` cold
- [ ] Add a position, remove a position — confirm no YAML corruption (`cat positions.yaml`)
- [ ] Run a scan — confirm single poll cadence, confirm disclosure works
- [ ] Force one bad symbol — confirm `ERROR` badge shows a reason
- [ ] Resize to laptop width — confirm no unwanted horizontal scroll

---

## Files touched
- `screener/web/app.py` — `scan_lock` usage (1.1), `response_model` additions (2.1, 2.2)
- `screener/web/state.py` — atomic `positions.yaml` write (1.2)
- `screener/web/static/index.html` — palette (3.1, 3.2), pick card + disclosure (4.1, 4.2), poll guard (4.3), ERROR row rendering (1.3)
- `screener/web/static/reco.html` — palette only (3.1); no structural change in this plan
- `screener/monitor.py` — confirm/add `reasons` on synthetic ERROR rows (1.3, conditional)
- `tests/test_web_state.py` — new, concurrent-write regression test (1.2)

## What is deliberately NOT in this plan
- No frontend framework or build step (React, Vue, htmx) — vanilla JS + native `<details>` covers the disclosure need with zero new dependencies.
- No websocket/live-push layer — polling isn't the reported problem.
- No full typed schema for `monitor`/`picks`/`daytrades` internals — only the outer envelope (Phase 2); those payloads come from strategy/TQS layers this plan doesn't touch.
- No rework of `settings.py`'s string-keyed `SETTINGS_SCHEMA` — it already uses `file_lock` correctly; a style complaint, not a defect, out of scope for "breaks/hacky/scattered/not navigable."
- No `reco.html` structural/IA redesign — only Phase 3's palette applies to it; its 16-column comparison table is a separate, larger redesign if wanted later.
- No runtime feature flag (see Phase 5) — single-operator dashboard, ship directly once 5.1 QA passes.
