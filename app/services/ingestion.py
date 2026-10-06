"""Provider-neutral normalization and persistence orchestration."""

from dataclasses import dataclass

from app.models.market import MarketPlatform, PriceObservation
from app.providers.market_data import MarketDataProvider, RawMarketObservation
from app.repositories.price_observations import PriceObservationRepository


@dataclass(frozen=True, slots=True)
class IngestionResult:
    fetched_count: int
    inserted_count: int
    duplicate_count: int


def normalize_observation(
    raw: RawMarketObservation,
    *,
    source: str,
) -> PriceObservation:
    """Validate raw provider values and create a normalized domain observation."""
    return PriceObservation(
        card_id=raw.card_id,
        platform=raw.platform,
        price=raw.price,
        observed_at=raw.observed_at,
        source=source,
    )


class MarketDataIngestionService:
    """Fetch, validate, normalize, and persist a complete provider batch."""

    def __init__(
        self,
        provider: MarketDataProvider,
        repository: PriceObservationRepository,
    ) -> None:
        self._provider = provider
        self._repository = repository

    async def ingest(self) -> IngestionResult:
        raw_observations = await self._provider.fetch_observations()
        # Normalize the full batch before writing any rows, so validation failure
        # does not persist a partial batch.
        observations = [
            normalize_observation(raw, source=self._provider.name)
            for raw in raw_observations
        ]
        inserted_count = await self._repository.save_many(observations)
        return IngestionResult(
            fetched_count=len(raw_observations),
            inserted_count=inserted_count,
            duplicate_count=len(observations) - inserted_count,
        )
