"""PostgreSQL-backed M3.3 API integration and point-in-time coverage."""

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
from app.repositories.market_features import MarketFeatureRepository


def _database_url() -> str:
    value = os.getenv("TEST_DATABASE_URL")
    if not value:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL M3.3 integration tests.")
    if not value.startswith("postgresql+psycopg://"):
        pytest.fail("TEST_DATABASE_URL must use PostgreSQL with psycopg.")
    return value


def _run(coroutine) -> None:
    if sys.platform == "win32":
        asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(coroutine)


def test_event_regime_and_as_of_apis_use_postgres_and_exclude_future_rows() -> None:
    async def run() -> None:
        engine = create_async_engine(_database_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def override_session():
            async with sessions() as session:
                yield session

        as_of = datetime(2026, 10, 5, 12, tzinfo=timezone.utc)
        player_capture_ids = [uuid4() for _ in range(11)]
        market_capture_ids = [uuid4() for _ in range(43)]
        range_capture_ids = [uuid4() for _ in range(3)]
        future_range_id = uuid4()
        future_id = uuid4()
        future_at = as_of + timedelta(minutes=5)
        app.dependency_overrides[get_db_session] = override_session
        try:
            async with sessions() as session:
                for index, capture_id in enumerate(market_capture_ids):
                    if index < 26:
                        observed = as_of - timedelta(hours=30 - index)
                    else:
                        observed = as_of - timedelta(minutes=15 * (42 - index))
                    session.add(MarketContextCaptureRunRecord(
                        capture_id=capture_id, page_type="market",
                        url="https://www.futbin.com/27/market", title="M3.3 integration",
                        captured_at=observed, observed_at=observed, status="success",
                        quality_valid=True, total_rows=2, accepted_rows=2, rejected_rows=0,
                        parsed_records=2, rejections=[],
                    ))
                    pc_value = 115.0 if observed == as_of else 100.0
                    for platform, value in (("pc", pc_value), ("ps", 100.0)):
                        session.add(MarketIndexSnapshotRecord(
                            capture_id=capture_id, platform=platform, current_index=value,
                            momentum_percent=0, source="postgres-m33-test", observed_at=observed,
                        ))

                # Five separate player identities with same-direction source
                # observations inside one 15-minute interval form one cluster.
                for player_no in range(5):
                    for point_no, minutes_ago in enumerate((15, 0)):
                        capture_id = player_capture_ids[player_no * 2 + point_no]
                        observed = as_of - timedelta(minutes=minutes_ago)
                        session.add(MarketPlayerCaptureRunRecord(
                            capture_id=capture_id,
                            url="https://www.futbin.com/27/market-player-list",
                            title="M3.3 cluster integration", captured_at=observed,
                            observed_at=observed, status="success", quality_valid=True,
                            total_rows=1, accepted_rows=1, rejected_rows=0,
                            parsed_records=1, rejections=[],
                        ))
                        session.add(MarketPlayerSnapshotRecord(
                            capture_id=capture_id, player_id=f"m33-card-{player_no}",
                            player_name=f"M3.3 Card {player_no}",
                            player_url=f"https://www.futbin.com/27/player/{player_no}",
                            platform="pc", current_price=100_000 if point_no == 0 else 120_000,
                            updated_text=None, updated_age_seconds=None, trend_percent=None,
                            ea_average=None, difference_percent=None, difference_coins=None,
                            ea_tax=None, after_tax=None, sales_url=None,
                            source="postgres-m33-test", observed_at=observed,
                        ))

                session.add(MarketPlayerCaptureRunRecord(
                    capture_id=player_capture_ids[10],
                    url="https://www.futbin.com/27/market-player-list",
                    title="future player test", captured_at=future_at, observed_at=future_at,
                    status="success", quality_valid=True, total_rows=1, accepted_rows=1,
                    rejected_rows=0, parsed_records=1, rejections=[],
                ))
                session.add(MarketPlayerSnapshotRecord(
                    capture_id=player_capture_ids[10], player_id="m33-future-card",
                    player_name="Future Card", player_url="https://www.futbin.com/27/player/future",
                    platform="pc", current_price=999_999, updated_text=None,
                    updated_age_seconds=None, trend_percent=None, ea_average=None,
                    difference_percent=None, difference_coins=None, ea_tax=None, after_tax=None,
                    sales_url=None, source="postgres-m33-test", observed_at=future_at,
                ))

                for index, capture_id in enumerate(range_capture_ids):
                    observed = as_of - timedelta(minutes=20 - index * 5)
                    session.add(MarketContextCaptureRunRecord(
                        capture_id=capture_id, page_type="priceranges",
                        url="https://www.futbin.com/27/priceranges", title="range test",
                        captured_at=observed, observed_at=observed, status="success",
                        quality_valid=True, total_rows=1, accepted_rows=1, rejected_rows=0,
                        parsed_records=1, rejections=[],
                    ))
                    session.add(PriceRangeEventRecord(
                        capture_id=capture_id, event_index=0, player_id=f"range-{index}",
                        player_name=f"Range {index}", rating=90, position="ST", version="special",
                        old_min=500_000, old_max=800_000, new_min=550_000, new_max=800_000,
                        updated_on=date(2026, 10, 5), source="postgres-m33-test", observed_at=observed,
                    ))

                session.add(MarketContextCaptureRunRecord(
                    capture_id=future_range_id, page_type="priceranges",
                    url="https://www.futbin.com/27/priceranges", title="future range test",
                    captured_at=future_at, observed_at=future_at, status="success",
                    quality_valid=True, total_rows=1, accepted_rows=1, rejected_rows=0,
                    parsed_records=1, rejections=[],
                ))
                session.add(PriceRangeEventRecord(
                    capture_id=future_range_id, event_index=0, player_id="range-future",
                    player_name="Future range", rating=90, position="ST", version="special",
                    old_min=500_000, old_max=800_000, new_min=1_000_000, new_max=1_200_000,
                    updated_on=date(2026, 10, 5), source="postgres-m33-test", observed_at=future_at,
                ))

                # A future market record is deliberately extreme and must not
                # affect any returned event/regime evidence at `as_of`.
                session.add(MarketContextCaptureRunRecord(
                    capture_id=future_id, page_type="market",
                    url="https://www.futbin.com/27/market", title="future test",
                    captured_at=future_at, observed_at=future_at, status="success",
                    quality_valid=True, total_rows=2, accepted_rows=2, rejected_rows=0,
                    parsed_records=2, rejections=[],
                ))
                for platform in ("pc", "ps"):
                    session.add(MarketIndexSnapshotRecord(
                        capture_id=future_id, platform=platform, current_index=1_000_000,
                        momentum_percent=100, source="postgres-m33-test", observed_at=future_at,
                    ))
                await session.commit()

                repository = MarketFeatureRepository(session)
                player_batch = await repository.recent_player_histories_with_coverage(
                    since=as_of - timedelta(hours=24), as_of=as_of, limit=4
                )
                market_batch = await repository.market_history_with_coverage(as_of=as_of, limit=4)
                range_batch = await repository.price_range_history_with_coverage(
                    as_of=as_of, limit=2
                )
                assert player_batch.truncated and player_batch.row_count == 4
                assert market_batch.truncated and market_batch.row_count == 4
                assert range_batch.truncated and range_batch.row_count == 2

            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                query = {"as_of": as_of.isoformat()}
                market_response = await client.get("/api/events/market", params=query)
                cluster_response = await client.get("/api/events/anomalies", params=query)
                ranges_response = await client.get("/api/events/price-ranges", params=query)
                regime_response = await client.get("/api/regimes/market", params=query)

            assert market_response.status_code == 200, market_response.text
            assert cluster_response.status_code == 200, cluster_response.text
            assert ranges_response.status_code == 200, ranges_response.text
            assert regime_response.status_code == 200, regime_response.text
            market_body = market_response.json()
            assert market_body["input_coverage"] == "complete"
            assert market_body["truncated_sources"] == []
            assert any(item["event_type"] == "MARKET_SHOCK" for item in market_body["events"])
            assert all(datetime.fromisoformat(timestamp.replace("Z", "+00:00")) <= as_of
                       for event in market_body["events"] for timestamp in event["source_timestamps"])
            cluster_body = cluster_response.json()
            assert cluster_body["input_coverage"] == "complete"
            assert any(item["event_type"] == "ANOMALY_CLUSTER" for item in cluster_body["events"])
            range_body = ranges_response.json()
            assert range_body["input_coverage"] == "complete"
            assert any(item["event_type"] == "PRICE_RANGE_EVENT" for item in range_body["events"])
            assert all("range-future" not in item["supporting_evidence"][0]["note"]
                       for item in range_body["events"])
            assert all(datetime.fromisoformat(timestamp.replace("Z", "+00:00")) <= as_of
                       for event in range_body["events"] for timestamp in event["source_timestamps"])
            regime_body = regime_response.json()
            assert regime_body["as_of"] == as_of.isoformat().replace("+00:00", "Z")
            assert regime_body["input_coverage"] == "complete"
            assert all(datetime.fromisoformat(item["observed_at"].replace("Z", "+00:00")) <= as_of
                       for item in regime_body["supporting_evidence"])

        finally:
            app.dependency_overrides.pop(get_db_session, None)
            async with sessions() as session:
                await session.execute(delete(MarketPlayerSnapshotRecord).where(
                    MarketPlayerSnapshotRecord.capture_id.in_(player_capture_ids)
                ))
                await session.execute(delete(MarketPlayerCaptureRunRecord).where(
                    MarketPlayerCaptureRunRecord.capture_id.in_(player_capture_ids)
                ))
                await session.execute(delete(PriceRangeEventRecord).where(
                    PriceRangeEventRecord.capture_id.in_([*range_capture_ids, future_range_id])
                ))
                await session.execute(delete(MarketIndexSnapshotRecord).where(
                    MarketIndexSnapshotRecord.capture_id.in_([*market_capture_ids, future_id])
                ))
                await session.execute(delete(MarketContextCaptureRunRecord).where(
                    MarketContextCaptureRunRecord.capture_id.in_([*market_capture_ids, *range_capture_ids,
                                                                  future_id, future_range_id])
                ))
                await session.commit()
            await engine.dispose()

    _run(run())
