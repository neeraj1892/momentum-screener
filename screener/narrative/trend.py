"""Three-horizon trend read from the already-computed multi-timeframe `views`
dict (same input as confluence.py::check_consistency). No recomputation:

- long-term / intermediate come from each timeframe's Weinstein **stage**
  (Stage 2 = uptrend, Stage 4 = downtrend, Stage 1/3 = sideways) — the *trend*,
  not the last swing. Using the last leg's direction here reads a corrective
  bounce inside a Stage-4 decline as an "uptrend", which is exactly the
  incoherence this feature exists to kill.
- short-term = the current daily `leg.direction` — the same field scenarios.py
  keys off, so short-term trend and the primary scenario agree by construction.
"""

from __future__ import annotations

_DIR_LABEL = {"up": "Uptrend", "down": "Downtrend", "sideways": "Sideways"}


def _label(direction: str | None) -> str:
    return _DIR_LABEL.get(direction, "Unknown")


def _stage_dir(stage) -> str | None:
    if stage == 2:
        return "up"
    if stage == 4:
        return "down"
    if stage in (1, 3):
        return "sideways"
    return None


def _slope_direction(snapshot: dict | None, cfg) -> str | None:
    """Last-resort fallback shared by all three horizons: the sign of
    sma150_slope_pct against the configured flat epsilon. None only when
    the slope itself is unavailable — the one case 'Unknown' may render."""
    if not snapshot:
        return None
    slope = snapshot.get("sma150_slope_pct")
    if slope is None or slope != slope:  # NaN
        return None
    eps = (
        float(cfg.stage_analysis.slope_flat_eps_pct)
        if cfg is not None and cfg.get("stage_analysis")
        else 0.5
    )
    if slope > eps:
        return "up"
    if slope < -eps:
        return "down"
    return "sideways"


def trend_status(views: dict, leg, snapshot: dict | None = None, cfg=None) -> dict:
    """Returns {long_term, intermediate, short_term} each one of
    'Uptrend'|'Downtrend'|'Sideways'|'Unknown', plus 'aligned': bool and
    'conflict_note': str explaining any long-vs-short divergence.

    Each horizon falls back through the other timeframes' stages, then to
    the SMA-150 slope sign, before giving up — 'Unknown' should only render
    when the slope itself is unavailable (insufficient history)."""
    slope_dir = _slope_direction(snapshot, cfg)

    long_dir = None
    for tf in ("monthly", "weekly", "daily"):  # fallback longer → shorter
        d = _stage_dir(views.get(tf, {}).get("stage"))
        if d is not None:
            long_dir = d
            break
    long_dir = long_dir if long_dir is not None else slope_dir

    intermediate_dir = None
    for tf in ("weekly", "monthly", "daily"):  # fallback weekly → monthly → daily
        d = _stage_dir(views.get(tf, {}).get("stage"))
        if d is not None:
            intermediate_dir = d
            break
    intermediate_dir = intermediate_dir if intermediate_dir is not None else slope_dir

    short_dir = leg.direction if leg is not None else None
    short_dir = short_dir if short_dir is not None else slope_dir

    long_term = _label(long_dir)
    intermediate = _label(intermediate_dir)
    short_term = _label(short_dir)

    known = [d for d in (long_dir, intermediate_dir, short_dir) if d is not None]
    aligned = len(set(known)) <= 1

    conflict_note = ""
    if long_dir is not None and short_dir is not None and long_dir != short_dir:
        if long_dir == "up" and short_dir == "down":
            conflict_note = "Long-term uptrend intact; short-term pullback in progress"
        elif long_dir == "down" and short_dir == "up":
            conflict_note = "Long-term downtrend intact; short-term bounce in progress"
        elif long_dir == "sideways":
            conflict_note = f"Long-term range-bound; short-term {short_term.lower()}"
        else:
            conflict_note = (
                f"Long-term {long_term.lower()} diverges from short-term "
                f"{short_term.lower()}"
            )

    return {
        "long_term": long_term,
        "intermediate": intermediate,
        "short_term": short_term,
        "aligned": aligned,
        "conflict_note": conflict_note,
    }
