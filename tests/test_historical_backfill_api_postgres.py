"""PostgreSQL integration for the controlled backfill run API."""

import asyncio
from datetime import datetime, timezone
import os
import sys
from pathlib import Path
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.models import (
    HistoricalBackfillRunRecord,
    HistoricalPlayerPricePointRecord,
    MarketPlayerCaptureRunRecord,
    MarketPlayerSnapshotRecord,
)
from app.db.session import get_db_session
from app.main import app
from app.services.historical_backfill import HistoricalBackfillService


FIXTURE = Path(__file__).parents[1] / "fixtures" / "futbin_kika_506_outer.html"


def _database_url() -> str:
    value = os.getenv("TEST_DATABASE_URL")
    if not value:
        pytest.skip("Set TEST_DATABASE_URL and migrate PostgreSQL to run the historical backfill API test.")
    if not value.startswith("postgresql+psycopg://"):
        pytest.fail("TEST_DATABASE_URL must use PostgreSQL with psycopg.")
    return value


def _run(coroutine) -> None:
    asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop) if sys.platform == "win32" else asyncio.run(coroutine)


def test_backfill_api_persists_run_and_repeated_card_capture_is_idempotent() -> None:
    async def run() -> None:
        engine = create_async_engine(_database_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        run_id = uuid4()
        player_id = f"9{uuid4().int % 100000000:08d}"
        page_url = f"https://www.futbin.com/27/player/{player_id}/synthetic-test-player"
        now = datetime.now(timezone.utc)
        html = FIXTURE.read_text(encoding="utf-8")
        html = html.replace('data-id="506"', f'data-id="{player_id}"')
        html = html.replace("https://www.futbin.com/27/player/506/", page_url)

        async def override_session():
            async with sessions() as session:
                yield session

        app.dependency_overrides[get_db_session] = override_session
        try:
            async with sessions() as session:
                session.add(HistoricalBackfillRunRecord(
                    run_id=run_id, status="running", selected_ids=[player_id], started_at=now,
                    cards=[{
                        "player_id": player_id, "player_name": "Synthetic Fixture Player",
                        "url": page_url, "ordinal": 1, "status": "pending", "retries": 0,
                    }],
                ))
                await session.commit()

            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.post(
                    f"/api/historical-backfill/runs/{run_id}/cards/{player_id}/capture",
                    json={"url": page_url, "captured_at": now.isoformat(), "html": html, "duration_ms": 1200},
                )
                assert response.status_code == 200, response.text
                first = response.json()
                assert first["status"] == "success"
                assert first["accepted_points"] == 689
                assert first["pc_points"] == 342
                assert first["ps_points"] == 347
                assert set(first["data_quality"]) == {"pc", "ps"}

                repeated = await client.post(
                    f"/api/historical-backfill/runs/{run_id}/cards/{player_id}/capture",
                    json={"url": page_url, "captured_at": now.isoformat(), "html": html, "duration_ms": 1300},
                )
                assert repeated.status_code == 200
                assert repeated.json()["accepted_points"] == 689
                report = await client.get(f"/api/historical-backfill/runs/{run_id}")
                assert report.status_code == 200
                assert report.json()["status"] == "completed"
                assert report.json()["report"]["cards_successful"] == 1

            async with sessions() as session:
                count = await session.scalar(select(func.count()).select_from(HistoricalPlayerPricePointRecord).where(
                    HistoricalPlayerPricePointRecord.player_id == player_id,
                    HistoricalPlayerPricePointRecord.source == "futbin_player_page",
                ))
                assert count == 689
        finally:
            app.dependency_overrides.pop(get_db_session, None)
            async with sessions() as session:
                await session.execute(delete(HistoricalPlayerPricePointRecord).where(
                    HistoricalPlayerPricePointRecord.player_id == player_id,
                    HistoricalPlayerPricePointRecord.source == "futbin_player_page",
                ))
                await session.execute(delete(HistoricalBackfillRunRecord).where(HistoricalBackfillRunRecord.run_id == run_id))
                await session.commit()
            await engine.dispose()

    _run(run())


def test_postgres_sample_uses_only_latest_capture_pc_cards_and_keeps_missing_prices() -> None:
    async def run() -> None:
        engine = create_async_engine(_database_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        capture_id = uuid4()
        now = datetime.now(timezone.utc)
        run_id = None
        player_ids = [f"sample-{uuid4().hex[:12]}-{index}" for index in range(50)]
        try:
            async with sessions() as session:
                session.add(MarketPlayerCaptureRunRecord(
                    capture_id=capture_id, url="https://www.futbin.com/27/market-player-list",
                    title="Historical sample integration", captured_at=now,
                    observed_at=now, status="success", quality_valid=True, total_rows=100,
                    accepted_rows=100, rejected_rows=0, parsed_records=100, rejections=[],
                ))
                for index, player_id in enumerate(player_ids):
                    for platform in ("pc", "ps"):
                        session.add(MarketPlayerSnapshotRecord(
                            capture_id=capture_id, player_id=player_id,
                            player_name=f"Sample {index}",
                            player_url=f"/27/player/{player_id}/sample-{index}",
                            platform=platform,
                            current_price=None if platform == "pc" and index % 4 == 0 else index * 100 + 100,
                            updated_text=None, updated_age_seconds=None, trend_percent=None,
                            ea_average=index * 10 if index % 2 == 0 else None,
                            difference_percent=None, difference_coins=None, ea_tax=None,
                            after_tax=None, sales_url=None, source="postgres-backfill-selection-test",
                            observed_at=now,
                        ))
                await session.commit()

            async with sessions() as session:
                service = HistoricalBackfillService(session)
                run_record = await service.create_run()
                run_id = run_record.run_id
                assert run_record.status == "running"
                assert len(run_record.cards) == 50
                assert set(run_record.selected_ids) == set(player_ids)
                assert sum(card["current_price"] is None for card in run_record.cards) == 13
                assert all(card["url"].startswith("https://www.futbin.com/27/player/") for card in run_record.cards)
                failed_id = run_record.cards[0]["player_id"]
                await service.record_card(run_record, failed_id, {
                    "status": "failed", "error_code": "parser_error", "error_reason": "synthetic failure",
                    "duration_ms": 20, "retries": 0,
                })
                _, next_card = await service.next_card(run_id)
                assert next_card is not None
                assert next_card["player_id"] != failed_id

            async with sessions() as session:
                await session.execute(delete(HistoricalBackfillRunRecord).where(HistoricalBackfillRunRecord.run_id == run_id))
                await session.execute(delete(MarketPlayerSnapshotRecord).where(MarketPlayerSnapshotRecord.capture_id == capture_id))
                await session.execute(delete(MarketPlayerCaptureRunRecord).where(MarketPlayerCaptureRunRecord.capture_id == capture_id))
                await session.commit()
        finally:
            async with sessions() as session:
                if run_id:
                    await session.execute(delete(HistoricalBackfillRunRecord).where(HistoricalBackfillRunRecord.run_id == run_id))
                await session.execute(delete(MarketPlayerSnapshotRecord).where(MarketPlayerSnapshotRecord.capture_id == capture_id))
                await session.execute(delete(MarketPlayerCaptureRunRecord).where(MarketPlayerCaptureRunRecord.capture_id == capture_id))
                await session.commit()
            await engine.dispose()

    _run(run())
