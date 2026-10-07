"""PostgreSQL-only tests for the market-list capture persistence path."""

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

from app.api.routes import collector as collector_route
from app.db.models import MarketPlayerCaptureRunRecord, MarketPlayerSnapshotRecord
from app.db.session import get_db_session
from app.main import app
from app.parsers._quality import ParseQuality, ParseReport, RowRejection
from app.parsers.futbin_market_player_list import parse_market_player_list


FIXTURE = Path(__file__).parents[1] / "fixtures" / "market_player_list.html"
ENDPOINT = "/api/collector/futbin/market-player-list"


def postgres_url() -> str:
    value = os.getenv("TEST_DATABASE_URL")
    if not value:
        pytest.skip("Set TEST_DATABASE_URL and run Alembic upgrade head for PostgreSQL capture tests.")
    if not value.startswith("postgresql+psycopg://"):
        pytest.fail("TEST_DATABASE_URL must use PostgreSQL with psycopg.")
    return value


def _run(coroutine) -> None:
    if sys.platform == "win32":
        asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(coroutine)


def _payload(capture_id=None, *, html: str | None = None) -> dict[str, object]:
    return {
        "url": "https://www.futbin.com/27/market-player-list?sort=pc_price",
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "capture_id": str(capture_id or uuid4()),
        "title": "FUTBIN market player list",
        "html": html if html is not None else FIXTURE.read_text(encoding="utf-8"),
    }


async def _post(payload: dict[str, object]):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post(ENDPOINT, json=payload)


def _setup_db_override(sessions):
    async def override_session():
        async with sessions() as session:
            yield session
    app.dependency_overrides[get_db_session] = override_session


async def _cleanup(sessions, capture_ids) -> None:
    async with sessions() as session:
        await session.execute(
            delete(MarketPlayerSnapshotRecord).where(MarketPlayerSnapshotRecord.capture_id.in_(capture_ids))
        )
        await session.execute(
            delete(MarketPlayerCaptureRunRecord).where(MarketPlayerCaptureRunRecord.capture_id.in_(capture_ids))
        )
        await session.commit()


def test_valid_capture_persists_pc_and_ps_snapshots_with_backend_observed_at() -> None:
    async def run() -> None:
        engine = create_async_engine(postgres_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        capture_id = uuid4()
        _setup_db_override(sessions)
        try:
            response = await _post(_payload(capture_id))
            assert response.status_code == 200, response.text
            data = response.json()
            assert data["success"] is True
            assert data["quality"]["is_valid"] is True
            assert data["stored_records"] == 116
            assert data["persisted"] is True
            assert data["observed_at"] != data["captured_at"]
            assert data["records"][0]["observed_at"] == data["observed_at"]

            async with sessions() as session:
                stored = (
                    await session.scalars(
                        select(MarketPlayerSnapshotRecord).where(
                            MarketPlayerSnapshotRecord.capture_id == capture_id
                        )
                    )
                ).all()
                platforms = {item.platform for item in stored}
                same_player = [item for item in stored if item.player_id == "17102"]
                capture = await session.get(MarketPlayerCaptureRunRecord, capture_id)
                assert len(stored) == 116
                assert platforms == {"pc", "ps"}
                assert {item.platform for item in same_player} == {"pc", "ps"}
                assert all(item.observed_at == capture.observed_at for item in stored)
                assert capture.status == "success"
                assert capture.rejected_rows == 0
        finally:
            await _cleanup(sessions, [capture_id])
            app.dependency_overrides.pop(get_db_session, None)
            await engine.dispose()
    _run(run())


def test_two_capture_events_with_same_prices_are_kept_as_history() -> None:
    async def run() -> None:
        engine = create_async_engine(postgres_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        capture_ids = [uuid4(), uuid4()]
        _setup_db_override(sessions)
        try:
            first = await _post(_payload(capture_ids[0]))
            second = await _post(_payload(capture_ids[1]))
            assert first.status_code == second.status_code == 200
            assert first.json()["observed_at"] != second.json()["observed_at"]
            async with sessions() as session:
                total = await session.scalar(
                    select(func.count()).select_from(MarketPlayerSnapshotRecord).where(
                        MarketPlayerSnapshotRecord.player_id == "17102",
                        MarketPlayerSnapshotRecord.platform == "pc",
                        MarketPlayerSnapshotRecord.capture_id.in_(capture_ids),
                    )
                )
                assert total == 2
        finally:
            await _cleanup(sessions, capture_ids)
            app.dependency_overrides.pop(get_db_session, None)
            await engine.dispose()
    _run(run())


def test_invalid_quality_is_logged_without_normal_market_rows(monkeypatch) -> None:
    async def run() -> None:
        engine = create_async_engine(postgres_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        capture_id = uuid4()
        _setup_db_override(sessions)
        parsed = parse_market_player_list(FIXTURE.read_text(encoding="utf-8"))

        def invalid_report(html, *, observed_at=None, platform=None):
            return ParseReport(
                records=parsed.records[:1],
                quality=ParseQuality(
                    total_rows=10,
                    accepted_rows=4,
                    rejected_rows=6,
                    rejections=(RowRejection(5, "test invalid quality"),),
                    is_valid=False,
                ),
            )

        monkeypatch.setattr(collector_route, "parse_market_player_list", invalid_report)
        try:
            response = await _post(_payload(capture_id))
            assert response.status_code == 200
            assert response.json()["persistence_status"] == "skipped_invalid_quality"
            async with sessions() as session:
                rows = await session.scalar(
                    select(func.count()).select_from(MarketPlayerSnapshotRecord).where(
                        MarketPlayerSnapshotRecord.capture_id == capture_id
                    )
                )
                capture = await session.get(MarketPlayerCaptureRunRecord, capture_id)
                assert rows == 0
                assert capture.status == "invalid_quality"
                assert capture.rejected_rows == 6
                assert capture.rejections[0]["reason"] == "test invalid quality"
        finally:
            await _cleanup(sessions, [capture_id])
            app.dependency_overrides.pop(get_db_session, None)
            await engine.dispose()
    _run(run())


def test_partial_quality_persists_accepted_records_and_rejection_count() -> None:
    async def run() -> None:
        html = FIXTURE.read_text(encoding="utf-8")
        damaged, replacements = re.subn(
            r'(<td class="table-price[^\"]*">\s*<div[^>]*>)[0-9,.]+', r"\1unknown", html, count=1
        )
        assert replacements == 1
        engine = create_async_engine(postgres_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        capture_id = uuid4()
        _setup_db_override(sessions)
        try:
            response = await _post(_payload(capture_id, html=damaged))
            assert response.status_code == 200
            data = response.json()
            assert data["success"] is True
            assert data["quality"]["rejected_rows"] == 1
            assert data["persisted"] is True
            assert data["stored_records"] == len(data["records"])
            async with sessions() as session:
                count = await session.scalar(
                    select(func.count()).select_from(MarketPlayerSnapshotRecord).where(
                        MarketPlayerSnapshotRecord.capture_id == capture_id
                    )
                )
                assert count == len(data["records"])
        finally:
            await _cleanup(sessions, [capture_id])
            app.dependency_overrides.pop(get_db_session, None)
            await engine.dispose()
    _run(run())


def test_replaying_same_capture_id_is_idempotent() -> None:
    async def run() -> None:
        engine = create_async_engine(postgres_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        capture_id = uuid4()
        payload = _payload(capture_id)
        _setup_db_override(sessions)
        try:
            first = await _post(payload)
            retry = await _post(payload)
            assert first.status_code == retry.status_code == 200
            assert first.json()["persistence_status"] == "persisted"
            assert retry.json()["persistence_status"] == "duplicate_capture"
            assert retry.json()["observed_at"] == first.json()["observed_at"]
            async with sessions() as session:
                count = await session.scalar(
                    select(func.count()).select_from(MarketPlayerSnapshotRecord).where(
                        MarketPlayerSnapshotRecord.capture_id == capture_id
                    )
                )
                assert count == 116
        finally:
            await _cleanup(sessions, [capture_id])
            app.dependency_overrides.pop(get_db_session, None)
            await engine.dispose()
    _run(run())
