"""AMFI + mfapi.in mutual-fund data provider.

Two free, key-less sources (verified contract: `plans/mf-data-contract.md`):
- AMFI ``NAVAll.txt``  -> the full scheme universe + AMFI category, which lives
  in *grouping header lines* (``Open Ended Schemes(Equity Scheme - ...)``), not
  a column. A row inherits the most recent header above it.
- ``api.mfapi.in/mf/{code}`` -> per-scheme daily NAV history (newest-first,
  ``nav`` is a string, dates are ``dd-mm-yyyy``).

NAV is a single daily value (total-return for Growth plans) -- this is a 1-D
``Series``, NOT OHLCV. Do not reuse volume/ADTV/OHLC/liquidity concepts here.

Cache pattern mirrors ``yfinance_provider`` (12h TTL, disk parquet); the shared
``_safe``/``_fresh``/``_read_cache``/``_write_cache`` helpers are reused from it
rather than duplicated.
"""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

import pandas as pd
import requests

from .yfinance_provider import _read_cache, _safe, _write_cache

log = logging.getLogger(__name__)

AMFI_NAVALL_URL = "https://www.amfiindia.com/spages/NAVAll.txt"
MFAPI_HISTORY_URL = "https://api.mfapi.in/mf/{code}"

# Sector keywords -> canonical sector, checked in order (first hit wins). Only
# used for Sectoral/Thematic funds; AMFI has no per-sector category (contract
# correction), so the sector is derived from the scheme name. Anything that
# matches nothing falls into "Thematic (unclassified)" -- see classify_category.
_SECTOR_KEYWORDS: list[tuple[tuple[str, ...], str]] = [
    (("pharma", "health"), "Pharma & Healthcare"),
    (("bank", "financial", "bfsi", "finance"), "Banking & Financial Services"),
    (("technology", "digital", "infotech", "info tech"), "Technology"),
    (("infra",), "Infrastructure"),
    (("fmcg", "consumption", "consumer"), "Consumption"),
    (("energy", "power", "oil", "gas"), "Energy"),
    (("psu",), "PSU"),
    (("auto",), "Auto"),
    (("metal", "commodit"), "Metals & Commodities"),
    (("realty", "real estate"), "Realty"),
]

_THEMATIC_FALLBACK = "Thematic (unclassified)"


def _parse_navall(text: str) -> list[dict]:
    """Parse AMFI ``NAVAll.txt`` into scheme rows tagged with their category
    header and AMC (fund house). Pure -- no network, so it's unit-testable.

    Structure: a category header line (``... Schemes(<inner>)``) sets the
    category for everything below it; a plain text line with no ``;`` and no
    ``Scheme`` paren is an AMC name; a ``;``-delimited line is a scheme row.
    """
    rows: list[dict] = []
    current_category = ""
    current_amc = ""
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("Scheme Code"):
            continue
        if ";" in line:
            parts = line.split(";")
            if len(parts) < 6:
                continue
            code, isin_g, isin_r, name, nav, dt = (p.strip() for p in parts[:6])
            if not code.isdigit():
                continue
            rows.append(
                {
                    "scheme_code": int(code),
                    "isin_growth": isin_g or None,
                    "isin_div_reinvest": isin_r or None,
                    "scheme_name": name,
                    "fund_house": current_amc,
                    "amfi_category": current_category,
                }
            )
        elif "(" in s and "Scheme" in s:
            # category header, e.g. "Open Ended Schemes(Equity Scheme - Large Cap Fund)"
            current_category = s[s.find("(") + 1 : s.rfind(")")].strip()
        else:
            current_amc = s
    return rows


def _normalize_category(amfi_category: str) -> str:
    """Collapse the two AMFI naming generations to one form: ``Equity Schemes``
    -> ``Equity Scheme``, and the three sectoral variants to ``Sectoral/Thematic``.
    """
    c = amfi_category.replace("Schemes -", "Scheme -").replace("Schemes(", "Scheme(")
    low = c.lower()
    if "sectoral" in low or "thematic" in low:
        # "Sectoral Fund", "Thematic Fund", "Sectoral/ Thematic" -> one label
        head = c.split(" - ")[0]
        return f"{head} - Sectoral/Thematic"
    return c


def classify_category(
    scheme_name: str, amfi_category: str
) -> tuple[str, str, str | None]:
    """``(asset_class, category, sector_or_none)``.

    ``asset_class`` in {equity, debt, hybrid, solution, other}; ``category`` is
    the normalized AMFI category; ``sector`` is set only for Sectoral/Thematic
    equity funds, derived from name keywords (contract correction -- AMFI gives
    no per-sector label), falling back to "Thematic (unclassified)".
    """
    cat = _normalize_category(amfi_category)
    low = cat.lower()
    if low.startswith("equity"):
        asset_class = "equity"
    elif low.startswith(("debt", "income", "interval")):
        asset_class = "debt"
    elif low.startswith("hybrid"):
        asset_class = "hybrid"
    elif low.startswith("solution"):
        asset_class = "solution"
    else:
        asset_class = "other"

    sector = None
    if "sectoral/thematic" in low:
        name_low = scheme_name.lower()
        sector = _THEMATIC_FALLBACK
        for keywords, label in _SECTOR_KEYWORDS:
            if any(k in name_low for k in keywords):
                sector = label
                break
    return asset_class, cat, sector


def _plan_option(scheme_name: str) -> tuple[str, str]:
    """``(plan, option)`` parsed from the name -- AMFI has no structured field.
    plan in {Direct, Regular}; option in {Growth, IDCW}."""
    low = scheme_name.lower()
    plan = "Direct" if "direct" in low else "Regular"
    option = (
        "IDCW" if any(k in low for k in ("idcw", "dividend", "payout")) else "Growth"
    )
    return plan, option


def _is_direct_growth(scheme_name: str) -> bool:
    plan, option = _plan_option(scheme_name)
    return plan == "Direct" and option == "Growth"


class AMFIProvider:
    """Mutual-fund data provider over AMFI + mfapi.in (see module docstring)."""

    name = "amfi"

    def __init__(self, cache_dir: str | Path = ".cache", cache_ttl_hours: float = 12):
        self.cache_dir = Path(cache_dir)
        (self.cache_dir / "mf" / "nav").mkdir(parents=True, exist_ok=True)
        self.cache_ttl = pd.Timedelta(hours=cache_ttl_hours).to_pytimedelta()

    # -- universe ----------------------------------------------------------

    def list_schemes(
        self, refresh: bool = False, direct_growth_only: bool = False
    ) -> pd.DataFrame:
        """All schemes with ``{scheme_code, scheme_name, fund_house, asset_class,
        category, sub_category, sector, plan, option}``. NAV history is fetched
        separately per scheme (mfapi). Cached for the TTL; keyed on the day."""
        stem = self.cache_dir / "mf" / f"schemes_{date.today().isoformat()}"
        if not refresh:
            cached = _read_cache(stem, self.cache_ttl)
            if cached is not None and len(cached):
                df = cached
                return (
                    df[df["scheme_name"].map(_is_direct_growth)]
                    if direct_growth_only
                    else df
                )

        resp = requests.get(AMFI_NAVALL_URL, timeout=90)
        resp.encoding = (
            "utf-8"  # AMFI omits charset; requests guesses latin-1 -> mojibake in names
        )
        text = resp.text
        rows = _parse_navall(text)
        if not rows:
            raise LookupError("AMFI NAVAll.txt returned no scheme rows")
        df = pd.DataFrame(rows)
        classified = df.apply(
            lambda r: classify_category(r["scheme_name"], r["amfi_category"]),
            axis=1,
            result_type="expand",
        )
        df["asset_class"] = classified[0]
        df["category"] = classified[1]
        df["sector"] = classified[2]
        df["sub_category"] = df["category"].str.split(" - ").str[-1]
        plan_opt = df["scheme_name"].apply(lambda n: pd.Series(_plan_option(n)))
        df["plan"] = plan_opt[0]
        df["option"] = plan_opt[1]
        df = df.drop(columns=["amfi_category"])
        _write_cache(df, stem)
        return (
            df[df["scheme_name"].map(_is_direct_growth)] if direct_growth_only else df
        )

    # -- NAV history -------------------------------------------------------

    def get_nav_history(
        self, scheme_code: int | str, refresh: bool = False
    ) -> pd.Series:
        """Ascending date-indexed NAV ``Series`` (name ``nav``, float) for a
        scheme. Source: mfapi.in. 1-D by construction -- no OHLCV columns."""
        code = int(scheme_code)
        stem = (
            self.cache_dir
            / "mf"
            / "nav"
            / f"{_safe(str(code))}_{date.today().isoformat()}"
        )
        if not refresh:
            cached = _read_cache(stem, self.cache_ttl)
            if cached is not None and len(cached):
                return cached["nav"]

        payload = requests.get(MFAPI_HISTORY_URL.format(code=code), timeout=90).json()
        data = payload.get("data") or []
        if not data:
            raise LookupError(f"mfapi returned no NAV data for scheme {code}")
        idx = pd.to_datetime([d["date"] for d in data], format="%d-%m-%Y")
        nav = pd.Series(
            [float(d["nav"]) for d in data], index=idx, name="nav"
        ).sort_index()
        nav = nav[~nav.index.duplicated(keep="last")]
        _write_cache(nav.to_frame(), stem)
        return nav
