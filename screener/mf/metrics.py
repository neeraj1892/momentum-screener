"""Return & risk metrics on a NAV `Series` (1-D, ascending date index).

Pure functions. Labels and formula conventions mirror the equity backtest
engine (`screener/backtest/engine.py:compute_metrics`) for parity: negative
`max_drawdown_pct`, `sqrt(252)` annualization, `ddof=1`. Insufficient history
yields `None` for that metric rather than a misleading number.

NAV for a Direct-Growth plan is already total-return, so returns need no
dividend adjustment (contract anti-pattern guard).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

_TRADING_DAYS = 252


def _trailing_return(nav: pd.Series, offset: pd.DateOffset) -> float | None:
    """Fractional return from (last_date - offset) to the last NAV, or None if
    history doesn't reach that far back."""
    if len(nav) < 2:
        return None
    last_date = nav.index[-1]
    target = last_date - offset
    if nav.index[0] > target:  # not enough history
        return None
    base = nav.asof(target)
    if pd.isna(base) or base <= 0:
        return None
    return float(nav.iloc[-1] / base - 1)


def _cagr(nav: pd.Series, years: int) -> float | None:
    total = _trailing_return(nav, pd.DateOffset(years=years))
    if total is None:
        return None
    return float((1 + total) ** (1 / years) - 1)


def trailing_returns(nav: pd.Series) -> dict:
    """1m/3m/6m/1y trailing returns + 3y/5y CAGR, as percentages (None if the
    fund is too young for that window)."""

    def pct(x):
        return None if x is None else round(x * 100, 2)

    return {
        "ret_1m_pct": pct(_trailing_return(nav, pd.DateOffset(months=1))),
        "ret_3m_pct": pct(_trailing_return(nav, pd.DateOffset(months=3))),
        "ret_6m_pct": pct(_trailing_return(nav, pd.DateOffset(months=6))),
        "ret_1y_pct": pct(_trailing_return(nav, pd.DateOffset(years=1))),
        "cagr_3y_pct": pct(_cagr(nav, 3)),
        "cagr_5y_pct": pct(_cagr(nav, 5)),
    }


def rolling_consistency(nav: pd.Series, window: int = _TRADING_DAYS) -> dict:
    """Over every `window`-day (default ~1y) holding period: the share that
    ended positive and the worst one. Measures how reliably the fund compounds.
    None when history < one window."""
    if len(nav) <= window:
        return {"rolling_1y_consistency_pct": None, "rolling_1y_worst_pct": None}
    roll = (nav / nav.shift(window) - 1).dropna()
    if roll.empty:
        return {"rolling_1y_consistency_pct": None, "rolling_1y_worst_pct": None}
    return {
        "rolling_1y_consistency_pct": round(float((roll > 0).mean()) * 100, 2),
        "rolling_1y_worst_pct": round(float(roll.min()) * 100, 2),
    }


def risk_metrics(nav: pd.Series, rf: float = 0.0) -> dict:
    """Annualized volatility, max drawdown (negative), Sortino, Sharpe.
    `rf` is an annual risk-free rate (default 0 -> identical to the equity
    engine's rf-free Sharpe/Sortino)."""
    if len(nav) < 3:
        return {
            "vol_pct": None,
            "max_drawdown_pct": None,
            "sortino": None,
            "sharpe": None,
        }
    # a zero/garbage NAV point yields an inf pct_change; drop those so std/vol
    # aren't poisoned (some mfapi histories carry bad early points).
    daily = nav.pct_change().replace([np.inf, -np.inf], np.nan).dropna()
    running_max = nav.cummax()
    dd = (nav / running_max - 1) * 100
    downside = daily[daily < 0]
    rf_daily = rf / _TRADING_DAYS
    sd = daily.std(ddof=1)
    dsd = downside.std(ddof=1) if len(downside) > 1 else 0.0
    ann = np.sqrt(_TRADING_DAYS)
    return {
        "vol_pct": round(float(sd * ann) * 100, 2) if sd else 0.0,
        "max_drawdown_pct": round(float(dd.min()), 2),
        "sortino": (
            round(float((daily.mean() - rf_daily) / dsd * ann), 2) if dsd else 0.0
        ),
        "sharpe": round(float((daily.mean() - rf_daily) / sd * ann), 2) if sd else 0.0,
    }


def track_record_years(nav: pd.Series) -> float:
    if len(nav) < 2:
        return 0.0
    return round((nav.index[-1] - nav.index[0]).days / 365.25, 2)


def compute_metrics(nav: pd.Series, rf: float = 0.0) -> dict:
    """Full metric snapshot for one fund's NAV history."""
    return {
        **trailing_returns(nav),
        **rolling_consistency(nav),
        **risk_metrics(nav, rf=rf),
        "track_record_years": track_record_years(nav),
        "n_obs": int(len(nav)),
    }
