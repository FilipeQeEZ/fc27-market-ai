"""PostgreSQL-backed replay/API checks, including future-row invariance."""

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
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL M4.2 integration tests.")
    if not value.startswith("postgresql+psycopg://"):
        pytest.fail("TEST_DATABASE_URL must use PostgreSQL with psycopg.")
    return value


def _run(coroutine) -> None:
    if sys.platform == "win32":
        asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(coroutine)


def test_backtest_api_replays_point_in_time_and_outcomes_use_future_rows() -> None:
    async def run() -> None:
        engine = create_async_engine(_database_url())
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def override_session():
            async with sessions() as session:
                yield session

        as_of = datetime(2026, 9, 20, 12, tzinfo=timezone.utc)
        start = as_of - timedelta(seconds=1)
        end = as_of
        player_id = f"m42-{uuid4().hex[:12]}"
        player_capture_ids = [uuid4() for _ in range(14)]
        market_capture_ids = [uuid4() for _ in range(33)]
        app.dependency_overrides[get_db_session] = override_session
        try:
            async with sessions() as session:
                for index, capture_id in enumerate(player_capture_ids[:13]):
                    observed = as_of - timedelta(minutes=15 * (12 - index))
                    price = 90_000 if index == 12 else 130_000
                    session.add(MarketPlayerCaptureRunRecord(
                        capture_id=capture_id,
                        url="https://www.futbin.com/27/market-player-list",
                        title="M4.2 replay integration", captured_at=observed,
                        observed_at=observed, status="success", quality_valid=True,
                        total_rows=1, accepted_rows=1, rejected_rows=0, parsed_records=1,
                        rejections=[],
                    ))
                    session.add(MarketPlayerSnapshotRecord(
                        capture_id=capture_id, player_id=player_id,
                        player_name="M4.2 Signal Card",
                        player_url=f"https://www.futbin.com/27/player/{player_id}",
                        platform="pc", current_price=price, updated_text=None,
                        updated_age_seconds=None, trend_percent=None, ea_average=None,
                        difference_percent=None, difference_coins=None, ea_tax=None,
                        after_tax=None, sales_url=None, source="postgres-m42-test",
                        observed_at=observed,
                    ))

                outcome_points = [
                    (5, 95_000), (15, 100_000), (30, 98_000), (60, 96_000),
                    (180, 102_000), (360, 105_000), (720, 107_000), (1438, 110_000),
                ]
                for index, (minute, price) in enumerate(outcome_points):
                    capture_id = player_capture_ids[13] if index == 0 else uuid4()
                    if index > 0:
                        player_capture_ids.append(capture_id)
                    observed = as_of + timedelta(minutes=minute)
                    session.add(MarketPlayerCaptureRunRecord(
                        capture_id=capture_id,
                        url="https://www.futbin.com/27/market-player-list",
                        title="M4.2 future outcome integration", captured_at=observed,
                        observed_at=observed, status="success", quality_valid=True,
                        total_rows=1, accepted_rows=1, rejected_rows=0, parsed_records=1,
                        rejections=[],
                    ))
                    session.add(MarketPlayerSnapshotRecord(
                        capture_id=capture_id, player_id=player_id,
                        player_name="M4.2 Signal Card",
                        player_url=f"https://www.futbin.com/27/player/{player_id}",
                        platform="pc", current_price=price, updated_text=None,
                        updated_age_seconds=None, trend_percent=None, ea_average=None,
                        difference_percent=None, difference_coins=None, ea_tax=None,
                        after_tax=None, sales_url=None, source="postgres-m42-test",
                        observed_at=observed,
                    ))

                for index, capture_id in enumerate(market_capture_ids):
                    observed = as_of - timedelta(hours=8) + timedelta(minutes=15 * index)
                    session.add(MarketContextCaptureRunRecord(
                        capture_id=capture_id, page_type="market",
                        url="https://www.futbin.com/27/market",
                        title="M4.2 market benchmark integration", captured_at=observed,
                        observed_at=observed, status="success", quality_valid=True,
                        total_rows=2, accepted_rows=2, rejected_rows=0, parsed_records=2,
                        rejections=[],
                    ))
                    session.add_all([
                        MarketIndexSnapshotRecord(
                            capture_id=capture_id, platform=platform, current_index=100.0,
                            momentum_percent=0.0, source="postgres-m42-test", observed_at=observed,
                        ) for platform in ("pc", "ps")
                    ])
                await session.commit()

            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                params = {
                    "start": start.isoformat(), "end": end.isoformat(),
                    "signal_type": "UNDERVALUED_DIP", "player_id": player_id,
                    "platform": "pc", "action": "BUY", "horizon_minutes": 5,
                    "limit": 10,
                }
                first = await client.get("/api/backtest/signals", params=params)
                all_types = await client.get("/api/backtest/signals", params={
                    "start": start.isoformat(), "end": end.isoformat(), "platform": "pc",
                    "horizon_minutes": 5, "limit": 10,
                })
                wrong_type = await client.get("/api/backtest/signals/MOMENTUM_ENTRY", params={
                    key: value for key, value in params.items() if key != "signal_type"
                })
                summary_response = await client.get("/api/backtest/summary", params=params)

            assert first.status_code == 200, first.text
            assert all_types.status_code == 200, all_types.text
            assert all_types.json()["decision_points"] == 1
            first_body = first.json()
            assert first_body["decision_points"] == 1
            assert first_body["configuration"]["transaction_tax_rate"] == 0.05
            assert first_body["configuration"]["slippage_rate"] == 0
            assert first_body["configuration"]["execution_delay_seconds"] == 0
            assert len(first_body["signals"]) == 1
            signal_before = first_body["signals"][0]
            assert signal_before["signal"]["generated_at"] == as_of.isoformat().replace("+00:00", "Z")
            assert signal_before["signal"]["action"] == "BUY"
            first_outcome = signal_before["outcomes"][0]
            assert first_outcome["status"] == "complete"
            assert first_outcome["raw_entry_price"] == 90_000
            assert first_outcome["entry_observed_at"] == as_of.isoformat().replace("+00:00", "Z")
            assert first_outcome["entry_delay_seconds"] == 0
            assert first_outcome["raw_exit_price"] == 95_000
            assert first_outcome["tax_cost"] == 4_750
            assert first_outcome["net_return_pct"] == pytest.approx(((95_000 - 4_750) / 90_000 - 1) * 100)
            assert "simulated historical outcome, not guaranteed execution" in first_outcome["simulated_label"]

            async with sessions() as session:
                later_at = as_of + timedelta(hours=24)
                later_id = uuid4()
                player_capture_ids.append(later_id)
                session.add(MarketPlayerCaptureRunRecord(
                    capture_id=later_id,
                    url="https://www.futbin.com/27/market-player-list",
                    title="M4.2 later outcome", captured_at=later_at, observed_at=later_at,
                    status="success", quality_valid=True, total_rows=1, accepted_rows=1,
                    rejected_rows=0, parsed_records=1, rejections=[],
                ))
                session.add(MarketPlayerSnapshotRecord(
                    capture_id=later_id, player_id=player_id,
                    player_name="M4.2 Signal Card",
                    player_url=f"https://www.futbin.com/27/player/{player_id}",
                    platform="pc", current_price=500_000, updated_text=None,
                    updated_age_seconds=None, trend_percent=None, ea_average=None,
                    difference_percent=None, difference_coins=None, ea_tax=None,
                    after_tax=None, sales_url=None, source="postgres-m42-test",
                    observed_at=later_at,
                ))
                await session.commit()

            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                after = await client.get("/api/backtest/signals", params={
                    **params, "horizon_minutes": 5,
                })
                long_horizon = await client.get("/api/backtest/signals", params={
                    **params, "horizon_minutes": 1440,
                })

            assert after.status_code == 200 and long_horizon.status_code == 200
            signal_after = after.json()["signals"][0]
            assert signal_after["signal"] == signal_before["signal"]
            assert signal_after["outcomes"][0]["future_price"] == first_outcome["future_price"]
            long_outcome = long_horizon.json()["signals"][0]["outcomes"][0]
            assert long_outcome["future_price"] == 500_000
            assert long_outcome["max_favorable_excursion_pct"] > first_outcome["max_favorable_excursion_pct"]

            assert wrong_type.status_code == 200
            assert wrong_type.json()["signals"] == []
            assert summary_response.status_code == 200, summary_response.text
            summary = summary_response.json()
            assert summary["status"] == "insufficient_sample"
            assert summary["overlapping_signal_count"] == 0
            assert summary["signals_with_overlaps"] == 0
            assert summary["current_thresholds"]["development"]["sample_size"] == 1
            assert summary["current_thresholds"]["development"]["status"] == "insufficient_sample"
            assert summary["split_at"] is None
            assert summary["purged_signal_count"] == 0
            assert summary["configuration"]["transaction_tax_rate"] == 0.05
        finally:
            async with sessions() as session:
                await session.execute(delete(MarketPlayerSnapshotRecord).where(
                    MarketPlayerSnapshotRecord.player_id == player_id
                ))
                await session.execute(delete(MarketPlayerCaptureRunRecord).where(
                    MarketPlayerCaptureRunRecord.capture_id.in_(player_capture_ids)
                ))
                await session.execute(delete(MarketIndexSnapshotRecord).where(
                    MarketIndexSnapshotRecord.capture_id.in_(market_capture_ids)
                ))
                await session.execute(delete(MarketContextCaptureRunRecord).where(
                    MarketContextCaptureRunRecord.capture_id.in_(market_capture_ids)
                ))
                await session.commit()
            app.dependency_overrides.pop(get_db_session, None)
            await engine.dispose()

    _run(run())
