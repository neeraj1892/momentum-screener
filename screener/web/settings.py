"""User settings: schema, validation, persistence.

Only keys in SETTINGS_SCHEMA are user-editable — the whitelist keeps the
~140-parameter research config frozen (institutional review: config split).
Saving writes `config.user.yaml`, the overlay merged at every config load,
so CLI runs pick changes up immediately; the running dashboard applies
them after a restart (values are captured at startup).
"""

from __future__ import annotations

from pathlib import Path

import yaml

from ..config import Config
from ..paths import ROOT, file_lock

DEFAULT_USER_CONFIG = ROOT / "config.user.yaml"

UNVALIDATED = ("swing", "breakout", "mean_reversion", "trend_following")

SETTINGS_SCHEMA: list[dict] = [
    # --- Capital & Risk ----------------------------------------------------
    {
        "key": "risk_engine.capital",
        "label": "Portfolio capital (₹)",
        "type": "number",
        "min": 10_000,
        "max": 10_000_000_000,
        "section": "Capital & Risk",
        "help": "Total capital the position sizer works with.",
    },
    {
        "key": "risk_engine.risk_per_position_pct",
        "label": "Risk per position (%)",
        "type": "number",
        "min": 0.1,
        "max": 5,
        "section": "Capital & Risk",
        "help": "% of capital lost if a position hits its stop. 1% is standard.",
    },
    {
        "key": "risk_engine.max_position_pct",
        "label": "Max single position (% of capital)",
        "type": "number",
        "min": 1,
        "max": 100,
        "section": "Capital & Risk",
        "help": "Value cap on any one position.",
    },
    {
        "key": "risk_engine.max_total_positions",
        "label": "Max open positions",
        "type": "integer",
        "min": 1,
        "max": 30,
        "section": "Capital & Risk",
        "help": "Across all strategies.",
    },
    {
        "key": "risk_engine.max_per_sector",
        "label": "Max positions per sector",
        "type": "integer",
        "min": 1,
        "max": 10,
        "section": "Capital & Risk",
        "help": "Sector concentration cap.",
    },
    # --- Day trading ---------------------------------------------------------
    {
        "key": "daytrade.capital",
        "label": "Day-trade capital (₹)",
        "type": "number",
        "min": 10_000,
        "max": 10_000_000_000,
        "section": "Day trading",
        "help": "Sizing base for next-day bracket orders.",
    },
    {
        "key": "daytrade.risk_per_trade_pct",
        "label": "Risk per bracket (%)",
        "type": "number",
        "min": 0.1,
        "max": 5,
        "section": "Day trading",
        "help": "% of day-trade capital risked per bracket order.",
    },
    {
        "key": "daytrade.max_setups",
        "label": "Bracket orders per day",
        "type": "integer",
        "min": 1,
        "max": 10,
        "section": "Day trading",
        "help": "Maximum setups suggested per session.",
    },
    # --- Screening -----------------------------------------------------------
    {
        "key": "scoring.top_n",
        "label": "Picks per scan",
        "type": "integer",
        "min": 1,
        "max": 50,
        "section": "Screening",
        "help": "How many top candidates each scan returns.",
    },
    {
        "key": "universe.min_adtv_crore",
        "label": "Liquidity floor (₹ Cr traded/day)",
        "type": "number",
        "min": 1,
        "max": 1000,
        "section": "Screening",
        "help": "Raise this if you trade in size.",
    },
    {
        "key": "universe.min_price",
        "label": "Minimum stock price (₹)",
        "type": "number",
        "min": 1,
        "max": 10_000,
        "section": "Screening",
        "help": "Stocks below this are excluded.",
    },
    {
        "key": "targets.holding_days_min",
        "label": "Holding window min (sessions)",
        "type": "integer",
        "min": 5,
        "max": 250,
        "section": "Screening",
        "help": "Positional holding window, lower bound.",
    },
    {
        "key": "targets.holding_days_max",
        "label": "Holding window max (sessions)",
        "type": "integer",
        "min": 5,
        "max": 250,
        "section": "Screening",
        "help": "Positional holding window, upper bound.",
    },
    # --- Dashboard -------------------------------------------------------------
    {
        "key": "ui.monitor_interval_minutes",
        "label": "Monitor every (minutes)",
        "type": "integer",
        "min": 5,
        "max": 480,
        "section": "Dashboard",
        "help": "Background position re-check cadence.",
    },
    {
        "key": "ui.daily_scan_time",
        "label": "Auto-scan time (HH:MM, blank = off)",
        "type": "string",
        "pattern": r"^([01]\d|2[0-3]):[0-5]\d$|^$",
        "section": "Dashboard",
        "help": "Weekday auto-scan after market close.",
    },
    {
        "key": "ui.notifications",
        "label": "Desktop notifications",
        "type": "boolean",
        "section": "Dashboard",
        "help": "macOS notification on verdict changes and scans.",
    },
    # --- Earnings analysis ---------------------------------------------------
    {
        "key": "reco_analyzer.flags.analysis_quarterly_results",
        "label": "Quarterly results in analyzer",
        "type": "boolean",
        "section": "Earnings analysis",
        "help": "Adds a plain-language quarterly revenue/profit block to the "
        "Recommendation Analyzer when the data provider supports it "
        "(yfinance does, by default). Free, no AI/LLM involved.",
    },
    # --- Strategies ---------------------------------------------------------
    *[
        {
            "key": f"strategies.{name}.enabled",
            "label": f"Strategy: {name.replace('_', ' ')}",
            "type": "boolean",
            "section": "Strategies",
            "help": (
                "Ships enabled."
                if name in ("momentum", "value", "intraday")
                else "UNVALIDATED — no backtest evidence yet. Enable only "
                "after validating it yourself."
            ),
            "warning": name in UNVALIDATED,
        }
        for name in ("momentum", "value", "intraday", *UNVALIDATED)
    ],
    {
        "key": "strategies.compounder.enabled",
        "label": "Strategy: compounder",
        "type": "boolean",
        "section": "Strategies",
        "help": "Screen, not a scored/ranked scan strategy -- multi-year "
        "quality-durability check for the long-term core book. Run on "
        "demand from the dashboard's Compounders panel or `screener "
        "compounders`, never inside an ordinary scan.",
    },
]

_ALLOWED = {s["key"] for s in SETTINGS_SCHEMA}


def _lookup(cfg: Config, dotted: str):
    node = cfg
    for part in dotted.split("."):
        node = node.get(part) if isinstance(node, Config) else None
        if node is None:
            return None
    return node


def current_settings(cfg: Config) -> list[dict]:
    """Schema + the effective value of every setting."""
    out = []
    for item in SETTINGS_SCHEMA:
        entry = dict(item)
        entry["value"] = _lookup(cfg, item["key"])
        out.append(entry)
    return out


def validate_settings(values: dict) -> dict[str, str]:
    """-> {key: error}; empty dict = valid. Unknown keys are rejected."""
    import re

    errors: dict[str, str] = {}
    schema = {s["key"]: s for s in SETTINGS_SCHEMA}
    for key, val in values.items():
        if key not in _ALLOWED:
            errors[key] = "not a user-editable setting"
            continue
        s = schema[key]
        if s["type"] in ("number", "integer"):
            try:
                num = float(val)
            except (TypeError, ValueError):
                errors[key] = "must be a number"
                continue
            if s["type"] == "integer" and num != int(num):
                errors[key] = "must be a whole number"
            elif not (s["min"] <= num <= s["max"]):
                errors[key] = f"must be between {s['min']} and {s['max']}"
        elif s["type"] == "boolean":
            if not isinstance(val, bool):
                errors[key] = "must be true or false"
        elif s["type"] == "string":
            if s.get("pattern") and not re.match(s["pattern"], str(val)):
                errors[key] = "invalid format"
    # cross-field sanity
    lo, hi = values.get("targets.holding_days_min"), values.get(
        "targets.holding_days_max"
    )
    if (
        lo is not None
        and hi is not None
        and "targets.holding_days_min" not in errors
        and "targets.holding_days_max" not in errors
        and float(lo) > float(hi)
    ):
        errors["targets.holding_days_max"] = "must be >= the minimum"
    return errors


def save_settings(values: dict, path: str | Path | None = None) -> Path:
    """Merge validated values into config.user.yaml (whitelist-enforced)."""
    errors = validate_settings(values)
    if errors:
        raise ValueError(str(errors))
    target = Path(path) if path else DEFAULT_USER_CONFIG
    target.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(target):
        existing = {}
        if target.exists():
            existing = yaml.safe_load(target.read_text()) or {}
        for dotted, val in values.items():
            schema = next(s for s in SETTINGS_SCHEMA if s["key"] == dotted)
            if schema["type"] == "integer":
                val = int(float(val))
            elif schema["type"] == "number":
                val = float(val)
            node = existing
            parts = dotted.split(".")
            for part in parts[:-1]:
                node = node.setdefault(part, {})
                if not isinstance(node, dict):  # pragma: no cover
                    raise ValueError(f"config conflict at {part}")
            node[parts[-1]] = val
        target.write_text(
            "# User settings — managed by the dashboard Settings panel.\n"
            "# These overlay config.yaml (the frozen research config).\n"
            + yaml.safe_dump(existing, sort_keys=False)
        )
    return target
