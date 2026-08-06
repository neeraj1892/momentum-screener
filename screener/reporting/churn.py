"""Pick-churn attribution — why did this scan's picks differ from the last?

The screener legitimately changes its picks when prices move. It also used to
change them when nothing about the stocks had changed at all: the relative-
strength percentile is measured against whichever symbols loaded that run, so a
handful of failed fetches silently re-scored the whole universe. Rather than
asking the reader to trust one or the other, this names every entry and exit and
attributes it — same as_of means the change cannot be price, so it was ours.

Pure function over two saved scan payloads (`registry.py::save_scan`); computes
nothing and fetches nothing.
"""

from __future__ import annotations


def _by_symbol(scan: dict, top_n: int) -> dict[str, dict]:
    return {c["symbol"]: c for c in (scan.get("candidates") or [])[:top_n]}


def _components(cand: dict) -> dict:
    return ((cand or {}).get("score") or {}).get("components") or {}


def _total(cand: dict) -> float | None:
    total = ((cand or {}).get("score") or {}).get("total")
    return float(total) if total is not None else None


def _component_deltas(before: dict, after: dict) -> list[dict]:
    """Per-component score movement, largest absolute change first."""
    b, a = _components(before), _components(after)
    out = [
        {
            "component": name,
            "before": round(float(b[name]), 1),
            "after": round(float(a[name]), 1),
            "delta": round(float(a[name]) - float(b[name]), 1),
        }
        for name in sorted(set(b) & set(a))
        if float(a[name]) != float(b[name])
    ]
    return sorted(out, key=lambda d: abs(d["delta"]), reverse=True)


def diff_scans(previous: dict | None, current: dict, top_n: int = 10) -> dict:
    """{as_of, previous_as_of, same_as_of, entered, exited, retained, ...}.

    `entered`/`exited` carry the composite score that moved and, where the
    symbol was scored in both runs, the component deltas behind it. When
    `same_as_of` is True the prices are identical by construction, so any churn
    is attributable to the scan itself (cohort composition, thresholds) and is
    flagged as `unexplained_by_price`.
    """
    cur = _by_symbol(current, top_n)
    if not previous:
        return {
            "as_of": current.get("as_of"),
            "previous_as_of": None,
            "same_as_of": False,
            "entered": [],
            "exited": [],
            "retained": sorted(cur),
            "cohort_before": None,
            "cohort_after": current.get("rs_cohort_size"),
            "cohort_changed": False,
            "unexplained_by_price": False,
            "note": "no prior scan to compare against",
        }

    prev = _by_symbol(previous, top_n)
    # the full prior candidate list, so an exit can be explained even when the
    # symbol is still scored but fell out of the displayed top-N
    prev_all = {c["symbol"]: c for c in (previous.get("candidates") or [])}
    cur_all = {c["symbol"]: c for c in (current.get("candidates") or [])}

    same_as_of = bool(
        current.get("as_of")
        and previous.get("as_of")
        and current["as_of"] == previous["as_of"]
    )
    cohort_before = previous.get("rs_cohort_size")
    cohort_after = current.get("rs_cohort_size")
    cohort_changed = bool(
        cohort_before and cohort_after and cohort_before != cohort_after
    )

    entered = [
        {
            "symbol": sym,
            "score": _total(cur[sym]),
            "previous_score": _total(prev_all.get(sym)),
            "was_scored_before": sym in prev_all,
            "component_deltas": _component_deltas(prev_all[sym], cur[sym])
            if sym in prev_all
            else [],
            "tied_with": cur[sym].get("tied_with") or [],
        }
        for sym in sorted(set(cur) - set(prev))
    ]
    exited = [
        {
            "symbol": sym,
            "previous_score": _total(prev[sym]),
            "score": _total(cur_all.get(sym)),
            "still_a_candidate": sym in cur_all,
            "component_deltas": _component_deltas(prev[sym], cur_all[sym])
            if sym in cur_all
            else [],
        }
        for sym in sorted(set(prev) - set(cur))
    ]

    return {
        "as_of": current.get("as_of"),
        "previous_as_of": previous.get("as_of"),
        "same_as_of": same_as_of,
        "entered": entered,
        "exited": exited,
        "retained": sorted(set(cur) & set(prev)),
        "cohort_before": cohort_before,
        "cohort_after": cohort_after,
        "cohort_changed": cohort_changed,
        "unexplained_by_price": bool(same_as_of and (entered or exited)),
        "note": _note(same_as_of, entered, exited, cohort_changed),
    }


def _note(same_as_of, entered, exited, cohort_changed) -> str:
    if not entered and not exited:
        return "picks unchanged"
    churn = f"{len(entered)} in / {len(exited)} out"
    if not same_as_of:
        return f"{churn} — a different trading date, so price movement explains it"
    reason = (
        "the RS reference cohort changed size, which re-scores every symbol"
        if cohort_changed
        else "scores moved without a price change — check the cohort and the "
        "tie band"
    )
    return f"{churn} on the SAME as_of — not explained by price: {reason}"


def diff_latest(registry, top_n: int = 10) -> dict | None:
    """Convenience: diff the two most recent saved scans. `all_scans()` is
    newest-first. Returns None when there is nothing to compare."""
    scans = registry.all_scans()
    if not scans:
        return None
    return diff_scans(scans[1] if len(scans) > 1 else None, scans[0], top_n)
