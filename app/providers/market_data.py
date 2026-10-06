"""Provider-neutral raw observations and market data provider contract."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, Sequence


@dataclass(frozen=True, slots=True)
class RawMarketObservation:
    """Untrusted, source-neutral values returned by a provider for normalization."""

    card_id: str
    platform: str
    price: int
    observed_at: datetime


class MarketDataProvider(Protocol):
    """Interface implemented by each upstream market data provider."""

    @property
    def name(self) -> str:
        """Stable provider identifier stored with observations."""

    async def fetch_observations(self) -> Sequence[RawMarketObservation]:
        """Return one batch of raw observations in a provider-neutral shape."""
