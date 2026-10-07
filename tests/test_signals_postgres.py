"""PostgreSQL/API integration coverage for read-time M4.1 signals."""

import asyncio
from datetime import datetime, timedelta, timezone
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
)
from app.db.session import get_db_session
from app.main import app


def _database_url() -> str:
    value = os.getenv("TEST_DATABASE_URL")
    if not value:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL M4.1 integration tests.")
    if not value.startswith("postgresql+psycopg://"):
        pytest.fail("TEST_DATABASE_URL must use PostgreSQL with psycopg.")
    return value


def _run(coroutine) -> None:
    if sys.platform == "win32":
        asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(coroutine)


def test_signal_api_uses_postgres_as_of_filters_and_serializes_evidence() -> None:
    async def run() -> None:
        engine = create_async_engine(_database_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def override_session():
            async with sessions() as session:
                yield session

        as_of = datetime(2026, 10, 20, 12, tzinfo=timezone.utc)
        player_id = "m41-signal-integration"
        player_ids = [uuid4() for _ in range(14)]
        market_ids = [uuid4() for _ in range(33)]
        app.dependency_overrides[get_db_session] = override_session
        try:
            async with sessions() as session:
                for index, capture_id in enumerate(player_ids):
                    observed = as_of - timedelta(minutes=15 * (12 - index))
                    price = 90_000 if index == 12 else 130_000
                    if index == 13:
                        observed = as_of + timedelta(minutes=5)
                        price = 999_999
                    session.add(MarketPlayerCaptureRunRecord(
                        capture_id=capture_id,
                        url="https://www.futbin.com/27/market-player-list",
                        title="M4.1 PostgreSQL signal integration", captured_at=observed,
                        observed_at=observed, status="success", quality_valid=True,
                        total_rows=1, accepted_rows=1, rejected_rows=0, parsed_records=1,
                        rejections=[],
                    ))
                    session.add(MarketPlayerSnapshotRecord(
                        capture_id=capture_id, player_id=player_id,
                        player_name="M4.1 Signal Card",
                        player_url="https://www.futbin.com/27/player/m41-signal-integration",
                        platform="pc", current_price=price, updated_text=None,
                        updated_age_seconds=None, trend_percent=None, ea_average=None,
                        difference_percent=None, difference_coins=None, ea_tax=None,
                        after_tax=None, sales_url=None, source="postgres-m41-test",
                        observed_at=observed,
                    ))

                for index, capture_id in enumerate(market_ids):
                    observed = as_of - timedelta(hours=8) + timedelta(minutes=15 * index)
                    session.add(MarketContextCaptureRunRecord(
                        capture_id=capture_id, page_type="market",
                        url="https://www.futbin.com/27/market",
                        title="M4.1 PostgreSQL signal integration", captured_at=observed,
                        observed_at=observed, status="success", quality_valid=True,
                        total_rows=2, accepted_rows=2, rejected_rows=0, parsed_records=2,
                        rejections=[],
                    ))
                    session.add_all([
                        MarketIndexSnapshotRecord(
                            capture_id=capture_id, platform=platform, current_index=100.0,
                            momentum_percent=0.0, source="postgres-m41-test", observed_at=observed,
                        )
                        for platform in ("pc", "ps")
                    ])
                await session.commit()

            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                params = {"as_of": as_of.isoformat()}
                player_response = await client.get(
                    f"/api/signals/players/{player_id}/pc", params=params
                )
                insufficient_response = await client.get(
                    "/api/signals/players/m41-no-history/pc", params=params
                )
                market_response = await client.get("/api/signals/market", params=params)
                list_response = await client.get("/api/signals", params={
                    **params, "signal_type": "UNDERVALUED_DIP", "action": "BUY",
                    "platform": "pc", "minimum_score": 75, "limit": 1,
                })

            assert player_response.status_code == 200, player_response.text
            assert insufficient_response.status_code == 200, insufficient_response.text
            assert insufficient_response.json()["status"] == "insufficient_history"
            assert insufficient_response.json()["signals"] == []
            player_body = player_response.json()
            assert player_body["as_of"] == as_of.isoformat().replace("+00:00", "Z")
            assert player_body["status"] == "available"
            assert player_body["signals"]
            dip = next(item for item in player_body["signals"]
                       if item["signal_type"] == "UNDERVALUED_DIP")
            assert dip["action"] == "BUY"
            assert dip["current_price"] == 90_000
            assert dip["expected_move_percent"] is None
            assert dip["entry_conditions"] and dip["invalidation_conditions"]
            assert all(datetime.fromisoformat(item["observed_at"].replace("Z", "+00:00")) <= as_of
                       for signal in player_body["signals"] for item in signal["evidence"])

            assert market_response.status_code == 200, market_response.text
            assert market_response.json()["signals"] == []
            assert market_response.json()["status"] == "no_signal"

            assert list_response.status_code == 200, list_response.text
            list_body = list_response.json()
            assert list_body["total_count"] == 1
            assert len(list_body["signals"]) == 1
            assert list_body["signals"][0]["signal_type"] == "UNDERVALUED_DIP"
            assert list_body["signals"][0]["platform"] == "pc"
        finally:
            async with sessions() as session:
                await session.execute(delete(MarketPlayerSnapshotRecord).where(
                    MarketPlayerSnapshotRecord.capture_id.in_(player_ids)
                ))
                await session.execute(delete(MarketPlayerCaptureRunRecord).where(
                    MarketPlayerCaptureRunRecord.capture_id.in_(player_ids)
                ))
                await session.execute(delete(MarketIndexSnapshotRecord).where(
                    MarketIndexSnapshotRecord.capture_id.in_(market_ids)
                ))
                await session.execute(delete(MarketContextCaptureRunRecord).where(
                    MarketContextCaptureRunRecord.capture_id.in_(market_ids)
                ))
                await session.commit()
            app.dependency_overrides.pop(get_db_session, None)
            await engine.dispose()

    _run(run())
