"""Stock-specific timelines — plans/09 step 9 (item 9). Measures this
stock's own median impulse/correction durations from the already-computed
`legs` list, reporting in weeks with the raw bar count for the hover.
Falls back to the stage playbook's generic horizons when there are too
few completed legs to measure, with `source` marking which was used so a
generic timeline never masquerades as stock-specific.
"""

from __future__ import annotations

import statistics

from .waves import WaveLeg

MIN_LEGS_TO_MEASURE = 4  # need at least ~2 completed cycles
_TRADING_DAYS_PER_WEEK = 5.0


def _timelines_cfg(cfg):
    n = cfg.narrative if cfg.get("narrative") else None
    return n.timelines if n and n.get("timelines") else None


def _bar_count(df_index, start, end) -> int:
    try:
        pos_start = df_index.searchsorted(start)
        pos_end = df_index.searchsorted(end)
        return max(0, int(pos_end - pos_start))
    except Exception:
        return 0


def _median_weeks(bars: list[int]) -> float | None:
    if not bars:
        return None
    return round(statistics.median(bars) / _TRADING_DAYS_PER_WEEK, 1)


def build_timelines(legs: list[WaveLeg], df_index, stage, horizons: dict, cfg) -> dict:
    """{short_term_expectation, intermediate_duration, long_term_horizon,
    review_frequency, source, bars}. source is 'measured' when there are
    enough completed legs, else 'stage prior' (the STAGE_PLAYBOOK horizons)."""
    m = _timelines_cfg(cfg)
    min_legs = int(m.min_legs_to_measure) if m else MIN_LEGS_TO_MEASURE

    impulse_bars = [
        _bar_count(df_index, leg.start.date, leg.end.date)
        for leg in legs
        if leg.kind == "impulse"
    ]
    correction_bars = [
        _bar_count(df_index, leg.start.date, leg.end.date)
        for leg in legs
        if leg.kind == "corrective"
    ]
    total_bars = sum(impulse_bars) + sum(correction_bars)

    if len(legs) >= min_legs and (impulse_bars and correction_bars):
        short_term_weeks = _median_weeks(correction_bars)
        intermediate_weeks = _median_weeks(impulse_bars)
        long_term_weeks = round((intermediate_weeks or 0) + (short_term_weeks or 0), 1)
        return {
            "short_term_expectation": f"~{short_term_weeks} weeks",
            "intermediate_duration": f"~{intermediate_weeks} weeks",
            "long_term_horizon": f"~{long_term_weeks} weeks per full cycle",
            "review_frequency": horizons.get("reassessment", "Weekly"),
            "source": "measured",
            "bars": total_bars,
        }

    return {
        "short_term_expectation": horizons.get("expected_pullback", "n/a"),
        "intermediate_duration": horizons.get("trend_continuation", "n/a"),
        "long_term_horizon": horizons.get("trend_continuation", "n/a"),
        "review_frequency": horizons.get("reassessment", "Weekly"),
        "source": "stage prior",
        "bars": total_bars,
    }
