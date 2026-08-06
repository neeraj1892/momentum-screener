# Feature: Plan-11 Review Remediation + Swing & Compounder Visibility on the Dashboard

## Summary

Remediates ~25 verified findings from a four-reviewer audit of the completed
plan-11 five-persona roadmap, and closes a user-reported gap: the dashboard
shows neither swing-trading picks nor core/compounder picks. Every finding
below was reproduced against running code, not read off prose — the 600-test
suite passes throughout, because these are *semantic collisions* (a later
phase changed the meaning of a value an earlier phase already consumed) and
*dead wiring* (features the README advertises that no production code path
reaches). The highest-severity class is wrong money numbers shown to the
user: position sizing that understates real risk by 2.26x, a portfolio panel
that sums per-share prices into rupee totals, and an XIRR that returns its
own initial guess.

This plan does NOT add new strategies, new data providers, new dependencies,
broker integration, or new statistical machinery. It fixes what exists,
deletes or honestly labels what is dead, and surfaces two already-built
screens that the UI never exposed. Several fixes are one-liners; the plan is
deliberately biased toward surgical change over redesign.

**All seven decisions are resolved (see the Decisions section) — this plan is
final and ready to implement.** Execution is phase-by-phase in the order
written: each phase ships with `uv run pytest -q` green and a CHANGES_LOG entry
before the next begins. Phase 1 is a prerequisite for the rest (it stops the
test suite from writing into live user state while later phases are developed).

## Tech Stack Notes

This is **not** a FastMCP / Athena / Octopus project — the skill's default
stack sections are adapted to this repo's actual stack, exactly as
`plans/11-five-persona-review-roadmap.md` did.

- Python 3.12 via `uv` only — `uv run pytest`, `uv run screener ...`. Never a
  bare `python`/`pip` (CLAUDE.md §5).
- No new dependencies. `scipy` is only a *transitive* dep (via `nselib`), so
  anything needing root-finding hand-rolls it (precedent: `core/portfolio.py::xirr`).
- Web: FastAPI-style `screener/web/app.py` + single-file vanilla-JS pages
  (`static/index.html`, `static/reco.html`, shared `static/plain.js`). No build
  step; shared JS must be a plain `<script src>`.
- Long-running dashboard work uses an established pattern: POST → spawn
  background thread guarded by a `threading.Event` → poll a status endpoint →
  persist via `StateStore`. Canonical example: `run_narrative_backtest_background`
  + `/api/narrative-backtest` + `/api/narrative-backtest/status` in `web/app.py`.
- State: `StateStore` (`web/state.py`) — thread-safe, atomic JSON/YAML writes
  with OS file locks via `screener/paths.py`. **`paths.resolve()` anchors
  relative paths to the PROJECT ROOT, not the CWD** — this is why
  `monkeypatch.chdir(tmp_path)` cannot isolate a test (see Phase 1).
- Honesty convention is enforced by `tests/narrative/test_honesty_invariants.py`:
  uncalibrated numbers carry a visible label, missing data scores neutral *with
  a stated reason* and is never fabricated, and no analysis dimension may claim
  to be active while computing nothing. Several fixes below ARE honesty fixes;
  all must keep that file green.
- Config split: `config.yaml` = research config (frozen, hash-stamped);
  `config.user.yaml` = user overrides whitelisted in `web/settings.py::_ALLOWED`.
- Exposed narrative scores are capped to 5..95 by convention to avoid false
  certainty (`evidence.py:185`, `opportunity.py:16`, `risk.py:173`, `waves.py:122`).

## Implementation Steps

### Phase 1 — Stop corrupting live state while we work (do first; ~30 lines)

Deliberately first despite being invisible to users: every `uv run pytest`
currently writes into the user's real watchlist, so leaving it unfixed means
every later phase's test run keeps corrupting live data.

1. **Isolate `watchlist.file` in the web test fixture.** `tests/test_web.py`'s
   `client` fixture overrides `ui.positions_file` and `ui.state_dir` but not
   `watchlist.file`, so it falls through to `config.yaml`'s
   `watchlist.file: "watchlist.yaml"` → repo root. Add
   `"watchlist": {"file": str(tmp_path / "watchlist.yaml")}` to the fixture's
   overrides, and audit every other fixture that builds a `StateStore` or calls
   `create_app` for the same omission.
   *Acceptance:* seed a real entry into the repo-root `watchlist.yaml`, run the
   full suite, and confirm the file is byte-identical afterward. A regression
   test asserting the resolved watchlist path lies under `tmp_path` is stronger
   than asserting the file is unchanged.

2. **Isolate the scan registry.** `pipeline.py:497` constructs
   `JsonScanRegistry()` with no path, so every `run_scan` in the suite appends
   to the real `.state/scan_registry.json` — now **24 MB**. Thread an optional
   registry path (or a config key) through `run_scan`, default unchanged for
   production, and point it at `tmp_path` in fixtures.
   *Acceptance:* `.state/scan_registry.json` size is unchanged by a full suite
   run. Note the 24 MB file itself is user data — document truncation rather
   than deleting it as part of this step.

3. **Extend `.gitignore` and untrack committed artifacts.** Add
   `watchlist.yaml`, `watchlist.yaml.lock`, `positions.yaml.lock`,
   `shareholding.csv`, `narrative_backtest.json`, `strategy_validation_*.json`
   (matching how `.state/`, `earnings.csv`, `calibration.json`,
   `config.user.yaml` are already ignored). Then `git rm --cached`
   `latest-changes.patch`, `latest-changes-new.patch` (1.1 MB of diff dumps),
   and `watchlist.yaml.lock` (a **file lock**), all committed in `dd8d794`.
   Per **Decision 7**, also untrack `positions.yaml`, `watchlist.yaml` and
   `positions.yaml.lock` (per-user state; `positions.yaml` holds real holdings,
   so committing it leaks a portfolio into history and a fresh clone would
   overwrite someone's positions), and create `watchlist.example.yaml` mirroring
   the existing `positions.example.yaml` onboarding path — verified absent today.
   **Confirm the user has a backup of `positions.yaml` first:** `git rm --cached`
   leaves the working-tree file, but a later `git clean` would remove it once
   untracked-and-ignored.
   *Acceptance:* `git status` clean after a full suite run; no `.patch`, `.lock`,
   or per-user state file tracked; `watchlist.example.yaml` exists.

### Phase 2 — Make swing and compounder picks visible (the user-reported gap)

4. **Let `run_scan` evaluate EVERY enabled scored strategy.** `pipeline.py:313`
   reads `modes = [m for m in ("momentum", "value") if all_strategies.get(m) is not None]`,
   so `run_scan` — which feeds the entire dashboard — never evaluates swing,
   breakout, mean-reversion or trend-following regardless of config. Replace the
   two-literal list with every strategy `build_strategies(cfg)` returns that
   produces scored candidates, i.e. iterate `all_strategies` rather than a
   hardcoded tuple. Exclude only `compounder`, which is a pass/fail screen with
   no score and needs deep data (it moves to the post-scan stage, step 6).
   Preserve `favored_mode` ranking behaviour and the `momentum_by_symbol`
   stage-bucket join at `pipeline.py:396`.

   Keep the two concerns separate: this step makes `run_scan` *capable* of
   running any enabled strategy; **whether** a strategy is enabled stays a
   config decision (and, once Phase 7 lands, an evidence-gated one). So
   breakout / mean-reversion / trend-following remain `enabled: false` and this
   step does not surface them — it just stops the pipeline from ignoring config.
   No CLI change: `run_scan` is shared, so `screener scan` picks this up for
   free without any new command, flag, or output plumbing.
   **Also raise the per-strategy pick count from 2 to 10** (user request):
   `scoring.top_n: 2 -> 10` (gates the per-mode slice at `pipeline.py:392` and
   the CLI's display at `cli.py:170`) and
   `strategies.max_picks_per_strategy: 2 -> 10` (gates the `platform` path at
   `platform.py:152`). Both must move together or the two surfaces disagree.
   Two honest consequences to surface rather than bury:
   - **Picks shown is not positions taken.** `risk_engine.max_total_positions`
     is 6 and `max_per_sector` is 2, so the risk engine will still select and
     size at most 6 — 10 momentum + 10 value + 10 swing is a *candidate list*,
     not a portfolio. The dashboard must not imply otherwise.
   - **Lower-ranked picks are genuinely weaker.** Rank 10 cleared the same gates
     as rank 1 but scored materially lower; with `calibration.json` present the
     evidence band differs too. Keep the existing rank column prominent so the
     ordering stays visible.
   *Acceptance:* with `strategies.swing.enabled: true`, `run_scan` on a
   constructed pullback-and-reclaim fixture yields at least one candidate whose
   `strategy == "swing"`; with it false, zero. Flipping any frozen strategy on
   in a test config surfaces its candidates too. A fixture with >10 qualifying
   symbols per mode returns exactly 10 per mode, ranked. Existing golden-ranking
   tests stay green (only 2 symbols qualify there, so the cap is not the binding
   constraint — confirm rather than assume).

5. **Render an arbitrary number of pick sections.** `index.html:734`
   hardcodes `containerId = mode === 'value' ? 'picks-value' : 'picks-momentum'`,
   and only `#picks-momentum` (:192) / `#picks-value` (:195) exist — so a swing
   candidate would be silently dropped even once step 4 lands. Generate one
   section per mode present in the payload, driven by data rather than by two
   literals, and add `MODE_EMPTY` / `MODE_LEAD` entries for swing (plain-language,
   matching the existing retail voice). Keep the existing two IDs so nothing
   else that references them breaks.
   Empty-state treatment: match momentum/value exactly — render the section
   with its `MODE_EMPTY` line rather than hiding it, so a user can tell "swing
   ran and found nothing" apart from "swing is off". That distinction is the
   whole point of the honesty convention here.
   *Acceptance:* a `/api/state` payload containing a swing pick renders a
   labelled swing section; a payload with none renders the section with its
   empty-state line; a config with swing disabled renders no swing section at all.

6. **Run compounders in the post-scan stage and surface it in the web app.**
   `grep -i compounder` over `index.html` and `web/app.py` returns **nothing** —
   it is CLI-only today. It must not run inside `run_scan`: it needs
   `annual_financials` plus the `data.long_lookback_days` ~2500-session deep
   fetch per symbol, which would make every scan dramatically slower (the
   plan-11 opt-in-fetch caveat). Instead it joins the **post-scan stage** that
   Phase 7 introduces for validation — one deep-data pass after picks are
   persisted, since both need the same expensive history. Web app only, no new
   CLI command: `StateStore.set_compounders(...)` → a `compounders` field on
   `StateOut` → a dashboard panel listing each row's durability score and its
   3-level tranche plan (initial / add-on-pullback / add-on-breakout) with the
   honesty label. Give it its own `threading.Event` + `POST /api/compounders` +
   `GET /api/compounders/status` (mirroring `/api/narrative-backtest`) so it can
   also be triggered on demand, not only after a scan.
   *Acceptance:* a dashboard scan populates the compounders panel without
   lengthening the scan itself; the panel renders the
   `"(heuristic screen, not backtested advice ...)"` label; the existing
   `screener compounders` CLI command is unchanged.

7. **Rank compounders by a real durability score (web payload).** README calls
   it a "ranked list" twice but `cli.py:889` sorts by symbol — alphabetical,
   with no score field. Add an explicit durability score to the candidate dict
   (`quality_durability_score`'s components are already computed) and sort
   descending by it in the API payload the panel consumes. Leave `cli.py`'s
   output formatting alone per the no-CLI-changes constraint; the README's
   "ranked" claim becomes true for the dashboard, so scope the wording to the
   panel and describe the CLI as alphabetical.
   *Acceptance:* the panel is ordered by a visible score, descending; README
   distinguishes the two surfaces accurately.

8. **Resolve the swing-evidence honesty question** (see Open Question 1 — this
   step is blocked on that decision; **Phase 7 offers a fourth option that makes
   it self-resolving**). Whatever is chosen, `config.yaml`'s comment,
   `README.md`'s "Strategy validation policy" section, and
   `tests/test_consolidation.py::test_unvalidated_strategies_ship_disabled` must
   tell the same story. That test previously enforced "no strategy ships enabled
   without backtest evidence" and was amended to bless swing while
   `config.yaml:38-44` admits no `strategy_validation_swing.json` exists and
   `tests/test_validation.py:33` asserts `gate.passed is False`.
   *Acceptance:* the test either enforces the freeze again, or self-releases
   only when an artifact with `gate.passed is True` exists on disk — not a bare
   hardcoded set that contradicts the config comment.

9. **Add `compounder` to the settings panel.** `web/settings.py:196` builds the
   strategy toggles from `("momentum", "value", "intraday", *UNVALIDATED)`;
   swing *is* present (labelled UNVALIDATED), `compounder` is not, so the new
   panel has no discoverable on/off switch. Add it with an accurate label
   ("screen, not a scored scan strategy").
   *Acceptance:* the toggle appears and round-trips through `config.user.yaml`
   via the existing `_ALLOWED` whitelist.

### Phase 3 — Wrong money numbers (highest severity)

10. **Size positions off the real entry, not today's close.** `pipeline.py:490`
    is `entry = plan["current_price"] if "current_price" in plan else plan["entry"]`,
    but `assemble_plan` (`scoring/plan.py:35`) *always* sets `current_price`, so
    the `plan["entry"]` branch is unreachable dead code. When the plan enters at
    a buy-stop above today's close, the "You risk ₹" column understates real
    risk by **2.26x** (measured: displays ₹5,999; filling 1,047 shares at the
    ₹198.21 trigger risks ₹13,559 and needs ₹207,526, breaching the ₹200,000
    `max_position_pct` cap that was checked against the wrong price). Change to
    `entry = plan.get("entry", plan["current_price"])`.
    *Acceptance:* a pre-breakout fixture (`already_triggered` False) sizes off
    the trigger; `capital_at_risk` matches a hand-computed
    `qty * (entry - stop)`; the position-value cap is enforced against the entry.

11. **Stop fabricating a 1-share position when qty is unknown.**
    `core/portfolio.py:140-141` falls back to `round(avg_price, 2)` for
    `cost_basis`/`market_value` when `qty` is falsy — a *per-share price* that
    `portfolio_summary` then sums into `totals` and `allocation_pct`. `qty` is
    optional (`web/app.py` `PositionIn`), `state.py` writes `qty: None`, and
    `positions.example.yaml` ships 2 of 3 rows without it. Measured: reported
    cost basis ₹294,610 / market value ₹304,200 against a truth of ₹290,550 /
    ₹300,000, with qty-less rows assigned fake allocation percentages. Return
    `None` for the money fields with a `qty_unknown` reason and exclude those
    rows from aggregates — the repo's never-fabricate rule.
    *Acceptance:* a mixed fixture (one row with qty, one without) reports
    totals equal to the qty-bearing row alone, the qty-less row shows
    `None` + a reason, and `allocation_pct` sums to 100 across included rows only.

12. **Make `xirr` return `None` instead of its own guess.**
    `core/portfolio.py:66-78`: same-day cashflows give a zero derivative, so it
    breaks on iteration 1 and a scale-dependent `abs(npv) < 1.0` backstop accepts
    the unconverged value. Reproduced: `xirr(same-day, guess=0.42)` → `0.42`, so
    a position opened today displays **+10% XIRR with ₹0 P&L**. Return `None`
    when `max(days) == 0`, replace the absolute tolerance with a relative one,
    and return `None` on non-convergence rather than the clamp.
    *Acceptance:* same-day → `None`; a 100% loss → `None` (not `-0.999`); the
    existing hand-verified case still returns `0.169154`; the UI renders "—"
    rather than a number when XIRR is unavailable.

13. **Fix `_find_row`'s needle precedence.** `fundamentals/derived.py` loops
    keys-outer / needles-inner and returns the first key matching *any* needle.
    Against real co-occurring yfinance labels: revenue →
    `Reconciled Cost Of Revenue` (not `Total Revenue`), ebit →
    `Normalized Ebitda` (not `Ebit`). So net margin becomes
    `net_income / cost_of_revenue`, and both ROCE and interest coverage use
    EBITDA while calling it EBIT — on every real symbol, with no warning. Loop
    needles outer, prefer an exact lowercase label match before substring, and
    tighten the needles (drop the bare `"revenue"` fallback or order it last).
    Check whether `fundamentals/engine.py::quarterly_earnings_summary`'s
    `find_row` — which the docstring says this was copied from — shares the flaw.
    *Acceptance:* a fixture containing **both** the decoy and the correct label
    for each metric selects the correct one. This is the specific gap that made
    the bug invisible: every current fixture has exactly one matching row.

14. **Reconcile the entry/close basis in the trade plan.**
    `scoring/recommender.py` computes `resistance_dist_pct` from `close`, then
    `scoring/plan.py:22` applies that percentage to `base = entry`, so
    `target_2 = entry * high_52w / close` — *mathematically guaranteed* above
    `high_52w` whenever the resistance branch binds. A target capped at
    52-week resistance lands above the resistance that capped it. Separately the
    `min_stop_floor_pct` (3%) floor is applied relative to `close` while
    `risk_pct` is measured from `entry`. Decide one basis (entry is the honest
    one — it is what actually gets filled) and derive stop, upside and targets
    consistently from it.
    *Acceptance:* `target_2 <= high_52w` whenever `raw_upside` came from the
    resistance branch; `risk_pct >= min_stop_floor_pct` measured from the actual
    entry; `buy_zone` still contains `entry`.

### Phase 4 — Crash and dead wiring

15. **NaN-guard the core-book trail stop.** `monitor.py:347` uses
    `snapshot.get("sma150") or 0.0`, but NaN is truthy so it stays NaN and
    `max(nan, x)` is NaN. `compute_snapshot` sets `sma150 = nan` when
    `len(close) < 150`. Consequence: any `book: core` position in a stock listed
    under ~7 months makes `POST /api/refresh` return **500**
    (`ValueError: Out of range float values are not JSON compliant`) and writes
    NaN into `.state/ui_state.json`, persisting across restarts. The sibling
    `_weekly_close_below_150ma` at `monitor.py:326` already guards correctly
    with `sma150 != sma150` — carry that guard over and return `None` for
    `stage_trail_stop` when the 150-MA is unavailable.
    *Acceptance:* a 120-bar core-book fixture returns a verdict with
    `stage_trail_stop: None` and `/api/refresh` returns 200.

16. **Make `partials` writable, or document it as manual.** `partials` is read
    at `monitor.py:58,184,229` and written **nowhere** — absent from
    `PositionIn`, `state.py`, `index.html`, `positions.example.yaml`; only
    `tests/test_monitor.py:76` sets it. So the post-T1 "trail the remainder"
    branch is unreachable in production, and the monitor repeats "BOOK HALF"
    every cycle forever after T1 even once the user has booked half. Add a
    record-partial path (endpoint + `PositionIn` field + a UI button, mirroring
    the existing "I sold this" flow) — or, if that is deferred, say plainly in
    the README that partials must be hand-edited into `positions.yaml`.
    *Acceptance:* recording a partial flips the verdict off "BOOK HALF" on the
    next monitor pass.

17. **Restore `confidence` in `assess_regime`.** `regime.py:37-47` drops it
    though `MarketRegimeEngine.classify` computes it (`core/regime_engine.py:139`).
    Consequences: `trade_today.py:57` `regime_confidence` is permanently `None`
    (step 24 explicitly asked for "regime label/confidence"), `pipeline.py:200`
    always uses the hardcoded `0.7`, and `apply_fii_dii_tilt`'s haircut branch
    (`regime.py:159`) can never fire. One line.
    *Acceptance:* the "Trade today?" panel shows a real confidence; a strongly
    negative FII-flow fixture measurably haircuts it.

18. **Feed `closed_returns` on the scan path.** `pipeline.py` threads it to
    `build_trade_today` → `circuit_breaker_status`, which returns inactive on an
    empty list, but **no caller passes it** (`app.py:251`, `cli.py:155` both
    omit it) while `platform.py:194` and `daytrade/engine.py:203` wire
    `PickHistory().closed_returns()` correctly. So the breaker is permanently off
    on the dashboard and `new_entries_allowed` can only ever be blocked by the
    distribution-day threshold. Phase 1 of plan 11 even built a
    `closed_positions` ledger with `realized_pnl_pct` that nothing feeds here.
    Per **Decision 3** the source is `PickHistory().closed_returns()` — its own
    docstring says it "feeds the risk engine's drawdown circuit-breaker", and it
    is what `platform.py` and `daytrade/engine.py` already use. The realized
    ledger is deliberately *not* the source: it only captures positions the user
    explicitly recorded selling, so an abandoned loser would never trip the
    breaker — under-counting losses in exactly the dangerous direction.
    *Acceptance:* a losing-streak fixture flips the panel to "circuit breaker
    active" and suppresses new entries.

19. **Respect the core/trading capital split in per-pick sizing.**
    `pipeline.py:485` uses `float(re_cfg.capital)` directly, ignoring
    `core/risk.py::_capital_for_book`, so a user who sets the documented split
    gets dashboard picks sized off the **full** pool — double the shares of the
    `platform` path for the same pick.
    *Acceptance:* with `core_capital`/`trading_capital` set, dashboard sizing
    matches `platform` sizing for the same candidate.

20. **Carry sector-RS provenance.** `regime.py::compute_sector_rs_enriched`
    overwrites the constituent-averaged value with a genuine NSE sector-index
    return for the ~9 mapped industries but returns a flat dict with no
    provenance, so Phase 0's circularity gate (`recoanalyzer/engine.py:361-375`)
    both discards a valid index number below 3 peers *and* states a false reason
    ("sector strength unavailable — only 1 recommended peer(s)" for a value that
    came from `^CNXIT` and was never self-referential; "from N recommended
    peers" for a value that came from an index). Return
    `(values, index_sourced: set[str])` and skip the peer gate for index-sourced
    industries.
    *Acceptance:* a 1-reco import in a mapped industry keeps the index-derived
    sector score with an accurate provenance string.

### Phase 5 — Honesty and documentation truthfulness

21. **Align `stage_health`'s clamp with its siblings.**
    `narrative/stage_health.py:12-13` clamps to 0..100 while all four siblings
    clamp to 5..95, so its seven scores can reach exactly 0/100 while
    `index.html:231-232` explicitly promises they are "capped at 95 ... keeps a
    false-certain 100/0 off screen". Change to `max(5.0, min(95.0, x))` and add
    the seven metrics to `test_honesty_invariants.py`, which currently omits them.
    *Acceptance:* the invariant test covers all stage-health metrics and passes.

22. **Correct every false README claim.** Verified false or misleading:
    (a) `narrative-backtest --mode report` **does not exist** (real flag is
    `--report`), and bare `screener narrative-backtest` falls through to
    `run_fit_and_gate` and **writes** `narrative_backtest.json`, changing future
    narrative scores, with no confirmation — the typed confirmation exists only
    in the dashboard. A user follows the README, errors, retries without the
    flag, and silently mutates calibration. **Fix by documentation only** — per
    the no-CLI-changes constraint, correct the README to name the real
    `--report` flag and warn in bold that a bare invocation writes a calibration
    artifact. (Requiring an explicit `--fit` would be the safer fix but is a
    breaking CLI change; recorded in Out of Scope, and the residual footgun
    stays until someone lifts that constraint.)
    (b) `.state/ui_state.json` is marked "safe to delete" but now holds the
    `closed_positions` realized-P&L ledger; `narrative_backtest.json`,
    `strategy_validation_<name>.json` and `tqs_features.yaml` are missing from
    the files-on-disk table entirely.
    (c) the compounders criteria list: "EPS CAGR" is really net-income CAGR,
    "no collapse year" is only "never loss-making" (a 90% profit drop passes),
    "flat-or-falling D/E" has an undisclosed 5% tolerance and compares only
    newest-vs-oldest.
    (d) `earnings.csv` auto-populate runs only in `cli.py:153`'s `cmd_scan`, not
    in `app.py`'s `run_scan_background` — dashboard-only users never get it and
    the 0.10-weight event-risk component stays dormant for them. **Decision:**
    wire it into `run_scan_background` too — consistent with "everything in the
    web app", and it is the dashboard-only user who is currently worst served.
    Keep it inside the same degrade-gracefully try/except so a throttled NSE
    never breaks a scan.
    (e) the pledge veto reaches only the Reco Analyzer (`shareholding.py` is
    imported solely by `recoanalyzer/engine.py:38`); `filters/risk.py::risk_vetoes`
    never consults it, so a 40%-pledged stock can be a top momentum pick or a
    "compounder". Per **Decision 5**, wire it into `risk_vetoes` (safe because it
    stays dormant until `shareholding.csv` exists). The veto reason must name the
    pledge level and the `as_of` date so an exclusion is never mysterious, and
    this must land *after* step 24c's BOM fix or it silently no-ops on
    Excel-written CSVs.
    *Acceptance:* every documented flag exists (verified by running
    `uv run screener <cmd> --help` for each), and no README sentence describes
    behaviour the code does not have.

23. **Resolve the dead features the README advertises.** For each, either wire
    it or delete the claim — do not leave it dangling:
    `parameter_sensitivity_sweep` (`narrative/backtest.py:1549`, no caller
    anywhere; README says the report ships its plateau/spike verdict);
    `breakout_retest` (`patterns.py:106`) and `vcp_multi_leg` (`patterns.py:138`)
    are test-only while `strategies/breakout.py:6,27` still uses the **old**
    single-ATR `volatility_contraction` that `vcp_multi_leg` was written to
    replace — per **Decision 6**, swap `vcp_multi_leg` in (verified
    `volatility_contraction` has exactly one caller, so nothing else is
    orphaned) and either delete the old function or keep it as an
    explicitly-documented short-history fallback, never as dead code;
    `sector_intelligence.py::sector_breadth` has no caller.
    *Acceptance:* a grep for each symbol finds a production caller, or the
    README/docstring no longer claims it is live. Add an invariant-style test
    asserting no advertised detector is test-only, if cheap.

24. **Fix the remaining correctness bugs in new modules.**
    (a) `compounder.py:65` filters `de_series` on truthiness, so a **debt-free**
    company is dropped and reported as "debt/equity rising" — rejecting exactly
    the population the screen exists to find, with a fabricated reason. Use
    `is not None` and return "debt/equity unknown" below 2 points.
    (b) `watchlist.py` precedence checks the cross before `invalidate_by`, so an
    EXPIRED entry still fires TRIGGERED and sends a desktop notification. Order
    should be expired → invalidated → crossed → approaching.
    (c) `shareholding.py:45` opens the CSV without an encoding, so an
    Excel-written BOM makes the first header `﻿symbol` and silently
    disables the P1 pledge veto entirely. Use `encoding="utf-8-sig"`.
    (d) `sector_intelligence.py` computes `pct_short` and `pct_long` over
    *different* sector cohorts, so adding one short-history index flips every
    other sector's quadrant. Restrict to sectors having both windows before
    ranking. Also `fetch_fn(ticker, period + 30)` passes calendar days against a
    trading-session guard, so a holiday-heavy quarter silently returns `{}` for
    every sector.
    (e) `config.yaml`'s `value.pe_max_by_sector` key `fmcg` never matches — the
    NSE string is `"Fast Moving Consumer Goods"`, so all 28 such names keep the
    base cap, the exact opposite of intent. One-word rename.
    *Acceptance:* one test per sub-item, each failing before the fix.

25. **Repair the UI drift left by five successive editors of `index.html`.**
    The regime-override warning div (`:138`) was orphaned under the "Sector
    rotation" `<h2>` (`:136`) by an insertion collision — forcing a regime now
    shows the warning below the sector table instead of beside the dropdown.
    `class="badge amber"` (`:453,:462`) and `class="card"` (`:587`) reference CSS
    rules that do not exist (`--amber` is a *variable*; only `.narr-card` /
    `.thesis-card` are defined), so the "weakening" quadrant pill — which
    `sector_intelligence.py:120-134` always emits — and the held-pullback cards
    render unstyled. `pullback_quality` is rendered at `:982` but missing from
    the 6-metric legend (`:241-243`), from the flattening whose own comment says
    "the six stage-health metrics" (`:911-916`), and from the sort dropdown
    (`:277-288`) — the backend emits it and `cli.py:268` consumes it, so the UI
    is the stale side.
    *Acceptance:* every `class="..."` in `index.html` resolves to a defined rule;
    the override warning sits under the regime controls; the legend, flattening
    comment and sort list all agree on seven stage-health metrics.

### Phase 6 — Test integrity

26. **Repair tests that cannot fail.**
    `tests/test_filters_scoring.py:314` wraps its entire body in
    `if snap["close"] >= plan["breakout_confirmation"]:`, currently False, so
    **zero assertions execute**; `tests/test_regime_value.py:108` asserts
    `r["detected"] in (True, False)`; `tests/test_filters_scoring.py:269`
    compares three byte-identical `composite_score` calls (`f(x)==f(x)==f(x)`),
    leaving step 10's real acceptance (scan vs backtest vs calibrate agree on
    the same symbol/date) uncovered.
    *Acceptance:* each rewritten test fails when its target behaviour is
    reverted.

27. **Write the two acceptance fixtures plan 11 required but never got.**
    Step 26's core-book fixture (a 2-year Stage-2 advance with five 20-EMA
    touches yielding zero EXIT verdicts until the Stage-3 transition) does not
    exist anywhere — the closest tests use 400 bars, zero touches, and evaluate a
    single bar. Step 29's `long_df` is wired into `cli.py`'s compounders and
    `recoanalyzer/engine.py:117` but **not** `core/features.py:205`, which feeds
    the dashboard's `narrative_index` — so every dashboard "Long-term Uptrend"
    chip is still the daily read in costume, the exact thing step 29 existed to
    fix. **Decision:** compute the genuine weekly/monthly read in Phase 7's
    post-scan deep-data stage, which already fetches `long_lookback_days`
    history — so the marginal cost is near zero and no per-scan slowdown is
    introduced — and have the dashboard consume that. Additionally label the
    chip with the timeframe that actually produced it, so a daily-derived
    fallback can never again masquerade as a long-term read.
    *Acceptance:* the core-book fixture walks the full advance asserting zero
    EXITs; the dashboard's long-term label is either genuinely weekly or
    honestly labelled as daily-derived.

28. **Cover the untested step-20 knob.** `strategies.{momentum,swing}.max_hold_days`
    (`monitor.py:78-80`) — the core of per-strategy hold windows — is exercised by
    **zero** of the 600 tests.
    *Acceptance:* a test proves a swing position expires on the swing window,
    not the global `targets.holding_days_max`.

### Phase 7 — Post-scan deep-data stage + evidence-gated auto-enablement (requested)

Goal: a dashboard scan run on a well-connected machine also *produces* the
compounders screen and the validation evidence, and a strategy flips on **only**
when its own embargoed holdout gate passes — replacing today's "enabled because
a human asked" with "enabled because the evidence says so". Independently
shippable; can be done straight after Phase 2 if preferred, and it supersedes
Open Question 1 by making the answer mechanical.

**Scope constraints (explicit user direction):** everything here lives in the
web app. No new CLI command, flag, or status output; `screener/cli.py` should be
untouched by this phase. The deep-data work runs *after* the scan, never inside
it.

29. **Add the config block, default OFF.** In `config.yaml` under `strategies`:
    ```yaml
    auto_validate:
      enabled: false            # produce evidence after a scan
      auto_enable: false        # SEPARATE flag: act on that evidence
      auto_disable_on_fail: true    # fail-safe direction (see step 32)
      strategies: ["swing"]
      years: 5
      max_artifact_age_days: 90     # staleness guard
      min_days_between_runs: 7      # do NOT re-validate on every scan
    ```
    Two flags, not one, is deliberate: producing evidence and acting on it are
    different risk decisions, and someone will want the first without the second.
    Both default false so no existing install changes behaviour.
    *Acceptance:* with defaults, a scan is byte-identical to today's.

30. **Build one post-scan deep-data stage, in the web app only.** Hook into
    `web/app.py::run_scan_background` *after* picks are persisted — **not**
    `cli.py`. The CLI gains no new command, flag, or status output; `screener
    scan` behaves exactly as it does today. One stage does both deep-data jobs
    in sequence, because they need the same expensive history: (a) the
    compounders screen (step 6), then (b) strategy validation for each name in
    `auto_validate.strategies`. Guard the whole stage with its own
    `threading.Event` so a scan and a deep pass can't overlap, and persist each
    result independently so a failure in one doesn't lose the other.

    Picks must never be blocked or delayed — they are already written and
    visible before this stage starts. Honest cost note: validation needs
    `years*365 + 400` days per symbol (5y ≈ 2,225 days) versus a scan's 400,
    plus a point-in-time replay at `calibration.sample_every_days` (5) across
    every sampled date, so this stage will dominate the wall clock and cannot
    reuse the scan's cached 400-day frames. `min_days_between_runs` exists
    precisely so it does not run on every scan.
    *Acceptance:* a dashboard scan with `auto_validate.enabled: true` returns
    picks at today's speed, then populates the compounders panel and writes
    `strategy_validation_<name>.json`; with `min_days_between_runs` unmet the
    validation half skips with a logged reason; `screener scan`'s output and
    timing are byte-identical to today's; `git diff screener/cli.py` is empty
    for this phase.

31. **Gate the auto-enable on four conditions, all required.** Add
    `should_auto_enable(artifact, cfg) -> tuple[bool, str]` to
    `screener/validation.py`, returning a reason string in both directions:
    (a) `artifact["gate"]["passed"] is True` — note "insufficient holdout
    evidence" is **not** a pass and must never enable; (b) the artifact's
    `config_hash` matches the current config (same staleness discipline as
    `narrative/backtest.py::resolve_calibration`); (c) the artifact is newer than
    `max_artifact_age_days`; (d) `auto_enable` is true.
    *Acceptance:* unit tests for each of the four rejection paths, each
    asserting the returned reason names the failed condition.

32. **Write only to `config.user.yaml`, via the sanctioned path.** Use
    `web/settings.py::save_user_settings` — `strategies.<name>.enabled` is
    already in `_ALLOWED` (`settings.py:182`), so no whitelist change is needed,
    and that path already holds a `file_lock`. **Never** write `config.yaml` — it
    is the frozen, hash-stamped research config. Implement
    `auto_disable_on_fail` symmetrically: a strategy previously auto-enabled that
    later fails re-validation gets turned back off (fail-safe direction), but
    never disable a strategy the *user* enabled by hand — track provenance so
    automation only ever reverses its own decisions.
    *Acceptance:* `config.yaml` is unmodified after an auto-enable;
    `config.user.yaml` gains exactly the one key; a hand-enabled strategy is
    never auto-disabled.

33. **Sidestep the calibration-invalidation cascade — do NOT write config.**
    The trap: `core/utils.py::config_fingerprint` hashes the **fully merged**
    `cfg.as_dict()`, so writing `strategies.swing.enabled` into
    `config.user.yaml` changes the fingerprint, which makes `calibration.json`
    and `narrative_backtest.json` stale — and both silently revert to literature
    priors (`attach_evidence` reports "not calibrated"; `resolve_calibration`
    logs a staleness warning and returns `None`). Auto-enabling swing would
    de-calibrate the evidence blocks on *momentum* picks as a side effect.

    Verified: this is a **false dependency**. `calibration.py` never references
    `build_strategies` or any `strategies.*` key — it hardcodes the momentum gate
    stack (`ema_alignment` + `risk_vetoes` + `composite_score`), and
    `narrative_backtest.json` replays the narrative engine, not strategies.
    Neither artifact's validity depends on which strategies are enabled; the
    coupling exists only because the fingerprint hashes the whole config blob.

    **Decision — remedy (a'): keep enablement out of the config entirely.**
    Auto-enablement is recorded in, and read from, the validation artifact
    (`strategy_validation_<name>.json`), which lives outside `cfg.as_dict()`.
    `build_strategies(cfg)` gains one extra consult: when
    `auto_validate.auto_enable` is on, a strategy also counts as enabled if it
    has an artifact that is passing, fresh, and config-hash-matched. Nothing
    writes `config.user.yaml`; the fingerprint never moves; no artifact is ever
    re-stamped; `config_fingerprint` is left untouched.

    Rejected alternatives, and why:
    - **(a) exclude `strategies.*.enabled` from the fingerprint** — semantically
      correct, but it re-stamps every stored artifact once, forces a `calibrate`
      + `narrative-backtest` re-run, and edits a traceability primitive stamped
      on every report. Disproportionate cost for a problem that bites a handful
      of times in the platform's life. **Not worth it** — see the note below.
    - **(b) auto re-run calibration after a toggle** — turns a config write into
      a multi-hour job.
    - **(c) warn and let the user re-run `calibrate`** — leaves the platform
      running de-calibrated until someone notices the warning.

    Cost of (a'): enablement state now lives in two places (config for manual,
    artifact for automated). Mitigate by surfacing the effective state — and its
    provenance, "config" vs "evidence" — in the settings panel and the step-34
    audit trail. This is arguably *more* honest than a config write, because
    "enabled because the holdout gate passed" and "enabled because a human said
    so" are genuinely different facts and should not be flattened into the same
    boolean. It also makes `auto_disable_on_fail` fall out for free: a strategy
    stops counting as enabled the moment its artifact stops passing, with no
    write and no provenance-tracking needed to avoid clobbering a manual flag.
    *Acceptance:* after an auto-enable, `attach_evidence` still reports
    `calibrated: True` on a momentum pick and `config_fingerprint(cfg)` is
    unchanged — both pinned by a test. `config.user.yaml` and `config.yaml` are
    both byte-identical after an auto-enable. A manually-enabled strategy is
    unaffected by artifact state.

34. **Make every automatic config change loudly auditable.** Record each action
    via `StateStore` (an `auto_validate` block: timestamp, strategy, gate
    outcome, the four gate conditions, action taken, reason), surface it in the
    dashboard alert log the same way verdict-change alerts already are, and log
    at WARNING level. An automation that silently changes which strategies pick
    your stocks is unacceptable; the audit trail is the feature, not decoration.
    *Acceptance:* an auto-enable produces a dashboard alert entry and a log line
    naming the strategy, the holdout numbers, and the decision.

### Phase 8 — Follow-on enhancement (not required for correctness)

35. **Combine both loss sources for the circuit breaker.** Decision 3 makes
    `PickHistory().closed_returns()` the source, which is right today but has a
    known blind spot: it only sees picks the *system* generated. A position
    bought off-platform, or a system pick the user exited without the pick
    ledger resolving, is invisible to the breaker. The `closed_positions`
    realized-P&L ledger (Phase 1 of plan 11) sees exactly those — but has the
    opposite blind spot, since it only captures sales the user explicitly
    recorded, so an abandoned loser never registers.

    Supplement rather than replace: union the two by symbol+exit-date,
    de-duplicating where both describe the same exit (prefer the pick ledger's
    resolved outcome, which is computed rather than hand-entered), and feed the
    merged series to `circuit_breaker_status`. Report which sources contributed
    in the "Trade today?" panel so a breaker trip is explainable.
    *Acceptance:* a fixture with one system pick loss and one manually-recorded
    off-platform loss trips a breaker that neither source alone would trip; a
    fixture where both describe the *same* exit counts it once, not twice.
    *Deliberately deferred:* correctness does not depend on it, and getting the
    de-duplication wrong would double-count losses — which fails *toward*
    blocking entries, but on a false premise.

## Files Affected

| File | Action | Notes |
|------|--------|-------|
| screener/pipeline.py | MODIFY | un-hardcode `modes` (4), sizing entry (10), capital split (19), closed_returns (18), registry path (2) — **high blast radius** |
| screener/web/static/index.html | MODIFY | one section per strategy (5), compounders panel (6), auto-enable alerts (34), UI drift (25) — 5 prior actors |
| screener/web/app.py | MODIFY | post-scan deep-data stage (30), compounders + validation endpoints/`StateOut` (6), auto-enable audit (34), partials write path (16) — **the only new surface** |
| screener/web/state.py | MODIFY | `set_compounders` (6), `auto_validate` audit block (34), partials persistence (16) |
| screener/core/portfolio.py | MODIFY | qty-unknown fabrication (11), xirr guess (12) — money-facing |
| screener/fundamentals/derived.py | MODIFY | `_find_row` precedence (13) — affects every real symbol |
| screener/scoring/plan.py | MODIFY | entry/close basis reconciliation (14) |
| screener/scoring/recommender.py | MODIFY | stop floor + upside basis (14) |
| screener/monitor.py | MODIFY | NaN trail stop (15), partials (16) — **high blast radius** |
| screener/regime.py | MODIFY | restore `confidence` (17), sector provenance (20) |
| screener/recoanalyzer/engine.py | MODIFY | peer gate + provenance (20) |
| screener/narrative/stage_health.py | MODIFY | 5..95 clamp (21) |
| screener/scoring/value.py | READ | confirm the `fmcg` lookup path before renaming the config key |
| screener/sector_intelligence.py | MODIFY | cohort mismatch + lookback units (24d) |
| screener/strategies/compounder.py | MODIFY | debt-free rejection (24a), durability score for ranking (7) |
| screener/watchlist.py | MODIFY | status precedence (24b) |
| screener/shareholding.py | MODIFY | BOM encoding (24c) |
| screener/filters/risk.py | MODIFY | wire pledge veto, if chosen (22e) |
| screener/filters/patterns.py | READ | decide fate of `breakout_retest` / `vcp_multi_leg` (23) |
| screener/strategies/breakout.py | MODIFY | swap in `vcp_multi_leg`, if chosen (23) |
| screener/narrative/backtest.py | MODIFY | wire or drop `parameter_sensitivity_sweep` (23) |
| screener/core/features.py | MODIFY | `long_df` on the dashboard path (26) |
| screener/cli.py | READ (mostly) | **no new command/flag/status output** — user constraint. Only touched if 22d (earnings wiring) is resolved by moving the call; Phase 7 must leave it untouched |
| screener/earnings.py | READ | confirm the auto-populate entry point before rewiring |
| screener/web/settings.py | MODIFY | add `compounder` toggle (9) |
| screener/core/risk.py | READ | `_capital_for_book` is the function to reuse in (19); `circuit_breaker_status` consumes the merged series in (35) |
| screener/validation.py | MODIFY | `should_auto_enable` gate predicate (31); artifact is the source of auto-enablement (33) |
| screener/core/utils.py | READ | `config_fingerprint` is deliberately left UNCHANGED (33 remedy a') — the cascade is sidestepped, not paid for |
| screener/paths.py | READ | root-anchored `resolve()` is the *cause* of (1) — do not change it |
| config.yaml | MODIFY | `fmcg` key rename (24e), swing comment (8), compounders/watchlist keys |
| config.user.example.yaml | MODIFY | never updated by plan 11 despite being listed MODIFY |
| positions.example.yaml | MODIFY | document `partials` (16) |
| .gitignore | MODIFY | new state artifacts (3) |
| README.md | MODIFY | every false claim (22), swing policy (8), compounders (7) |
| tests/test_web.py | MODIFY | watchlist isolation (1) — **fix first** |
| tests/conftest.py | MODIFY | registry isolation (2) |
| tests/test_consolidation.py | MODIFY | swing freeze test (8) |
| tests/test_filters_scoring.py | MODIFY | two vacuous tests (26) |
| tests/test_regime_value.py | MODIFY | vacuous assertion (26) |
| tests/narrative/test_honesty_invariants.py | MODIFY | cover stage-health metrics (21) |
| tests/test_monitor.py | MODIFY | core-book fixture (27), hold-window (28) |
| tests/test_portfolio.py | MODIFY | qty-unknown, same-day xirr, tax boundary (11,12) |
| tests/** | CREATE | one test per fix; every step above lists its acceptance signal |

## Code Conventions to Follow

- **Background dashboard job** — copy `run_narrative_backtest_background` +
  `/api/narrative-backtest` + `/api/narrative-backtest/status` in
  `screener/web/app.py`: a module-level `threading.Event` guard, a daemon
  thread, `state.set_*(...)` on completion, `error=str(exc)[:300]` on failure,
  and a poll endpoint returning `{"running": bool, "last_result": ...}`.
- **StateStore persistence** — every write goes through a `StateStore` method
  holding `self._lock` and calling `self._save()` (atomic write + OS file lock).
  Freshest example: `set_narrative_backtest`.
- **Strategy pattern** — subclass in `screener/strategies/`, declare
  `required_features` / `horizon` / regime maps, build via `make_candidate`,
  register in `STRATEGY_REGISTRY` (see `strategies/momentum.py`).
- **Graceful degradation** — external fetches use try/except, log a warning,
  and continue with a *recorded reason*; never fabricate and never crash a scan
  (see `screener/data/nse_provider.py`).
- **Honesty labelling** — uncalibrated numbers carry an explicit tag at the
  point of display (`narrative/compose.py`'s "(heuristic · not backtested)");
  missing data scores neutral *with a reason string*.
- **Tests** — `tests/test_<area>.py` / `tests/narrative/test_<module>.py`,
  synthetic seeded OHLCV via `tests/conftest.py` helpers (`make_uptrend`,
  `make_ohlcv`, `make_healthy_pullback`) for determinism. Run `uv run pytest -q`.
  A test must fail when its target behaviour is reverted — several existing ones
  do not (step 25).

## Caveats and Risks

- **`pipeline.py` and `monitor.py` are high blast radius** — they feed the CLI,
  the dashboard, alerts, and pick history. Steps 4, 10, 15, 18, 19 all touch
  them; run the full suite after each, not just the new tests.
- **Step 4 widens what the dashboard shows.** Enabling swing in `run_scan` puts
  a strategy with no holdout evidence in front of the user with the same visual
  weight as calibrated momentum. Whatever Open Question 1 decides, the swing
  section needs a visible "unvalidated" marker — this is the honesty convention
  applied to the UI.
- **Step 6 must not slow scans.** Compounders needs `annual_financials` plus the
  ~2500-session deep fetch per symbol. Running it inline would add several
  network calls per symbol to every scan. The background-job pattern is
  mandatory, not stylistic.
- **Steps 10, 13, 14 change displayed numbers** — sizing, fundamentals-derived
  metrics, and targets will all move, mostly toward *less* flattering values.
  That is the point. Golden-ranking tests may need a documented re-baseline;
  cite the mechanism, and beware that the existing golden docstring already
  misattributes one prior move (TCS cheapness) and omits another (`plan.py`'s
  `risk_pct` basis change).
- **Two prior re-baselines sit on knife-edge thresholds** (1.0200 against a 1.0
  branch cutoff; 45.08 against a 45.0 ceiling). Step 14 touches that exact code
  path — expect goldens to move again, and add boundary tests this time.
- **Recalibration required after Phase 3.** Step 13 changes the fundamentals
  inputs and step 14 changes targets, so any `calibration.json` /
  `narrative_backtest.json` fitted on the old numbers is stale. The
  `config_hash` mechanism reverts them safely, but say so in CHANGES_LOG.
- **Do not "fix" `paths.resolve()`.** Its root-anchoring is deliberate (state
  must follow the project, not the CWD). Step 1 fixes the *fixtures*, not the
  resolver — changing it would silently relocate every user's state files.
- **The 24 MB `scan_registry.json` is user data.** Truncate or archive
  deliberately; do not delete as a side effect of step 2.
- **`positions.yaml` is tracked and holds real holdings** (SUNPHARMA, EMCURE).
  Any `.gitignore` change must not silently untrack it without the user's
  agreement.
- **No new dependencies** — `scipy` is transitive only; hand-roll anything
  numeric (existing precedent: `xirr`).
- **Phase 7 lets software change which strategies pick your stocks.** That is a
  categorically different risk from every other step here. Mitigations are load-
  bearing, not optional: both flags default off, `auto_enable` is separate from
  `enabled`, only `config.user.yaml` is ever written, automation may only reverse
  *its own* decisions (never a hand-set flag), "insufficient evidence" never
  counts as a pass, and every action is audited to the alert log.
- **Phase 7's trap was step 33's calibration cascade** — toggling a strategy via
  config changes the merged-config fingerprint, silently staling
  `calibration.json` and `narrative_backtest.json`. Remedy (a') avoids it by
  never writing config: enablement is read from the validation artifact, which is
  outside `cfg.as_dict()`. Verified the dependency was false anyway —
  `calibration.py` consults no `strategies.*` key. Pin with a test that
  `config_fingerprint(cfg)` is unchanged after an auto-enable.
- **Phase 7 step 30 is slow by nature** — a 5-year validation fetch is ~5.5x a
  scan's lookback per symbol plus a full point-in-time replay. On a 500-symbol
  universe expect this to dominate the run, and expect Yahoo rate-limiting (HTTP
  429) on a cold cache; batch the warm-up.

## Out of Scope

- New strategies, new data providers, broker/order integration, LLM features.
- Rewriting the Elliott-wave engine or the plan-10 statistical framework beyond
  the wiring fixes listed.
- Re-running `calibrate` / `narrative-backtest` / `validate-strategy` to
  *produce* evidence artifacts — this plan makes them correct and honest, it
  does not generate the evidence (no network in the dev sandbox).
- Migrating `.state/scan_registry.json`'s 24 MB of history to a real store.
- Point-in-time constituent history population (`data/universe_history/`).
- Enabling breakout / mean-reversion / trend-following (they stay frozen).
- Rewriting `paths.resolve()`'s anchoring semantics.
- **Any new CLI command, flag, or status output** (explicit user direction). The
  CLI benefits from shared fixes — `run_scan` evaluating every enabled strategy
  reaches `screener scan` for free — but gains no new surface of its own.
- Changing `narrative-backtest`'s CLI default to require `--fit` (was proposed in
  22a; dropped as a CLI change). The README must still be corrected to document
  the real `--report` flag and warn that a bare invocation writes calibration.

## Decisions (all seven resolved — final)

1. **Swing evidence policy → build Phase 7 and let the gate decide.** Replaces
   "enabled because a human asked" with "enabled because the embargoed holdout
   gate passed". **Interim posture until Phase 7 ships:** swing stays enabled
   (honouring the explicit request) but its dashboard section carries a visible
   "unvalidated — no holdout evidence yet" marker, and
   `test_unvalidated_strategies_ship_disabled` is rewritten to self-release
   only when an artifact with `gate.passed is True` exists on disk — so the
   freeze test stops contradicting `config.yaml`'s own comment without being
   silently neutered. Rejected: reverting swing to disabled (ignores the
   request) and leaving the amended test as-is (the test then guards nothing).

2. **`run_scan` evaluates every enabled scored strategy** — resolved by direct
   user direction ("add every strategy can to run scan"). Iterate whatever
   `build_strategies(cfg)` returns rather than any allow-list; `compounder` is
   the sole exclusion (pass/fail screen, no score, needs deep data). Enablement
   remains a separate config/evidence decision, so the three frozen strategies
   do not silently appear.

3. **Circuit breaker reads `PickHistory().closed_returns()`.** Settled by the
   method's own docstring — *"feeds the risk engine's drawdown
   circuit-breaker"* — and by `platform.py:194` / `daytrade/engine.py:203`
   already doing exactly this. Rejected: the `closed_positions` realized-P&L
   ledger, which only captures positions the user *explicitly* recorded selling
   via the UI; a user who abandons a loser without recording it would never trip
   the breaker, systematically under-counting losses in the direction that
   matters. The ledger stays a candidate future *supplement*, not the source.

4. **No CLI change to `narrative-backtest`** — resolved by the no-CLI-changes
   constraint. Step 22a becomes documentation-only: name the real `--report`
   flag and warn in bold that a bare invocation writes a calibration artifact.
   **Accepted residual risk:** the footgun remains — a user who runs
   `screener narrative-backtest` with no flag still silently mutates
   calibration. Revisit if the CLI constraint is ever lifted.

5. **Wire the pledge veto into `filters/risk.py::risk_vetoes`.** It is scoped as
   a P1 red flag; a 40%-pledged promoter stock surfacing as a top momentum pick
   or a "compounder" is precisely the failure the feature exists to prevent, and
   confining it to the Reco Analyzer leaves that hole open. Safe to wire because
   it is dormant until `shareholding.csv` is supplied, so nobody who has not
   opted in sees any behaviour change. Requirement: the veto reason string must
   name the pledge level and the `as_of` date, so an excluded stock is never
   mysterious. (Do this *after* step 24c's BOM-encoding fix, or the veto will
   silently no-op for Excel-written CSVs.)

6. **Swap `vcp_multi_leg` into `strategies/breakout.py`.** Verified
   `volatility_contraction` has exactly one caller — `breakout.py:6,27` — so the
   swap orphans nothing else, and leaving it means the README advertises a
   detector that no production path reaches. Breakout ships disabled, so blast
   radius is contained. Either delete `volatility_contraction` or keep it as an
   explicitly-documented fallback for histories too short to form N legs — but
   do not leave it as unreferenced dead code, which is the exact class of
   problem this plan exists to close.

7. **Untrack `positions.yaml` and `watchlist.yaml`; ship a
   `watchlist.example.yaml`.** Both are per-user state and `positions.yaml`
   currently holds real holdings (SUNPHARMA, EMCURE) — committing them leaks a
   portfolio into git history and means a fresh clone overwrites someone's
   positions. `git rm --cached` both plus the two `.lock` files, add all four to
   `.gitignore`, and create `watchlist.example.yaml` to mirror the existing
   `positions.example.yaml` onboarding path (verified absent today). **Care
   required:** untracking does not delete the working-tree file, but confirm the
   user has a backup of `positions.yaml` before the first `git rm --cached`,
   since a later `git clean` would then remove it.

## Acceptance Criteria

- [ ] A full `uv run pytest` leaves the repo-root `watchlist.yaml` and
      `.state/scan_registry.json` byte-identical.
- [ ] No `.patch` file or `.lock` file is tracked in git; `.gitignore` covers
      every new state artifact.
- [ ] With `strategies.swing.enabled: true`, a swing setup fixture produces a
      swing candidate from `run_scan` and it renders in its own labelled,
      honesty-marked dashboard section.
- [ ] Compounder results are reachable from the dashboard without a terminal,
      via a background job that does not slow a normal scan, and are ranked by a
      visible durability score with the "screen, not backtested advice" label.
- [ ] `sizing.capital_at_risk` equals a hand-computed `qty * (entry - stop)`
      using the *actual* entry, and the position-value cap is enforced against
      that entry.
- [ ] A qty-less position reports `None` money fields with a `qty_unknown`
      reason and is excluded from portfolio totals and `allocation_pct`.
- [ ] `xirr` returns `None` for same-day cashflows, a total loss, and
      non-convergence; the hand-verified case still returns `0.169154`.
- [ ] A fixture containing both a decoy and the correct yfinance label selects
      the correct row for revenue, EBIT, and cash.
- [ ] `target_2 <= high_52w` whenever upside came from the resistance branch.
- [ ] A 120-bar `book: core` position yields a verdict with a `None` trail stop
      and `POST /api/refresh` returns 200.
- [ ] All seven stage-health metrics are inside 5..95 and covered by
      `test_honesty_invariants.py`.
- [ ] Every flag documented in the README exists (verified per-subcommand via
      `--help`), and no README sentence describes behaviour the code lacks.
- [ ] Every detector/report the README advertises has a production caller, or
      the claim is gone.
- [ ] The three vacuous tests fail when their target behaviour is reverted.
- [ ] A core-book fixture walks a multi-year Stage-2 advance with repeated
      20-EMA touches and records zero EXIT verdicts until Stage 3.
- [ ] With `auto_validate` defaults (both flags false), a scan is behaviourally
      identical to today's.
- [ ] A scan with `auto_validate.enabled: true` writes
      `strategy_validation_<name>.json` after persisting picks, without delaying
      them, and skips re-validation inside `min_days_between_runs`.
- [ ] Auto-enable fires only on all four gate conditions; each of the four
      rejection paths is unit-tested and names its failed condition. An
      "insufficient holdout evidence" artifact never enables anything.
- [ ] **No config file is written by automation at all**; a hand-enabled
      strategy is unaffected by artifact state, and the settings panel shows
      each strategy's effective state plus its provenance (config vs evidence).
- [ ] After an auto-enable, momentum picks still report `calibrated: True`
      (remedy 33a/33b) or the run explicitly warns which artifacts went stale
      (33c) — pinned by a test either way.
- [ ] Every automatic config change appears in the dashboard alert log and at
      WARNING level in the log, naming strategy, holdout numbers, and decision.
- [ ] `uv run pytest -q` green, including `test_honesty_invariants.py`.
