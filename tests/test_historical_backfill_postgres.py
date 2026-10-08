"""PostgreSQL integration tests for isolated historical graph persistence."""

import asyncio
from datetime import datetime, timezone
import os
import sys
from uuid import uuid4
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.models import HistoricalPlayerPricePointRecord
from app.models.historical_data import HistoricalGraphParseResult
from app.parsers.futbin_player_history import parse_futbin_player_history
from app.repositories.historical_player_prices import (
    HistoricalPlayerPriceRepository,
    HistoricalPointConflictError,
)


FIXTURE = Path(__file__).parents[1] / "fixtures" / "futbin_kika_506_outer.html"
CAPTURED_AT = datetime(2026, 10, 8, 12, tzinfo=timezone.utc)


def _database_url() -> str:
    value = os.getenv("TEST_DATABASE_URL")
    if not value:
        pytest.skip("Set TEST_DATABASE_URL and run Alembic upgrade head for historical persistence tests.")
    if not value.startswith("postgresql+psycopg://"):
        pytest.fail("TEST_DATABASE_URL must use PostgreSQL with psycopg.")
    return value


def _run(coroutine) -> None:
    if sys.platform == "win32":
        asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(coroutine)


def test_kika_fixture_persists_platform_views_idempotently() -> None:
    async def run() -> None:
        engine = create_async_engine(_database_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        test_source = f"futbin_player_page_test_{uuid4().hex}"
        try:
            parsed = parse_futbin_player_history(
                FIXTURE.read_text(encoding="utf-8"),
                captured_at=CAPTURED_AT,
                expected_player_id=506,
            )
            test_observations = tuple(
                item.model_copy(update={"source": test_source}) for item in parsed.observations
            )
            test_result = parsed.model_copy(update={"observations": test_observations})
            async with sessions() as session:
                repository = HistoricalPlayerPriceRepository(session)
                first = await repository.save_parse_result(test_result)
                assert first.inserted_records == 689
                assert first.duplicate_records == 0

            async with sessions() as session:
                repository = HistoricalPlayerPriceRepository(session)
                pc = await repository.get_for_player("506", "pc")
                ps = await repository.get_for_player("506", "ps")
                assert len(pc) == 342
                assert len(ps) == 347
                assert {row.graph_range for row in pc} == {"daily", "14_days"}
                assert {row.resolution for row in pc} == {"daily", "hourly_like"}
                assert min(row.observed_at for row in pc if row.graph_range == "daily") == datetime(
                    2026, 9, 16, tzinfo=timezone.utc
                )
                assert max(row.observed_at for row in ps if row.graph_range == "14_days") == datetime(
                    2026, 10, 6, 16, tzinfo=timezone.utc
                )
                assert all(row.source == test_source for row in pc + ps)
                assert all(row.captured_at == CAPTURED_AT for row in pc + ps)
                assert all(row.price > 0 for row in pc + ps)

            async with sessions() as session:
                repeated = await HistoricalPlayerPriceRepository(session).save_parse_result(test_result)
                assert repeated.inserted_records == 0
                assert repeated.duplicate_records == 689
                count = await session.scalar(
                    select(func.count()).select_from(HistoricalPlayerPricePointRecord).where(
                        HistoricalPlayerPricePointRecord.source == test_source
                    )
                )
                assert count == 689

            conflicting_observation = test_observations[0].model_copy(
                update={"price": test_observations[0].price + 1}
            )
            conflicting_result = parsed.model_copy(
                update={
                    "observations": (conflicting_observation, *test_observations[1:]),
                }
            )
            async with sessions() as session:
                with pytest.raises(HistoricalPointConflictError, match="different price"):
                    await HistoricalPlayerPriceRepository(session).save_parse_result(conflicting_result)
        finally:
            async with sessions() as session:
                await session.execute(
                    delete(HistoricalPlayerPricePointRecord).where(
                        HistoricalPlayerPricePointRecord.source == test_source
                    )
                )
                await session.commit()
            await engine.dispose()

    _run(run())
