# Strategy Drift & Recommendation Regression Audit

*Committee: Principal Quant Researcher, Momentum Trader, Value Investor, Portfolio Manager, Risk Manager, Principal Architect, Statistician, Product Manager. Stance per charter: the latest implementation is guilty until proven innocent. Every claim below is backed by a code-path fact, a measured experiment run during this audit, or is explicitly labeled unverifiable.*

---

## 1. Executive Summary — Answer to the Primary Question

**The accused components are innocent; a different defendant is guilty; and part of the charge is unverifiable.**

Three findings, each with evidence:

1. **TQS, Feature Blocks, evidence aggregation, normalization, and calibration preparation have NOT changed a single ranking — provably.** They are architecturally outside the selection path: TQS scores are *attached to* already-ranked picks. Measured during this audit: an identical scan with `tqs.enabled: true` vs `false` produced byte-identical rankings and composite scores (RELIANCE 86.84, WIPRO 86.59, both runs). This is now permanently enforced by `test_tqs_is_outside_the_ranking_path`. **The premise that TQS/blocks/normalization caused the recommendation change is refuted.**

2. **The quality/low-vol tilt in Momentum is real — but it is not drift. It is the original design.** The momentum composite has weighted fundamentals 15% + risk 10% since the platform's first commit, because the founding specification mandated exactly those weights ("Fundamentals 15%, Risk 10%"). Worse, the audit *measured* a mechanism that amplifies it: **coverage bias** — an identical chart scores **87.5 with rich Yahoo fundamentals vs 80.0 with missing fundamentals (+7.5 pts for being a well-covered large cap)**, because missing fields impute neutral-50 while covered quality names earn 90+. That is the Infosys mechanism, it has existed from day one, and it is against momentum purity. Verdict: the philosophy was compromised *at specification time*, not by recent engineering.

3. **The recent changes push in the OPPOSITE direction of the alleged drift.** The honesty fixes now *reject* low-volatility names: measured in this audit, an MRF-like profile (ATR 1.1% of price) produces raw structural upside of 4.4% — below the 5% band — and is **rejected**, where the old floor-inflation would have passed it with a fabricated 5%. The four unvalidated strategies were also frozen, and gates tightened. If today's platform recommends MRF in momentum mode, the cause cannot be the new gates; see §4 for what to demand.

**On Radico/SunPharma → Infosys/MRF specifically: unverifiable.** No artifacts of the "previous" scans exist (pick-history recording began recently; earlier outputs were not persisted). Per charter, we do not speculate — §4 specifies exactly what to capture so this question is answerable forever after. **Verdict summary: no revert is warranted (there is no coherent "previous ranking logic" that differs — the composite weights never changed); the coverage bias and the founding quality tilt require the fixes in §15, gated by the golden harness now installed.**

## 2. Strategy Philosophy Review (Phase 1)

- **Momentum** answers: *"what is most likely to keep moving over 20–30 sessions?"* Legitimate evidence: relative strength, trend structure, volume confirmation, sector leadership, regime support, setup geometry. Company quality answers a different question and may only *filter* (avoid frauds/garbage), never rank.
- **Value** answers: *"what quality asset is temporarily mispriced?"* Here fundamentals legitimately dominate; stabilization merely times the entry. (Committee note, Value Investor: with snapshot-only fundamentals this is honestly "quality pullback," as previously conceded.)
- **Breakout** answers: *"which consolidation is resolving upward with participation?"* Base quality + proximity + volume dominate; nothing else ranks.
- **Swing** answers: *"which strong trend just gave a low-risk re-entry?"* Trend quality + pullback geometry dominate.
- **T+3 / Brackets** answers: *"what will move 2–5% within days?"* Compression/participation dominate; fundamentals are irrelevant even as filters beyond fraud-level vetoes.
- **Future strategies** must declare their question at registration; §13's harness makes their ranking behavior a frozen contract.

## 3–4. Drift Analysis & Old-vs-New Comparison (Phases 3, 7)

**What actually changed in the selection path recently** (exhaustive, from the change history): (a) upside-floor removal + R:R gating on raw upside — *rejects* quiet names; (b) breadth minimum-universe guard — prevents spurious regime downgrades; (c) regime mapper over the 7-class engine — more paths to "caution" (Sideways/Correction within uptrends), which haircuts *confidence*, never reorders scores; (d) next-open backtest fills — no live effect; (e) sector-RS blend inside the RS component (25% of a 15% weight = 3.75% of composite) — the one genuine new ranking influence: it nudges stocks in leading sectors upward. If IT led the market on the day in question, Infosys gained ≤ ~2–3 pts from this vs a lagging-sector peer. **Engineering action: Keep** (it implements the founding spec's "sector leadership") — but its size is now documented.

**Mechanical side-by-side for the named stocks** (profiles, since historical artifacts don't exist): Radico/SunPharma-type picks win on RS + momentum blocks with mid fundamentals coverage; Infosys-type names bank +7.5 pts of coverage bias (measured) + fundamentals-block strength + possible sector-RS nudge; MRF-type names win the risk block (low beta/ATR) — but **now lose at the plan gate** (measured: below-band rejection). Conclusion: of the two "suspicious" names, one (MRF) is *less* likely under the new code than the old; the other (Infosys) is explained by a bias that predates every accused component.

**What to demand before re-litigating (Phase 9):** the platform now stamps every scan with config-hash + records every pick with full evidence. Capture the *actual* scan pair (dates, config hashes) whenever a "recommendations changed" concern arises. Without both artifacts, comparisons are folklore. **Engineering action: Needs More Data** — and the data pipeline to answer it is already live.

## 5. Recommendation Decomposition (Phase 4, from the audited run)

Weighted contribution to composite (component × weight), golden snapshot:

| | RELIANCE (86.84) | WIPRO (86.59) |
|---|---|---|
| Trend (25%) | +25.0 | +25.0 |
| Momentum (20%) | +16.1 | +17.7 |
| Volume (15%) | +13.2 | +14.4 |
| Rel. strength (15%) | +10.7 | +7.5 |
| Fundamentals (15%) | +13.9 | +13.9 |
| Risk (10%) | +7.9 | +8.0 |

Reading: RELIANCE outranks WIPRO *only* because of relative strength (+3.2) against WIPRO's better momentum/volume (+2.8) — a momentum-legitimate tiebreak. But note **fundamentals + risk contribute 21.8 pts (25% of the outcome) identically to both** — dead weight for discrimination among survivors, and pure tilt when coverage differs (§1.2). This decomposition (already produced per-pick by the platform's factor-contributions feature) is the Phase 4 deliverable *for every future pick automatically*.

## 6. Feature Importance Audit (Phase 5)

Empirical ICs are unmeasurable today (ledger too young — stated plainly, per charter). Logical audit with actions:
- **Relative strength — Increase** (founding spec calls it primary; 15% is below its station; target 20–25% *when evidence permits*). *Action: Re-weight — Needs More Data (ledger IC first).*
- **Trend — Keep** at 25%; it is the strategy.
- **Momentum indicators — Keep** 20%; internal RSI/ROC tapers remain folklore constants → TQS band-features will replace them with ranks. *Action: Modify (via TQS feature path), Needs More Data.*
- **Volume — Keep** 15% pending delivery-% upgrade (Intelligence Study P0).
- **Fundamentals in Momentum — Convert to Filter.** The 15% ranking weight plus coverage bias is the audit's proven distortion. Hard quality gates already exist (vetoes); ranking credit for ROE in a momentum product is category error. *Action: Convert to Filter (weight → 0, redistribute to RS/trend) — behind the golden harness + a config profile, activated only with ledger evidence per charter's revert rule.*
- **Risk block — Decrease to ~5% or Filter.** Beta/ATR caps already exist as vetoes; double-charging risk in ranking rewards placidity — the exact "low-volatility investing" drift Phase 7 warns of. *Action: Re-weight/Filter — same gating.*
- **Sector RS — Keep** (small, philosophy-aligned).

## 7. Feature Block Audit (Phase 6)

TQS blocks: `trend_momentum` deliberately merges the correlated price-family — correct (prevents double counting the platform's documented ρ>0.7 cluster). `setup_geometry` distinct — keep. `volatility_risk` — keep, but its *use* must become strategy-conditional weight-eligibility (a momentum strategy should be allowed to learn weight ≈ 0 here; the IC mechanism already permits this — no code change needed). `fundamental_quality` — keep as a block; **make weight-eligibility strategy-specific**: eligible for Value, filter-only for Momentum/Breakout/T+3 (one flag in the registry schema). `participation`, `market_context` — coherent. **No block merges/splits required; one schema field to add (`weight_eligible_strategies`).** *Action: Modify (registry schema), Low cost.*

## 8–9. Weight & Normalization Audits (Phases 10–11)

Weights: see §6 — the founding 25/20/15/15/15/10 was folklore then and is folklore now; the platform's own TQS design (IC + shrinkage) is the sanctioned replacement path. **No hand re-tuning now** — that would substitute new folklore for old, violating the charter's evidence rule. Normalization: TQS percentile ranks are *not in the ranking path* (verified), so they distorted nothing. The live composite's real normalization defects, both long-standing: (a) **missing-neutral-50 fundamentals imputation → coverage bias (measured +7.5)** — fixed automatically by filter-conversion (§6) or, if fundamentals stay ranked anywhere, by imputing the *cross-sectional median of covered peers* instead of a constant; (b) component scales are step-quantized differently (trend moves in 20-pt steps, fundamentals in ~7-pt steps), so nominal weights ≠ effective influence — the TQS rank-based framework dissolves this class of bug, another reason to migrate ranking onto it once calibrated. *Actions: (a) Modify; (b) Needs More Data → TQS v1.*

## 10. Recommendation Quality Review (Phase 8 — the Trader's chair)

Of the golden picks: RELIANCE-profile — *would trade*: stacked EMAs, RS positive, volume building, 2.0 R:R, clean invalidation. WIPRO-profile — *would trade smaller*: identical trend but RS barely positive (50.3) — a momentum trade without relative strength is a beta trade; evidence that the RS weight is too low to veto mediocrity (supports §6). Infosys-in-momentum generally — *would not trade on quality's account*: if it appears, it must be because RS/trend earned it; today it can arrive 7.5 pts subsidized. MRF-type — *correctly no longer offered* (below-band). Missing evidence for all: delivery %, earnings proximity (now flaggable), realized slippage (journal pending).

## 11. Historical Validation Requirements (Phase 9)

Insufficient evidence exists to say either "old" or "new" outperforms — **stated plainly**. Required before any weight migration: (1) ≥1 quarter of pick-ledger outcomes under current config (accumulating now, config-hash-stamped); (2) PIT-universe backtest of the current gates (Intelligence Study P0-5); (3) per-component rank-IC from the TQS fit; (4) the golden harness green throughout. The charter's revert clause is moot: **the composite ranking logic was never changed**, so there is nothing to revert *to* — the correct conservative action is *freeze* (harness) + *measure* (ledger), which this audit institutionalizes.

## 12–13. Regression Testing & Golden Dataset (Phases 13–14) — **DELIVERED**

Implemented during this audit (`tests/test_golden_ranking.py`): a frozen synthetic market snapshot with golden ranking, golden composite scores (to 1e-9), golden per-component contributions, golden rejection reasons and regime, plus the permanent architectural assertion that TQS cannot alter rankings. Any future change to gates/weights/normalization fails these tests and must update goldens *in the same commit with cited evidence* — recommendation drift is now a build failure, not a discovery. Scaling path: today 1 synthetic snapshot (deterministic, CI-fast); each real scan already persists picks + evidence + config-hash, so the 100–500-snapshot real golden set the charter requests *assembles itself* — a quarterly job snapshots (inputs-hash → expected outputs) into `data/golden/`. Similarity/stability metrics for the report: rank-order Kendall-τ vs golden, score max-delta, contribution max-delta, gate-set equality. *Action: Keep (built); extend quarterly.*

## 14. Architectural Findings (Phase 15)

Responsibility audit against the mandated separation: Strategies define philosophy ✓ (declarative gates/regimes); Evidence measures signals ✓ (feature registry); TQS summarizes ✓ and — critically — **does not yet rank, which this audit confirms and now enforces**; Calibration estimates probabilities ✓ (artifact-gated); Risk Engine sizes ✓; Portfolio pass allocates ✓. **One leak found:** the *legacy composite scorer* performs both signal measurement and philosophy weighting in one module with hand constants — the pre-TQS design the newer architecture was built to supersede. It is contained (single module), but it is where every defect in this audit lives (coverage bias, folklore weights, scale quantization). Long-term action already on the roadmap: ranking migrates onto the TQS evidence layer per-strategy once calibrated; the composite becomes a legacy profile behind the golden harness. *Action: Keep (containment) → Modify (migration, evidence-gated).*

## 15–19. Actions

**Immediate (this audit):** ✅ golden harness + TQS-isolation test (delivered); document coverage bias (§1.2) in README limitations. **Medium-term (evidence-gated, in order):** add `weight_eligible_strategies` to the feature registry; momentum profile with fundamentals→filter / risk→5% / RS→boost as a *config variant* A/B'd on the ledger against the incumbent — adopt only if it wins out-of-sample; median-of-covered-peers imputation wherever fundamentals still rank; migrate ranking to TQS evidence scores per strategy at calibration maturity. **Features to Remove:** none new (pattern bonus already removed; nothing else is dead weight). **Convert to Filters:** fundamentals (Momentum/Breakout/T+3); risk block partially (keep small residual or filter — decide on measured IC). **Make Strategy-Specific:** fundamental-quality weight eligibility; volatility-block eligibility.

## 20. Final Verdict

**Charge against TQS/Feature Blocks/normalization/calibration: NOT GUILTY — proven by experiment and now enforced by test.** **Charge against the platform's momentum purity: GUILTY, but the offense predates the accused** — the founding specification's own 15/10 quality-risk weights, amplified by a measured +7.5-point fundamentals coverage bias, mean Momentum has always been ~25% a quality-tilt strategy. The recent engineering, far from causing drift, *reduced* it (low-vol names now rejected on honest upside; unvalidated strategies frozen). No revert exists or is needed; hand-retuning weights today would replace old folklore with new folklore and is rejected under the committee's own evidence rule. The remedy is the one this audit installed and scheduled: **freeze behavior in the golden harness, let the ledger measure component ICs, convert fundamentals to a filter for momentum-family strategies under an evidence-gated config profile, and re-run this audit's decomposition automatically on every future change.** The platform's philosophy is now a tested contract instead of a memory.
