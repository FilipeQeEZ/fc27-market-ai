"""Run the deterministic test provider once against the configured database."""

import asyncio
import sys

from app.db.session import get_session_factory
from app.providers.test_market_data import TestMarketDataProvider
from app.repositories.price_observations import PriceObservationRepository
from app.services.ingestion import MarketDataIngestionService


async def run() -> None:
    factory = get_session_factory()
    async with factory() as session:
        service = MarketDataIngestionService(
            TestMarketDataProvider(),
            PriceObservationRepository(session),
        )
        result = await service.ingest()
        print(
            f"Fetched {result.fetched_count}; inserted {result.inserted_count}; "
            f"duplicates skipped {result.duplicate_count}."
        )


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(run())
