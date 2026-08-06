# Plan 14 — Deep History, Shared Once (fetch-deep, slice-per-caller)

> **Goal:** make one deep price fetch per symbol/day serve *every* strategy, so
> the ~10y history the narrative backtest fetches stops being single-use and
> becomes free deep context for momentum, compounder, the general backtest,
> calibration, regime history, and true multi-timeframe narrative.

## The problem, in one paragraph (verified, not assumed)

`yfinance_provider.py::_ohlcv` keys the OHLCV cache on
`{ticker}_{lookback_days}_{as_of}` (line ~86). Because `lookback_days` is in the
key, every distinct depth is a **separate file that never shares**: the momentum
scan (400), the compounder screen (2500), and the narrative backtest (~4050) each
fetch and cache the *same symbol's* prices independently. The compounder even
double-fetches (400 **and** 2500) for one symbol (`compounder.py:163,210`). The
10y file the backtest writes is read by nothing else. That is redundant network
load and deep history locked away from every strategy that isn't the backtest.

## The change (one file, provider-internal, callers untouched)

Key the cache on **ticker + as_of only**, always fetch the **deepest** history,
and return `tail(lookback_days)` per request. `get_ohlcv(symbol, N)` keeps its
exact signature and returns the exact same last-N-day window — it just comes from
one shared deep frame instead of a per-N fetch.

### Phase 0 — Documentation Discovery (DONE — cite these)

- Cache read/write/clip live in `_ohlcv` (`yfinance_provider.py`):
  `as_of = _last_completed_session(self.market_close)`;
  `stem = .../ohlcv/f"{_safe(ticker)}_{lookback_days}_{as_of}"`;
  `cached = _read_cache(stem, self.cache_ttl)`; on miss:
  `start = as_of - lookback_days` → `yf.download(...)` → `normalize_ohlcv` →
  `df = df.loc[: pd.Timestamp(as_of)]` → `_write_cache(df, stem)` → return.
- Callers of `get_ohlcv`/`get_benchmark_ohlcv` (all route through `_ohlcv`):
  `pipeline.py` (scan, 400), `compounder.py` (400 + 2500),
  `cli.py::cmd_narrative_backtest` (~4050), `backtest/engine.py` consumers,
  microcap. **None change** — same method, same returned window.
- `get_index_ohlcv` (sector indices, raw tickers, own `_idx` key) is a **separate
  concern — do not touch it.** Fundamentals cache is separate too.
- New config: `data.deep_lookback_days` (guarded `.get`, default ~4200 ≈ 11.5y —
  must cover the narrative backtest's `years*365+400 ≈ 4050`).

### Phase 1 — Rewrite `_ohlcv` to deep-once + slice

Copy the existing fetch/normalize/clip/write body; change only the key, the fetch
depth, and add a tail-slice. Sketch (final wording in code):

```python
def _ohlcv(self, ticker, lookback_days):
    as_of = _last_completed_session(self.market_close)
    deep = max(int(lookback_days), int(self.deep_lookback_days))
    stem = self.cache_dir / "ohlcv" / f"{_safe(ticker)}_{as_of}"   # no lookback
    cached = _read_cache(stem, self.cache_ttl)
    want_start = pd.Timestamp(as_of) - pd.Timedelta(days=lookback_days)
    if cached is not None and cached.index[0] <= want_start:
        return cached.loc[want_start:]                 # slice; identical bars
    # miss OR cached too shallow for this request → (re)fetch at `deep`
    start = datetime.strptime(as_of, "%Y-%m-%d") - timedelta(days=deep)
    ... existing download / normalize / clip-to-as_of ...
    _write_cache(df, stem)
    return df.loc[want_start:]
```

- The slice window `[as_of - N, as_of]` is byte-identical to what a direct fetch
  of N produced (same upper clip, same calendar-day lower bound) — this is the
  reproducibility contract the test pins.
- `deep = max(N, deep_lookback_days)` means even a shallow first request of the
  day fetches deep once; every later request (any depth ≤ deep) is a free slice.
- The `cached.index[0] <= want_start` guard refetches deeper only on the rare
  request that exceeds the cached span.

### Phase 2 — Config + wiring

- Add `data.deep_lookback_days: 4200` to `config.yaml` with a comment.
- Read it in `YFinanceProvider.__init__` via the provider's config path (match how
  `benchmark`/`pause_s`/`market_close` are threaded in from `_provider(cfg)` in
  `cli.py`/wherever the provider is constructed). Default in code if absent.

### Phase 3 — Verification

- [ ] **Reproducibility (the load-bearing test):** monkeypatch `yf.download` to
      return a synthetic 12y date-indexed frame. Assert `_ohlcv(t, 400)` equals the
      last-400-day window of `_ohlcv(t, 4050)`, both end at `as_of`, and the 400
      result is byte-identical (`.equals`) to a direct start=as_of−400 slice of the
      same source.
- [ ] **Deep-once:** across `get_ohlcv(t,400)` then `get_ohlcv(t,4050)`,
      `yf.download` is called **once** (second served from the shared cache).
- [ ] **Refetch on over-request:** `get_ohlcv(t,400)` then `get_ohlcv(t, deep+500)`
      triggers a second download.
- [ ] `uv run pytest tests/ -q` — no new failures vs baseline. Existing
      provider/pipeline/backtest tests still pass unchanged (same returned windows).
- [ ] A real momentum scan still produces identical picks/scores for a fixed
      `as_of` (the slice must not perturb any indicator).

### Anti-pattern guards

- Do **not** change `get_ohlcv`'s signature or any caller — the whole point is a
  transparent provider swap.
- Do **not** touch `get_index_ohlcv` or fundamentals caching.
- Do **not** use `period="max"` (unbounded, per-symbol variable) — a bounded
  `deep_lookback_days` keeps storage and behaviour predictable.
- Keep the completed-session clip (`df.loc[: as_of]`) and the incomplete-bar drop —
  removing them reintroduces the reproducibility bug plan-12 fixed.

## Caveats & risks

- **Heavier first fetch of the day.** The first request per symbol now downloads
  ~11y instead of 400d. Paid once/day, then every strategy reads free; **net fetch
  volume drops** (no more per-depth refetch, no compounder double-fetch).
- **Old cache files orphan.** Existing `{ticker}_{N}_{date}` parquet files are no
  longer read; they age out by the date in their name. Optional one-line note in
  `CHANGES_LOG`; no eviction added (ponytail: they're harmless and dated).
- **Storage grows** ~linearly with depth (11y × ~750 parquet). Compact; low
  hundreds of MB at most.
- **Blast radius is real but contained:** `_ohlcv` is the single chokepoint every
  price read flows through, so the reproducibility test + a real-scan pick-diff are
  the gates before shipping.
- **Sequencing:** implement **after** the in-flight narrative backtest finishes.
  Cache files don't collide (different stems), so it's technically safe in parallel,
  but sequencing avoids any confusion while validating.

## What downstream strategies get, once this lands (the payoff)

- **General `backtest` engine** — walk-forward any strategy over a full cycle, not
  ~1y.
- **Live narrative** — pass `long_df` to every scan cheaply ⇒ real weekly/monthly
  stages for all symbols (the spec deferred this *only* on fetch cost, now removed).
- **Compounder** — one fetch, not two.
- **Calibration / walk-forward validation, regime & breadth history, microcap
  lenses** — all get deep context for free.

## Out of scope

- Survivorship / point-in-time universe (`data/universe_history/`) — separate axis.
- Multi-provider fallback / bad-tick detection — separate axis.
- Any change to what strategies *decide*; this is a data-plumbing change only.
- A cache-eviction / size-cap policy — note the growth; don't build it yet.
