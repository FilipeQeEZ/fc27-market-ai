"""Contracts for market data sources; no source integration is implemented yet."""

from datetime import datetime
from typing import Protocol, Sequence

from app.models.market import MarketPlatform, MarketPriceSnapshot


class MarketDataProvider(Protocol):
    """Interface implemented by each upstream market data provider."""

    @property
    def name(self) -> str:
        """Stable provider identifier stored with observations."""

    async def fetch_price_history(
        self,
        item_id: str,
        platform: MarketPlatform,
        *,
        start: datetime,
        end: datetime,
    ) -> Sequence[MarketPriceSnapshot]:
        """Return normalized observations in the requested time window."""
