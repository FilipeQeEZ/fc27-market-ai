"""PostgreSQL integration coverage for FUTBIN market-context capture persistence."""

import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.models import (
    MarketContextCaptureRunRecord,
    MarketIndexPointRecord,
    MarketIndexSnapshotRecord,
    MarketIndexTopMoverRecord,
    PriceRangeEventRecord,
)
from app.db.session import get_db_session
from app.main import app


FIXTURES = Path(__file__).parents[1] / "fixtures"
PRICE_RANGES_ENDPOINT = "/api/collector/futbin/priceranges"
MARKET_ENDPOINT = "/api/collector/futbin/market"
CONTEXT_MODELS = (
    MarketIndexTopMoverRecord,
    MarketIndexPointRecord,
    MarketIndexSnapshotRecord,
    PriceRangeEventRecord,
)


def _database_url() -> str:
    value = os.getenv("TEST_DATABASE_URL")
    if not value:
        pytest.skip("Set TEST_DATABASE_URL to migrated PostgreSQL for context capture integration tests.")
    if not value.startswith("postgresql+psycopg://"):
        pytest.fail("TEST_DATABASE_URL must use PostgreSQL with psycopg.")
    return value


def _run(coroutine) -> None:
    if sys.platform == "win32":
        asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(coroutine)


def _payload(page_type: str, capture_id, *, html: str | None = None) -> dict[str, object]:
    path = "priceranges" if page_type == "priceranges" else "market"
    fixture = "priceranges.html" if page_type == "priceranges" else "market_index.html"
    return {
        "page_type": page_type,
        "url": f"https://www.futbin.com/27/{path}",
        "capture_id": str(capture_id),
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "title": f"FUTBIN {page_type}",
        "html": html if html is not None else (FIXTURES / fixture).read_text(encoding="utf-8"),
    }


async def _post(endpoint: str, payload: dict[str, object]):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post(endpoint, json=payload)


async def _get(endpoint: str):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.get(endpoint)


def _override_db(sessions) -> None:
    async def override_session():
        async with sessions() as session:
            yield session
    app.dependency_overrides[get_db_session] = override_session


async def _cleanup(sessions, capture_ids) -> None:
    async with sessions() as session:
        for model in CONTEXT_MODELS:
            await session.execute(delete(model).where(model.capture_id.in_(capture_ids)))
        await session.execute(
            delete(MarketContextCaptureRunRecord).where(
                MarketContextCaptureRunRecord.capture_id.in_(capture_ids)
            )
        )
        await session.commit()


def _db_context():
    engine = create_async_engine(_database_url())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    return engine, sessions


def test_price_ranges_partial_rows_persist_and_retry_is_idempotent() -> None:
    async def run() -> None:
        engine, sessions = _db_context()
        capture_id = uuid4()
        html = (FIXTURES / "priceranges.html").read_text(encoding="utf-8")
        damaged, replacements = re.subn(
            r'(<td class="pr-new-min">\s*<div[^>]*>)[0-9,]+',
            r"\g<1>unavailable-value",
            html,
            count=1,
        )
        assert replacements == 1
        payload = _payload("priceranges", capture_id, html=damaged)
        _override_db(sessions)
        try:
            first = await _post(PRICE_RANGES_ENDPOINT, payload)
            replay = await _post(PRICE_RANGES_ENDPOINT, payload)
            assert first.status_code == replay.status_code == 200
            result = first.json()
            assert result["quality"]["is_valid"] is True
            assert result["quality"]["rejected_rows"] == 1
            assert result["persisted"] is True
            assert replay.json()["persistence_status"] == "duplicate_capture"
            assert replay.json()["observed_at"] == result["observed_at"]

            monitoring = await _get("/api/collector/futbin/monitoring/status")
            assert monitoring.status_code == 200
            source_status = monitoring.json()["sources"]["priceranges"]
            assert source_status["last_successful_capture"]["capture_id"] == str(capture_id)
            assert source_status["last_successful_capture"]["accepted_rows"] == result["quality"]["accepted_rows"]
            assert source_status["last_successful_capture"]["rejected_rows"] == 1
            assert source_status["last_failed_capture"] is None

            async with sessions() as session:
                events = (
                    await session.scalars(
                        select(PriceRangeEventRecord).where(
                            PriceRangeEventRecord.capture_id == capture_id
                        )
                    )
                ).all()
                capture = await session.get(MarketContextCaptureRunRecord, capture_id)
                assert len(events) == 37
                assert capture.page_type == "priceranges"
                assert capture.rejected_rows == 1
                assert all(event.observed_at == capture.observed_at for event in events)
                assert all(event.source == "futbin" for event in events)
                assert all(event.updated_on is not None for event in events)
        finally:
            await _cleanup(sessions, [capture_id])
            app.dependency_overrides.pop(get_db_session, None)
            await engine.dispose()
    _run(run())


def test_market_index_persists_pc_ps_series_and_exact_retry_once() -> None:
    async def run() -> None:
        engine, sessions = _db_context()
        capture_id = uuid4()
        payload = _payload("market", capture_id)
        _override_db(sessions)
        try:
            first = await _post(MARKET_ENDPOINT, payload)
            replay = await _post(MARKET_ENDPOINT, payload)
            assert first.status_code == replay.status_code == 200
            data = first.json()
            assert data["quality"]["is_valid"] is True
            assert data["persisted"] is True
            assert replay.json()["persistence_status"] == "duplicate_capture"
            assert replay.json()["observed_at"] == data["observed_at"]

            async with sessions() as session:
                snapshots = (
                    await session.scalars(
                        select(MarketIndexSnapshotRecord).where(
                            MarketIndexSnapshotRecord.capture_id == capture_id
                        )
                    )
                ).all()
                assert {item.platform for item in snapshots} == {"pc", "ps"}
                assert {item.platform: item.current_index for item in snapshots} == {
                    "pc": 108.2,
                    "ps": 115.48,
                }
                points = (
                    await session.scalars(
                        select(MarketIndexPointRecord).where(
                            MarketIndexPointRecord.capture_id == capture_id
                        )
                    )
                ).all()
                by_key = {}
                for point in points:
                    by_key[(point.platform, point.series_type)] = by_key.get(
                        (point.platform, point.series_type), 0
                    ) + 1
                assert by_key == {
                    ("pc", "intraday"): 2880,
                    ("ps", "intraday"): 2880,
                    ("pc", "daily"): 20,
                    ("ps", "daily"): 20,
                }
                assert all(item.source == "futbin" for item in points)
                expected_observed_at = datetime.fromisoformat(data["observed_at"])
                assert all(item.observed_at == expected_observed_at for item in points)
                movers = await session.scalar(
                    select(func.count()).select_from(MarketIndexTopMoverRecord).where(
                        MarketIndexTopMoverRecord.capture_id == capture_id
                    )
                )
                assert movers == 400
        finally:
            await _cleanup(sessions, [capture_id])
            app.dependency_overrides.pop(get_db_session, None)
            await engine.dispose()
    _run(run())


def test_invalid_price_range_quality_persists_telemetry_only() -> None:
    async def run() -> None:
        engine, sessions = _db_context()
        capture_id = uuid4()
        html = (FIXTURES / "priceranges.html").read_text(encoding="utf-8")
        damaged, replacements = re.subn(
            r'(<td class="pr-new-min">\s*<div[^>]*>)[0-9,]+',
            r"\g<1>invalid",
            html,
        )
        assert replacements == 60
        _override_db(sessions)
        try:
            response = await _post(
                PRICE_RANGES_ENDPOINT,
                _payload("priceranges", capture_id, html=damaged),
            )
            assert response.status_code == 200
            data = response.json()
            assert data["success"] is False
            assert data["persistence_status"] == "skipped_invalid_quality"
            async with sessions() as session:
                event_count = await session.scalar(
                    select(func.count()).select_from(PriceRangeEventRecord).where(
                        PriceRangeEventRecord.capture_id == capture_id
                    )
                )
                capture = await session.get(MarketContextCaptureRunRecord, capture_id)
                assert event_count == 0
                assert capture.status == "invalid_quality"
                assert capture.rejected_rows == 60
                assert capture.rejections
        finally:
            await _cleanup(sessions, [capture_id])
            app.dependency_overrides.pop(get_db_session, None)
            await engine.dispose()
    _run(run())


def test_market_index_partial_bad_mover_retains_quality_diagnostic() -> None:
    async def run() -> None:
        engine, sessions = _db_context()
        capture_id = uuid4()
        html = (FIXTURES / "market_index.html").read_text(encoding="utf-8")
        damaged = html.replace("/27/player/500/", "/27/not-player/500/", 1)
        assert damaged != html
        _override_db(sessions)
        try:
            response = await _post(MARKET_ENDPOINT, _payload("market", capture_id, html=damaged))
            assert response.status_code == 200
            data = response.json()
            assert data["success"] is True
            assert data["quality"]["rejected_rows"] == 1
            async with sessions() as session:
                movers = await session.scalar(
                    select(func.count()).select_from(MarketIndexTopMoverRecord).where(
                        MarketIndexTopMoverRecord.capture_id == capture_id
                    )
                )
                capture = await session.get(MarketContextCaptureRunRecord, capture_id)
                assert movers == 399
                assert capture.rejections[0]["reason"]
        finally:
            await _cleanup(sessions, [capture_id])
            app.dependency_overrides.pop(get_db_session, None)
            await engine.dispose()
    _run(run())
