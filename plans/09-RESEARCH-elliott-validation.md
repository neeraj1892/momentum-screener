# Research: Why the Wave Read Is Marked "heuristic · not backtested"

**Step 11 of `plans/09-stage-elliott-trust-and-validation.md`.** No code in this
file — a write-up of the research findings that motivated plan 09's Steps 2–3
and that scope plan 10's validation work. Companion:
`plans/10-heuristic-backtest.md` (the backtest itself);
`plans/08-narrative-calibration.md` (superseded by plan 10 — see its own
supersession notice).

## Verdict up front

**The label is accurate, but not for the reason the question assumes.** The
blocker was never that Elliott Wave is "too interpretive to test." It was:

1. **Plan 08 — the calibration plan — was written and never implemented.**
   Nothing in the narrative engine has been backtested.
   `screener/narrative/rating.py`'s `build_action` still hardcodes
   `"calibrated": False`; there is no `calibrate.py`.
2. **What is displayed is not an Elliott engine.** `waves.py::label_legs`
   assigns exactly two labels — `impulse` if a leg agrees with the prevailing
   trend, `corrective` otherwise. No wave numbering (1‑2‑3‑4‑5 / A‑B‑C), no
   rule validation. As of plan 09 Step 3, the dashboard label was changed from
   `Elliott (heuristic)` to `Wave leg (heuristic)`
   (`screener/web/static/index.html:712`) precisely so the UI stops overselling
   what the code does.
3. **One real defect, independent of calibration — the look-ahead bug
   (limitation 3 below).** This has now been **fixed** (plan 09 Step 2, see
   below) — a precondition for plan 10 rather than an open blocker.

## Per-limitation verdict

| # | Candidate limitation | Applies? | Why it does / doesn't block backtesting | Reducible? |
|---|---|---|---|---|
| 1 | Subjective wave counting (multiple valid interpretations) | **No — not the blocker** | Real for genuine Elliott, but this engine has no counts to be subjective about: two labels from one deterministic rule (`waves.py::label_legs`, `screener/narrative/waves.py:47-104`). Same input always gives the same label. | N/A — already objective, just far less expressive than Elliott. |
| 2 | Non-deterministic algorithms that change with future price action | **Yes — partly** | `find_zigzag` (`screener/narrative/zigzag.py:23-67`) confirms a pivot only once price reverses `zigzag_pct`% from the running extreme (`config.yaml narrative.zigzag_pct`, default 5.0). The **final pivot is always provisional** (`zigzag.py:62-66`, "the running (unconfirmed) extreme becomes the final, still-open pivot") — so the current leg's `kind`, `primary_wave`, `trend_short`, correction class, and `action` can all repaint as new bars arrive. Not fatal, but a naive backtest would score labels the engine couldn't have known live. | **Yes, but not yet done.** Mark the final pivot `confirmed: False` and exclude unconfirmed legs from scored decisions (recommendation 3 below — **not implemented in plan 09**, deferred to plan 10's point-in-time replay harness), **and** enforce point-in-time evaluation (plan 10 Phase 3). |
| 3 | Look-ahead bias from pivot identification | **Yes — was a live defect, now fixed** | Two sources. (a) Zigzag confirmation lag, above — still present, see #2. (b) **The bug, now fixed (plan 09 Step 2):** `screener/narrative/__init__.py` used to derive a single scalar `trend_direction` from **today's** `sma150_slope_pct` and pass it to `label_legs`, which then labelled **every historical leg** with that one scalar. A leg from 200 sessions ago was classified using today's trend. As of this plan, `_sma150_slope_series()` (`screener/narrative/__init__.py:88-96`) computes the SMA‑150 slope-pct **at every date**, and `label_legs` (`screener/narrative/waves.py:47-63`) resolves each leg's trend via `_direction_asof()` (`waves.py:29-44`) — the slope **as of that leg's own end date**, via `pd.Series.searchsorted`, never a later value. `tests/narrative/test_waves.py::test_label_legs_uses_the_slope_as_of_each_legs_own_end_date` constructs a slope series that is negative early and positive late and asserts the early leg is labelled against the early (negative) slope, not the final one — and asserts the *old* scalar-based call would have mislabelled it. A second test (`test_label_legs_unchanged_when_slope_is_constant`) proves the fix is scoped to the varying case only. | **Done.** This was the hard precondition for plan 10 — backtesting the old, contaminated feature would have produced falsely good results. |
| 4 | Lack of explicit machine-readable Elliott rules | **Yes — completely** | Zero rules exist. None of the three hard rules (wave 2 doesn't retrace >100% of 1; wave 3 isn't the shortest impulse; wave 4 doesn't overlap wave 1) is implemented, so there is no rule-conformance to score and no way to reject an invalid count. | **Yes** — those three are objective and codable over the existing `Pivot`/`WaveLeg`. But it is a *new feature*; plan 09's recommendation was to prove the existing leg classifier's value **first** (recommendation 6, still standing — **not built**, and explicitly Out of Scope for plan 09). |
| 5 | Multiple alternate counts without objective ranking | **Yes — was true, now fixed (plan 09 Step 8)** | The alternate used to be produced by flipping the primary's label with a **decorative, arithmetic** confidence: `min(max(100-conf,5), max(conf-5,5))` — constructed to sit below the primary by formula, encoding no independent evidence. As of Step 8, `_count_score()` (`screener/narrative/waves.py:105-122`) scores **both** possible readings of the current leg independently over three named criteria (trend-alignment against the label_legs classification, size vs. the prior leg, Fibonacci-ratio proximity to canonical levels), and `_resolve_counts()` (`waves.py:125-141`) lets whichever reading scores higher become primary — even overturning `label_legs`'s own classification. `tests/narrative/test_waves.py::test_alternate_can_outscore_the_labeled_kind_and_become_primary` constructs exactly this case and asserts the swap happens. | **Done** — this converts limitation 5 from untestable-by-construction to testable: plan 10 can now ask "does the higher-scored count actually perform better?" |
| 6 | Human discretionary judgment | **No** | Fully deterministic: no LLM, no randomness, no manual input anywhere in `screener/narrative/*` (explicit style contract, plan 06 Phase 0, reaffirmed in this plan's Tech Stack Notes). Same history ⇒ same output. | N/A — not a blocker. |
| 7 | Missing historical labels / benchmark dataset | **Yes, but a red herring** | No labelled Elliott corpus exists, and building one needs discretionary human counts (reintroducing limitation 6). **But label accuracy is the wrong target.** The right one is benchmark-relative forward return, which needs **no** labelled Elliott data — only price history, which the screener already fetches. | **Sidestepped, not solved** — plan 10 tests *predictiveness*, not *count correctness*, so this limitation simply doesn't apply to the chosen validation target. |

## Can a deterministic approximation be backtested instead?

**Yes — and it already is one.** The `impulse`/`corrective` classifier is a
deterministic, config-driven function of zigzag pivots and MA slope
(`waves.py::label_legs`). With Step 2's look-ahead now fixed and Step 8's
alternate-ranking now independently scored, it is straightforwardly testable
via plan 10's harness: does an `impulse-up` leg predict positive
benchmark-relative forward return? Expect a weak edge — the classifier
largely restates MA slope, which is itself the cleanest, most load-bearing
signal in the codebase (see the table below) — and a null result here is a
real finding, not a bug in the classifier.

## What can be statistically validated today

All deterministic; all need only price history plus plan 10's harness.
Ranked by expected value per unit of effort — this table **is** plan 10
Phase 5's target list.

| Component | Testable? | Label / harness | Plan 10 |
|---|---|---|---|
| **Weinstein stage** | **Yes — highest value** | Forward relative return by stage bucket | Phase 5. Purely SMA-based ⇒ **no repainting, no pivot dependency**. The cleanest and most load-bearing thing in the codebase. Do first. |
| **`action` verb** | **Yes — the viability bar** | Cost-adjusted relative return per verb vs. stage-alone, tested **within Stage 2** | Phase 4 (B2). `rating.py::build_action` makes `action` a pure function of `stage` for stages 1/3/4 (only `stage == 2` branches on `trend_short`/`correction`/extension), so only the Stage-2 stratum carries information beyond the stage label itself — a marginal test elsewhere would be a tautology on 3/5 of the data. This is the test that decides whether the verb earns its place, and whether `portfolio_role` (plan 09 Step 9, deliberately keyed off `(stage, opportunity_rating, extension, correction)` rather than the `action` string) needs the demotion contingency exercised. |
| **14 evidence factors** | **Yes** | Per-factor IC + Wilson CI | Phase 5 |
| **7 health metrics** (6 original + `pullback_quality`, plan 09 Step 5) | **Yes** | Top-vs-bottom tercile spread | Phase 5 |
| **Breakout success rate** | **Yes** | Hit rate of 52w-high + volume breakout | Phase 5. Validates plan 09 Step 9's concrete breakout numbers (`confirmation_levels.rr_at_current` / `rr_at_breakout`) directly. |
| **Correction classes (5, incl. `Trend Weakening` from plan 09 Step 5)** | **Yes** | Resumption rate by class | Phase 5. Depended on Step 2's look-ahead fix (reads `longest_impulse_pct`, which was contaminated pre-fix). |
| **Scenario probabilities** | **Yes** | Brier score + reliability curve | Phase 5. Currently a linear map off `evidence_score` (`scenarios.py`); reliability shows whether "72%" means anything. |
| **Risk model (plan 09 Step 6)** | **Yes** | Realized forward **max drawdown** by category | Phase 5 — one of plan 10's **three pre-registered primary hypotheses**. Return can't validate a risk score; drawdown can. |
| **Opportunity / execution quality (plan 09 Step 7)** | **Yes** | Forward return conditional on `opportunity_rating`, holding `rating` (structure) fixed | Phase 5. Directly tests whether "good trend, bad entry" (the item-5 split) actually predicts worse near-term outcomes than "good trend, good entry." |
| **Wave leg `kind`** | **Yes, now that Step 2 is fixed** | Forward return by (kind, direction) | Phase 5, flagged for repainting (limitation 2) since the final leg is always provisional. Expect weak edge. |
| **Alternate-count ranking (plan 09 Step 8)** | **Yes, now that confidence is independently scored** | Forward return when the ranking swaps vs. when it doesn't | Phase 5 — was "untestable while confidence was arithmetic"; Step 8 removed that obstruction. |
| **Elliott wave numbering** | **No** | — | Does not exist in the codebase. Nothing to test. |

## Actionable recommendations, status after plan 09

1. ~~**Fix the look-ahead first.**~~ **Done — Step 2.** Golden expectations that
   depended on `trend_quality` / `longest_impulse_pct` / correction class were
   re-checked; none were pinned to exact values derived from the buggy path,
   so no test values needed updating.
2. ~~**Relabel `Elliott (heuristic)` → `Wave leg (heuristic)`.**~~ **Done —
   Step 3.** `grep -n "Elliott" screener/` now returns only docstrings/comments
   explaining what the engine is *not* — enforced by
   `tests/narrative/test_honesty_invariants.py::test_cli_and_dashboard_render_the_qualifier`
   and by the runtime validator's `user_facing_elliott_claim` rule
   (`screener/narrative/validate.py`, Step 10).
3. **Mark the final zigzag pivot `confirmed: False`.** **Not done — still a
   recommendation.** This was never one of plan 09's eleven implementation
   steps; it remains future work, most naturally exercised inside plan 10's
   point-in-time replay harness (Phase 3) rather than as a standalone change.
4. **Run plan 10 Phases 1-5** targeting the **stage classifier and the
   `action` verb *within Stage 2***. Unchanged guidance: not the wave labels,
   and not `action` marginally (a tautology on 3/5 of the data). Plan 10
   fetches 10 years of history and benchmarks against an equal-weighted
   version of the test universe — both load-bearing, per plan 10's own design.
5. ~~**Make the alternate count independently scored.**~~ **Done — Step 8.**
   Converts limitation 5 from untestable to testable; see the table above.
6. **Only after Phase 4/5 show whether wave structure adds anything over the
   stage classifier**, consider a rule-validated Elliott engine (limitation
   4). Still **not built**, and explicitly Out of Scope for plan 09.
7. **Keep `calibrated: False` and the visible qualifier** until a holdout
   confirms something, per-component. Unchanged: every score plan 09 added
   (`risk_score`'s new derivation, `opportunity_score`, `execution_quality`,
   `pullback_quality`) carries the same `heuristic · not backtested` framing
   as `action` — enforced by the Step 10 validator and the honesty-invariant
   tests, never a fitted number presented as more certain than it is.

## Net effect on the original question

Of the seven candidate limitations, plan 09 fixed the two that were genuinely
fixable without new features (3 and 5) and left the two that require either a
new feature (4, deferred) or a harness plan 10 already owns (2's
point-in-time evaluation). The remaining three (1, 6, 7) never applied to
begin with, because this engine was never attempting genuine Elliott Wave
analysis. The `heuristic · not backtested` tag is accurate on both counts now:
heuristic, because it is a two-state leg classifier, not an Elliott count;
not backtested, because plan 08 was never implemented and plan 10 is the
mechanism that can honestly retire the tag, component by component.
