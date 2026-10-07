"""PostgreSQL and HTTP integration tests for the M3.2 anomaly API."""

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
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL anomaly integration tests.")
    if not value.startswith("postgresql+psycopg://"):
        pytest.fail("TEST_DATABASE_URL must use PostgreSQL with psycopg.")
    return value


def _run(coroutine) -> None:
    if sys.platform == "win32":
        asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(coroutine)


def test_anomaly_api_reads_postgres_and_excludes_future_rows() -> None:
    async def run() -> None:
        engine = create_async_engine(_database_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def override_session():
            async with sessions() as session:
                yield session

        as_of = datetime(2026, 10, 3, 12, tzinfo=timezone.utc)
        player_ids = [uuid4(), uuid4(), uuid4()]
        market_ids = [uuid4(), uuid4(), uuid4()]
        range_id = uuid4()
        all_context_ids = [*market_ids, range_id]
        app.dependency_overrides[get_db_session] = override_session
        try:
            async with sessions() as session:
                for capture_id, minutes, price in zip(
                    player_ids, (10, 0, -5), (100_000, 120_000, 900_000)
                ):
                    observed = as_of - timedelta(minutes=minutes)
                    session.add(MarketPlayerCaptureRunRecord(
                        capture_id=capture_id,
                        url="https://www.futbin.com/27/market-player-list",
                        title="anomaly integration",
                        captured_at=observed,
                        observed_at=observed,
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
                        player_id="m3-anomaly-integration",
                        player_name="Anomaly Integration",
                        player_url="https://www.futbin.com/27/player/anomaly-integration",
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
                        source="postgres-anomaly-test",
                        observed_at=observed,
                    ))

                market_rows = (
                    (market_ids[0], as_of - timedelta(hours=1), 100.0, 0.0),
                    (market_ids[1], as_of - timedelta(minutes=30), 111.0, 0.0),
                    (market_ids[2], as_of + timedelta(minutes=5), 999.0, 99.0),
                )
                for capture_id, observed, pc_index, pc_momentum in market_rows:
                    session.add(MarketContextCaptureRunRecord(
                        capture_id=capture_id,
                        page_type="market",
                        url="https://www.futbin.com/27/market",
                        title="anomaly integration",
                        captured_at=observed,
                        observed_at=observed,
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
                            capture_id=capture_id,
                            platform="pc",
                            current_index=pc_index,
                            momentum_percent=pc_momentum,
                            source="postgres-anomaly-test",
                            observed_at=observed,
                        ),
                        MarketIndexSnapshotRecord(
                            capture_id=capture_id,
                            platform="ps",
                            current_index=100.0,
                            momentum_percent=0.0,
                            source="postgres-anomaly-test",
                            observed_at=observed,
                        ),
                    ])

                range_observed = as_of - timedelta(hours=2)
                session.add(MarketContextCaptureRunRecord(
                    capture_id=range_id,
                    page_type="priceranges",
                    url="https://www.futbin.com/27/priceranges",
                    title="anomaly integration",
                    captured_at=range_observed,
                    observed_at=range_observed,
                    status="success",
                    quality_valid=True,
                    total_rows=1,
                    accepted_rows=1,
                    rejected_rows=0,
                    parsed_records=1,
                    rejections=[],
                ))
                session.add(PriceRangeEventRecord(
                    capture_id=range_id,
                    event_index=0,
                    player_id="m3-anomaly-integration",
                    player_name="Anomaly Integration",
                    rating=90,
                    position="ST",
                    version="special",
                    old_min=100_000,
                    old_max=200_000,
                    new_min=60_000,
                    new_max=300_000,
                    updated_on=date(2026, 10, 3),
                    source="postgres-anomaly-test",
                    observed_at=range_observed,
                ))
                await session.commit()

            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                params = {"as_of": as_of.isoformat()}
                player_response = await client.get(
                    "/api/anomalies/players/m3-anomaly-integration/pc", params=params
                )
                market_response = await client.get("/api/anomalies/market", params=params)

            assert player_response.status_code == 200, player_response.text
            player_payload = player_response.json()
            assert player_payload["status"] == "anomaly"
            assert player_payload["anomalies"]
            player_move = next(item for item in player_payload["anomalies"]
                               if item["anomaly_type"] == "PRICE_MOVE_ANOMALY")
            assert player_move["actual_value"] == pytest.approx(20.0)

            assert market_response.status_code == 200, market_response.text
            market_payload = market_response.json()
            market_anomaly = next(item for item in market_payload["anomalies"]
                                  if item["anomaly_type"] == "MARKET_ANOMALY")
            assert market_anomaly["platform"] == "pc"
            assert market_anomaly["actual_value"] == pytest.approx(11.0)
            range_anomaly = next(item for item in market_payload["anomalies"]
                                 if item["anomaly_type"] == "PRICE_RANGE_ANOMALY")
            assert range_anomaly["player_id"] == "m3-anomaly-integration"
            assert range_anomaly["platform"] is None
        finally:
            async with sessions() as session:
                await session.execute(delete(MarketPlayerSnapshotRecord).where(
                    MarketPlayerSnapshotRecord.capture_id.in_(player_ids)
                ))
                await session.execute(delete(MarketPlayerCaptureRunRecord).where(
                    MarketPlayerCaptureRunRecord.capture_id.in_(player_ids)
                ))
                await session.execute(delete(PriceRangeEventRecord).where(
                    PriceRangeEventRecord.capture_id == range_id
                ))
                await session.execute(delete(MarketIndexSnapshotRecord).where(
                    MarketIndexSnapshotRecord.capture_id.in_(market_ids)
                ))
                await session.execute(delete(MarketContextCaptureRunRecord).where(
                    MarketContextCaptureRunRecord.capture_id.in_(all_context_ids)
                ))
                await session.commit()
            app.dependency_overrides.pop(get_db_session, None)
            await engine.dispose()

    _run(run())
