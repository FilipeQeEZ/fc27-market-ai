"""Selection, run telemetry, and data-coverage reporting for a small graph backfill."""

from __future__ import annotations

from datetime import datetime, timezone
from statistics import median
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    HistoricalBackfillRunRecord,
    HistoricalPlayerPricePointRecord,
    MarketPlayerCaptureRunRecord,
    MarketPlayerSnapshotRecord,
)


class HistoricalBackfillError(ValueError):
    pass


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def select_cards(rows: list[dict[str, Any]], limit: int = 60) -> list[dict[str, Any]]:
    """Select deterministically by price quantile; existing <=100 candidates are all used."""
    unique: dict[str, dict[str, Any]] = {}
    for row in rows:
        player_id = str(row["player_id"])
        unique.setdefault(player_id, row)
    ordered = sorted(
        unique.values(),
        key=lambda row: (row.get("current_price") is None, row.get("current_price") or 0, str(row["player_id"])),
    )
    if len(ordered) < 50:
        raise HistoricalBackfillError(f"Need at least 50 unique PC cards; found {len(ordered)}")
    if len(ordered) <= 100:
        selected = ordered
    else:
        size = min(max(limit, 50), 100)
        selected = []
        for bucket in range(10):
            start = bucket * len(ordered) // 10
            end = (bucket + 1) * len(ordered) // 10
            bucket_rows = ordered[start:end]
            take = size // 10 + (1 if bucket < size % 10 else 0)
            if take and bucket_rows:
                if take >= len(bucket_rows):
                    selected.extend(bucket_rows)
                else:
                    indices = [round(i * (len(bucket_rows) - 1) / (take - 1)) if take > 1 else len(bucket_rows) // 2 for i in range(take)]
                    selected.extend(bucket_rows[index] for index in indices)
    for index, card in enumerate(selected):
        card["price_bucket"] = min(9, index * 10 // max(1, len(selected)))
    return selected


def _gaps(points: list[datetime]) -> list[float]:
    ordered = sorted(set(points))
    return [(right - left).total_seconds() for left, right in zip(ordered, ordered[1:])]


def summarize_card_points(points: list[HistoricalPlayerPricePointRecord]) -> dict[str, Any]:
    by_platform: dict[str, list[HistoricalPlayerPricePointRecord]] = {"pc": [], "ps": []}
    for point in points:
        by_platform[point.platform].append(point)
    summary: dict[str, Any] = {}
    for platform, rows in by_platform.items():
        hourly = [row for row in rows if row.graph_range == "14_days"]
        daily = [row for row in rows if row.graph_range == "daily"]
        gaps = _gaps([row.observed_at for row in hourly])
        all_dates = [row.observed_at for row in rows]
        summary[platform] = {
            "points": len(rows),
            "hourly_14d_points": len(hourly),
            "daily_points": len(daily),
            "oldest_at": min(all_dates).isoformat() if all_dates else None,
            "newest_at": max(all_dates).isoformat() if all_dates else None,
            "span_seconds": (max(all_dates) - min(all_dates)).total_seconds() if len(all_dates) > 1 else 0,
            "hourly_14d_span_seconds": (max(row.observed_at for row in hourly) - min(row.observed_at for row in hourly)).total_seconds() if len(hourly) > 1 else 0,
            "daily_span_seconds": (max(row.observed_at for row in daily) - min(row.observed_at for row in daily)).total_seconds() if len(daily) > 1 else 0,
            "median_hourly_spacing_seconds": median(gaps) if gaps else None,
        }
    return summary


def build_run_report(cards: list[dict[str, Any]], started_at: datetime, completed_at: datetime) -> dict[str, Any]:
    successful = [card for card in cards if card["status"] == "success"]
    spans = [card.get("historical_span_seconds", 0) for card in successful]
    card_durations = [card.get("duration_ms", 0) for card in cards if card.get("duration_ms") is not None]
    failure_reasons: dict[str, int] = {}
    rejection_reason_counts: dict[str, int] = {}
    for card in cards:
        if card["status"] == "failed":
            reason = card.get("error_code") or "unknown"
            failure_reasons[reason] = failure_reasons.get(reason, 0) + 1
        for reason, count in card.get("rejection_reason_counts", {}).items():
            rejection_reason_counts[reason] = rejection_reason_counts.get(reason, 0) + count
    pc = sum(card.get("pc_points", 0) for card in cards)
    ps = sum(card.get("ps_points", 0) for card in cards)
    horizons = {"1h": 3600, "3h": 3 * 3600, "6h": 6 * 3600, "12h": 12 * 3600, "24h": 24 * 3600}
    available_horizons = {}
    for label, seconds in horizons.items():
        available_horizons[label] = sum(
            card.get("platforms", {}).get("pc", {}).get("hourly_14d_span_seconds", 0) >= seconds
            or card.get("platforms", {}).get("pc", {}).get("daily_span_seconds", 0) >= seconds
            for card in successful
        )
    reports = {
        "cards_requested": len(cards),
        "cards_successful": len(successful),
        "cards_failed": len(cards) - len(successful),
        "total_points": pc + ps,
        "total_pc_points": pc,
        "total_ps_points": ps,
        "total_zero_price_rejections": sum(card.get("zero_price_rejections", 0) for card in cards),
        "total_other_rejections": sum(card.get("other_rejections", 0) for card in cards),
        "total_duplicates": sum(card.get("duplicate_points", 0) for card in cards),
        "average_points_per_card": (pc + ps) / len(successful) if successful else 0,
        "median_points_per_card": median([card.get("pc_points", 0) + card.get("ps_points", 0) for card in successful]) if successful else 0,
        "cards_with_7d_history": sum(card.get("historical_span_seconds", 0) >= 7 * 86400 for card in successful),
        "cards_with_14d_history": sum(card.get("historical_span_seconds", 0) >= 14 * 86400 for card in successful),
        "cards_with_daily_history": sum(card.get("daily_points", 0) > 0 for card in successful),
        "cards_with_hourly_history": sum(card.get("hourly_points", 0) > 0 for card in successful),
        "average_historical_span_seconds": sum(spans) / len(spans) if spans else 0,
        "minimum_historical_span_seconds": min(spans) if spans else 0,
        "maximum_historical_span_seconds": max(spans) if spans else 0,
        "total_duration_ms": int((completed_at - started_at).total_seconds() * 1000),
        "average_duration_per_card_ms": sum(card_durations) / len(card_durations) if card_durations else 0,
        "failure_reasons": failure_reasons,
        "row_rejection_reasons": rejection_reason_counts,
        "backtest_compatibility": {
            "historical_data_availability_cards_with_spanning_pc_points": available_horizons,
            "m42_execution_support": "not supported by this table: M4.2 currently reads market_player_snapshots",
            "5m_15m_30m": "not supported by hourly-like/daily graph resolution",
            "strategy_performance": "not evaluated",
        },
    }
    return reports


class HistoricalBackfillService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_run(self) -> HistoricalBackfillRunRecord:
        latest = await self.session.scalar(
            select(MarketPlayerCaptureRunRecord)
            .where(
                MarketPlayerCaptureRunRecord.url.like("%/27/market-player-list%"),
                MarketPlayerCaptureRunRecord.status == "success",
            )
            .order_by(MarketPlayerCaptureRunRecord.observed_at.desc())
            .limit(1)
        )
        if latest is None:
            raise HistoricalBackfillError("No successful /27/market-player-list capture is available")
        rows = list((await self.session.scalars(
            select(MarketPlayerSnapshotRecord).where(
                MarketPlayerSnapshotRecord.capture_id == latest.capture_id,
                MarketPlayerSnapshotRecord.platform == "pc",
            )
        )).all())
        candidates: list[dict[str, Any]] = []
        for row in rows:
            path = row.player_url if row.player_url.startswith("/") else f"/{row.player_url}"
            if not path.startswith(f"/27/player/{row.player_id}/"):
                continue
            candidates.append({
                "player_id": row.player_id,
                "player_name": row.player_name,
                "url": f"https://www.futbin.com{path}",
                "current_price": row.current_price,
                "ea_average": row.ea_average,
            })
        selected = select_cards(candidates)
        cards = []
        for ordinal, card in enumerate(selected, start=1):
            cards.append({**card, "ordinal": ordinal, "status": "pending", "retries": 0})
        now = _utc_now()
        run = HistoricalBackfillRunRecord(
            run_id=uuid4(), status="running", selected_ids=[card["player_id"] for card in cards],
            cards=cards, started_at=now,
        )
        self.session.add(run)
        await self.session.commit()
        await self.session.refresh(run)
        return run

    async def get_run(self, run_id: UUID) -> HistoricalBackfillRunRecord:
        run = await self.session.get(HistoricalBackfillRunRecord, run_id)
        if run is None:
            raise HistoricalBackfillError("Backfill run not found")
        return run

    async def next_card(self, run_id: UUID) -> tuple[HistoricalBackfillRunRecord, dict[str, Any] | None]:
        run = await self.get_run(run_id)
        if run.status != "running":
            return run, None
        cards = list(run.cards)
        card = next((item for item in cards if item["status"] == "pending"), None)
        if card is None:
            await self.finish(run, cards)
            await self.session.commit()
            return run, None
        return run, card

    async def record_card(self, run: HistoricalBackfillRunRecord, player_id: str, result: dict[str, Any]) -> None:
        cards = [dict(card) for card in run.cards]
        index = next((i for i, card in enumerate(cards) if card["player_id"] == player_id), None)
        if index is None:
            raise HistoricalBackfillError("Player is not part of this run")
        if run.status != "running" or cards[index]["status"] != "pending":
            return
        cards[index].update(result)
        run.cards = cards
        if not any(card["status"] == "pending" for card in cards):
            await self.finish(run, cards)
        await self.session.commit()

    async def finish(self, run: HistoricalBackfillRunRecord, cards: list[dict[str, Any]]) -> None:
        if run.status != "running":
            return
        completed = _utc_now()
        run.completed_at = completed
        run.total_duration_ms = int((completed - run.started_at).total_seconds() * 1000)
        successes = sum(card["status"] == "success" for card in cards)
        run.status = "completed" if successes == len(cards) else "partial" if successes else "failed"
        run.report = build_run_report(cards, run.started_at, completed)

    async def stop(self, run_id: UUID) -> HistoricalBackfillRunRecord:
        run = await self.get_run(run_id)
        if run.status == "running":
            cards = [dict(card) for card in run.cards]
            for card in cards:
                if card["status"] == "pending":
                    card.update({"status": "failed", "error_code": "stopped_by_user", "error_reason": "Stopped explicitly by the user."})
            run.cards = cards
            await self.finish(run, cards)
            await self.session.commit()
        return run

