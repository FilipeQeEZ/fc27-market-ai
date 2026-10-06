"""Real PostgreSQL persistence tests; SQLite is intentionally not used."""

import asyncio
from datetime import datetime, timedelta, timezone
import os
import sys
from uuid import uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.models import PriceObservationRecord
from app.models.market import MarketPlatform, PriceObservation
from app.repositories.price_observations import PriceObservationRepository
from app.providers.test_market_data import TestMarketDataProvider
from app.services.ingestion import MarketDataIngestionService


def postgres_url() -> str:
    value = os.getenv("TEST_DATABASE_URL")
    if not value:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration tests.")
    if not value.startswith("postgresql+psycopg://"):
        pytest.fail("TEST_DATABASE_URL must use PostgreSQL with the psycopg driver.")
    return value


def make_observation(card_id: str, observed_at: datetime, price: int = 1200) -> PriceObservation:
    return PriceObservation(
        card_id=card_id,
        platform=MarketPlatform.PC,
        price=price,
        observed_at=observed_at,
        source="integration-test",
    )


def run_async(coroutine) -> None:
    """Use the event loop supported by psycopg async on Windows."""
    if sys.platform == "win32":
        asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(coroutine)


def test_save_and_read_price_observation_from_postgres() -> None:
    async def run() -> None:
        engine = create_async_engine(postgres_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        card_id = f"test-{uuid4()}"
        moment = datetime.now(timezone.utc)
        try:
            async with sessions() as session:
                repository = PriceObservationRepository(session)
                saved = await repository.save(make_observation(card_id, moment))
                duplicate = await repository.save(make_observation(card_id, moment, price=9999))
                rows = await repository.get_for_card(card_id, MarketPlatform.PC)
                assert saved.card_id == card_id
                assert duplicate == saved
                assert len(rows) == 1
                assert rows[0] == saved
        finally:
            async with sessions() as session:
                await session.execute(
                    delete(PriceObservationRecord).where(PriceObservationRecord.card_id == card_id)
                )
                await session.commit()
            await engine.dispose()

    run_async(run())


def test_repository_filters_card_platform_and_time_range() -> None:
    async def run() -> None:
        engine = create_async_engine(postgres_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        card_id = f"test-{uuid4()}"
        other_card = f"test-{uuid4()}"
        base = datetime.now(timezone.utc).replace(microsecond=0)
        try:
            async with sessions() as session:
                repository = PriceObservationRepository(session)
                await repository.save(make_observation(card_id, base, 1000))
                await repository.save(make_observation(card_id, base + timedelta(hours=1), 1100))
                await repository.save(make_observation(other_card, base, 2000))
                # Seed a second platform at the persistence boundary to verify platform filtering
                # without expanding the current PC-only domain enum.
                session.add(
                    PriceObservationRecord(
                        card_id=card_id,
                        platform="console",
                        price=1300,
                        observed_at=base,
                        source="integration-test",
                    )
                )
                await session.commit()

                card_rows = await repository.get_for_card(card_id, MarketPlatform.PC)
                assert len(card_rows) == 2
                assert {row.card_id for row in card_rows} == {card_id}
                ranged = await repository.get_for_card(
                    card_id,
                    MarketPlatform.PC,
                    start=base + timedelta(minutes=30),
                    end=base + timedelta(hours=2),
                )
                assert [row.price for row in ranged] == [1100]
        finally:
            async with sessions() as session:
                await session.execute(
                    delete(PriceObservationRecord).where(
                        PriceObservationRecord.card_id.in_([card_id, other_card])
                    )
                )
                await session.commit()
            await engine.dispose()

    run_async(run())


def test_test_provider_ingests_batch_idempotently_into_postgres() -> None:
    async def run() -> None:
        engine = create_async_engine(postgres_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        provider = TestMarketDataProvider()
        card_ids = [item.card_id for item in await provider.fetch_observations()]
        try:
            async with sessions() as session:
                await session.execute(
                    delete(PriceObservationRecord).where(
                        PriceObservationRecord.source == provider.name,
                        PriceObservationRecord.card_id.in_(card_ids),
                    )
                )
                await session.commit()
                repository = PriceObservationRepository(session)
                service = MarketDataIngestionService(provider, repository)
                first = await service.ingest()
                second = await service.ingest()

                assert (first.fetched_count, first.inserted_count, first.duplicate_count) == (4, 4, 0)
                assert second.fetched_count == 4
                assert second.inserted_count == 0
                assert second.duplicate_count == 4

                for raw in await provider.fetch_observations():
                    rows = await repository.get_for_card(raw.card_id, MarketPlatform.PC)
                    assert len(rows) == 1
                    assert rows[0].price == raw.price
                    assert rows[0].source == provider.name
        finally:
            async with sessions() as session:
                await session.execute(
                    delete(PriceObservationRecord).where(
                        PriceObservationRecord.source == provider.name,
                        PriceObservationRecord.card_id.in_(card_ids),
                    )
                )
                await session.commit()
            await engine.dispose()

    run_async(run())
