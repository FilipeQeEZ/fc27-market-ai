import asyncio
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.models.market import MarketPlatform
from app.providers.test_market_data import TestMarketDataProvider
from app.providers.market_data import RawMarketObservation
from app.services.ingestion import MarketDataIngestionService, normalize_observation


class RecordingRepository:
    def __init__(self) -> None:
        self.saved = []

    async def save_many(self, observations) -> int:
        self.saved.extend(observations)
        return len(observations)


def test_test_provider_returns_same_fixed_batch() -> None:
    provider = TestMarketDataProvider()
    first = asyncio.run(provider.fetch_observations())
    second = asyncio.run(provider.fetch_observations())

    assert first == second
    assert len(first) == 4
    assert {item.platform for item in first} == {"pc"}
    assert all(item.observed_at.tzinfo is not None for item in first)


def test_valid_batch_is_normalized_and_sent_to_repository() -> None:
    provider = TestMarketDataProvider()
    repository = RecordingRepository()
    result = asyncio.run(MarketDataIngestionService(provider, repository).ingest())

    assert (result.fetched_count, result.inserted_count, result.duplicate_count) == (4, 4, 0)
    assert len(repository.saved) == 4
    assert all(item.platform is MarketPlatform.PC for item in repository.saved)
    assert {item.source for item in repository.saved} == {provider.name}


def test_invalid_batch_is_rejected_before_repository_write() -> None:
    class InvalidBatchProvider:
        name = "invalid-test"

        async def fetch_observations(self):
            valid = await TestMarketDataProvider().fetch_observations()
            return (*valid[:1], RawMarketObservation("bad-card", "pc", 0, valid[1].observed_at))

    repository = RecordingRepository()
    with pytest.raises(ValidationError):
        asyncio.run(MarketDataIngestionService(InvalidBatchProvider(), repository).ingest())
    assert repository.saved == []


@pytest.mark.parametrize(
    ("raw", "source"),
    [
        (RawMarketObservation("card-1", "pc", 0, datetime(2026, 10, 6, tzinfo=timezone.utc)), "test"),
        (RawMarketObservation("card-1", "pc", 1200.5, datetime(2026, 10, 6, tzinfo=timezone.utc)), "test"),
        (RawMarketObservation("   ", "pc", 1200, datetime(2026, 10, 6, tzinfo=timezone.utc)), "test"),
        (RawMarketObservation("card-1", "playstation", 1200, datetime(2026, 10, 6, tzinfo=timezone.utc)), "test"),
        (RawMarketObservation("card-1", "pc", 1200, datetime(2026, 10, 6)), "test"),
        (RawMarketObservation("card-1", "pc", 1200, datetime(2026, 10, 6, tzinfo=timezone.utc)), "  "),
    ],
)
def test_invalid_provider_observations_are_rejected(raw, source) -> None:
    with pytest.raises(ValidationError):
        normalize_observation(raw, source=source)
