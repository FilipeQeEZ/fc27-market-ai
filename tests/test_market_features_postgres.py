"""PostgreSQL-backed end-to-end tests for feature history queries."""

import asyncio
from datetime import date, datetime, timedelta, timezone
import os
import sys
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.models import (
    MarketContextCaptureRunRecord,
    MarketIndexSnapshotRecord,
    MarketPlayerCaptureRunRecord,
    MarketPlayerSnapshotRecord,
    PriceRangeEventRecord,
)
from app.db.session import get_db_session
from app.main import app


def _database_url() -> str:
    value = os.getenv("TEST_DATABASE_URL")
    if not value:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL feature integration tests.")
    if not value.startswith("postgresql+psycopg://"):
        pytest.fail("TEST_DATABASE_URL must use PostgreSQL with psycopg.")
    return value


def _run(coroutine) -> None:
    if sys.platform == "win32":
        asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(coroutine)


def test_feature_api_uses_postgres_history_without_future_leakage() -> None:
    async def run() -> None:
        engine = create_async_engine(_database_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def override_session():
            async with sessions() as session:
                yield session

        player_capture_ids = [uuid4(), uuid4(), uuid4()]
        market_capture_id = uuid4()
        range_capture_id = uuid4()
        app.dependency_overrides[get_db_session] = override_session
        as_of = datetime(2026, 10, 1, 12, tzinfo=timezone.utc)
        try:
            async with sessions() as session:
                for capture_id, age, price in zip(
                    player_capture_ids, (10, 0, -5), (100_000, 110_000, 900_000)
                ):
                    captured_at = as_of - timedelta(minutes=age)
                    session.add(MarketPlayerCaptureRunRecord(
                        capture_id=capture_id,
                        url="https://www.futbin.com/27/market-player-list",
                        title="feature integration",
                        captured_at=captured_at,
                        observed_at=captured_at,
                        status="success",
                        quality_valid=True,
                        total_rows=1,
                        accepted_rows=1,
                        rejected_rows=0,
                        parsed_records=1,
                        rejections=[],
                    ))
                    session.add(MarketPlayerSnapshotRecord(
                        capture_id=capture_id,
                        player_id="m3-feature-integration",
                        player_name="Feature Integration",
                        player_url="https://www.futbin.com/27/player/feature-integration",
                        platform="pc",
                        current_price=price,
                        updated_text=None,
                        updated_age_seconds=None,
                        trend_percent=None,
                        ea_average=None,
                        difference_percent=None,
                        difference_coins=None,
                        ea_tax=None,
                        after_tax=None,
                        sales_url=None,
                        source="postgres-feature-test",
                        observed_at=captured_at,
                    ))

                context_captured = as_of - timedelta(minutes=30)
                session.add(MarketContextCaptureRunRecord(
                    capture_id=market_capture_id,
                    page_type="market",
                    url="https://www.futbin.com/27/market",
                    title="feature integration",
                    captured_at=context_captured,
                    observed_at=context_captured,
                    status="success",
                    quality_valid=True,
                    total_rows=2,
                    accepted_rows=2,
                    rejected_rows=0,
                    parsed_records=2,
                    rejections=[],
                ))
                session.add_all([
                    MarketIndexSnapshotRecord(
                        capture_id=market_capture_id,
                        platform=platform,
                        current_index=value,
                        momentum_percent=momentum,
                        source="postgres-feature-test",
                        observed_at=context_captured,
                    )
                    for platform, value, momentum in (("pc", 101.0, 1.0), ("ps", 99.0, -1.0))
                ])

                range_captured = as_of - timedelta(hours=2)
                session.add(MarketContextCaptureRunRecord(
                    capture_id=range_capture_id,
                    page_type="priceranges",
                    url="https://www.futbin.com/27/priceranges",
                    title="feature integration",
                    captured_at=range_captured,
                    observed_at=range_captured,
                    status="success",
                    quality_valid=True,
                    total_rows=1,
                    accepted_rows=1,
                    rejected_rows=0,
                    parsed_records=1,
                    rejections=[],
                ))
                session.add(PriceRangeEventRecord(
                    capture_id=range_capture_id,
                    event_index=0,
                    player_id="m3-feature-integration",
                    player_name="Feature Integration",
                    rating=90,
                    position="ST",
                    version="special",
                    old_min=100,
                    old_max=200,
                    new_min=80,
                    new_max=250,
                    updated_on=date(2026, 10, 1),
                    source="postgres-feature-test",
                    observed_at=range_captured,
                ))
                await session.commit()

            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                params = {"as_of": as_of.isoformat()}
                player = await client.get(
                    "/api/features/players/m3-feature-integration/pc", params=params
                )
                market = await client.get("/api/features/market", params=params)
                price_ranges = await client.get(
                    "/api/features/price-ranges",
                    params={**params, "player_id": "m3-feature-integration"},
                )

            assert player.status_code == 200, player.text
            player_data = player.json()
            assert player_data["latest_price"] == 110_000
            assert player_data["observation_count_24h"] == 2
            five_minute = next(item for item in player_data["window_changes"] if item["window"] == "5m")
            assert five_minute["status"] == "available"
            assert five_minute["absolute_change"] == 10_000

            assert market.status_code == 200, market.text
            market_data = market.json()
            assert {item["platform"]: item["current_index"] for item in market_data["platforms"]} == {
                "pc": 101.0, "ps": 99.0,
            }
            assert market_data["regime"] is None

            assert price_ranges.status_code == 200, price_ranges.text
            assert len(price_ranges.json()) == 1
            assert price_ranges.json()[0]["direction"] == "expanded"
            assert price_ranges.json()[0]["platform"] is None
        finally:
            async with sessions() as session:
                await session.execute(delete(MarketPlayerSnapshotRecord).where(
                    MarketPlayerSnapshotRecord.capture_id.in_(player_capture_ids)
                ))
                await session.execute(delete(MarketPlayerCaptureRunRecord).where(
                    MarketPlayerCaptureRunRecord.capture_id.in_(player_capture_ids)
                ))
                await session.execute(delete(PriceRangeEventRecord).where(
                    PriceRangeEventRecord.capture_id == range_capture_id
                ))
                await session.execute(delete(MarketIndexSnapshotRecord).where(
                    MarketIndexSnapshotRecord.capture_id == market_capture_id
                ))
                await session.execute(delete(MarketContextCaptureRunRecord).where(
                    MarketContextCaptureRunRecord.capture_id.in_([market_capture_id, range_capture_id])
                ))
                await session.commit()
            app.dependency_overrides.pop(get_db_session, None)
            await engine.dispose()

    _run(run())
