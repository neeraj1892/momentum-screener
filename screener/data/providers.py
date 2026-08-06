"""Provider registry: config feature flags -> live providers + capabilities.

Each entry declares the capabilities a provider WILL supply. Only yfinance
has an implementation today; the rest are declared interfaces. Enabling an
unimplemented provider does not break anything — it is reported as
"implementation pending" and its capabilities stay dark until a class is
registered here. Business logic never references providers directly; it
consumes the capability set and standardized features.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from ..config import Config
from .nse_provider import NSEProvider
from .provider import MarketDataProvider
from .yfinance_provider import YFinanceProvider

log = logging.getLogger(__name__)

# name -> (declared capabilities, factory or None if not yet implemented)
PROVIDER_REGISTRY: dict[str, tuple[frozenset, object]] = {
    "yfinance": (
        frozenset(
            {
                "eod_prices",
                "fundamentals_basic",
                "fundamentals_detailed",
                "annual_financials",
                "sector_indices",
            }
        ),
        lambda cfg, pcfg: YFinanceProvider(
            cache_dir=cfg.data.cache_dir,
            cache_ttl_hours=float(cfg.data.cache_ttl_hours),
            benchmark=cfg.universe.benchmark,
            deep_lookback_days=int(cfg.data.get("deep_lookback_days", 4200)),
        ),
    ),
    "nse": (
        # Only delivery_data/fii_dii_flows/earnings_calendar are
        # implemented (via nselib). eod_prices/market_breadth_official are
        # NOT implemented — dropped from the declared set so it doesn't
        # claim capabilities it lacks.
        frozenset({"delivery_data", "fii_dii_flows", "earnings_calendar"}),
        lambda cfg, pcfg: NSEProvider(
            cache_dir=cfg.data.cache_dir,
            cache_ttl_hours=float(cfg.data.cache_ttl_hours),
        ),
    ),
    "zerodha_kite": (
        frozenset(
            {
                "eod_prices",
                "intraday_prices",
                "live_quotes",
                "delivery_data",
                "order_book",
                "options_chain",
            }
        ),
        None,
    ),
    "upstox": (
        frozenset({"eod_prices", "intraday_prices", "live_quotes", "order_book"}),
        None,
    ),
    "fyers": (frozenset({"eod_prices", "intraday_prices", "live_quotes"}), None),
    "alphavantage": (
        frozenset({"eod_prices", "intraday_prices", "fundamentals_basic"}),
        None,
    ),
    "twelvedata": (frozenset({"eod_prices", "intraday_prices"}), None),
    "polygon": (frozenset({"eod_prices", "intraday_prices", "options_chain"}), None),
    "tradingview": (frozenset({"eod_prices"}), None),
}


@dataclass
class ProviderStack:
    """Everything the platform knows about its data layer."""

    primary: MarketDataProvider
    providers: dict[str, MarketDataProvider] = field(default_factory=dict)
    capabilities: frozenset = frozenset()
    pending: list[str] = field(default_factory=list)  # enabled, no impl yet

    def describe(self) -> dict:
        return {
            "primary": self.primary.name,
            "active": sorted(self.providers),
            "capabilities": sorted(self.capabilities),
            "implementation_pending": self.pending,
        }

    def provider_for(self, capability: str) -> MarketDataProvider | None:
        """Return whichever active provider (primary or secondary) supplies
        `capability`. Callers should route through this instead of assuming
        `self.primary` has it — the primary provider (yfinance) doesn't
        supply everything (e.g. delivery_data, fii_dii_flows)."""
        if capability in self.primary.capabilities:
            return self.primary
        for provider in self.providers.values():
            if capability in provider.capabilities:
                return provider
        return None


def build_provider_stack(
    cfg: Config, override_primary: MarketDataProvider | None = None
) -> ProviderStack:
    """Instantiate every enabled+implemented provider; union capabilities."""
    providers: dict[str, MarketDataProvider] = {}
    caps: set = set()
    pending: list[str] = []

    pconf = cfg.get("providers")
    for name, (declared, factory) in PROVIDER_REGISTRY.items():
        entry = pconf.get(name) if pconf else None
        enabled = bool(entry.enabled) if entry is not None else False
        if not enabled:
            continue
        if factory is None:
            pending.append(name)
            log.warning(
                "Provider '%s' enabled but implementation pending — "
                "capabilities %s not yet active",
                name,
                sorted(declared),
            )
            continue
        providers[name] = factory(cfg, entry)
        caps |= declared

    if override_primary is not None:
        primary = override_primary
        providers[primary.name] = primary
        caps |= set(primary.capabilities)
    else:
        primary_name = str(pconf.primary) if pconf else "yfinance"
        if primary_name not in providers:
            raise RuntimeError(
                f"Primary provider '{primary_name}' is not enabled/implemented; "
                f"active: {sorted(providers) or 'none'}"
            )
        primary = providers[primary_name]

    return ProviderStack(
        primary=primary,
        providers=providers,
        capabilities=frozenset(caps),
        pending=pending,
    )
