"""Persistence boundary for FUTBIN historical player-page graph data."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Select, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import HistoricalPlayerPricePointRecord
from app.models.historical_data import HistoricalGraphObservation, HistoricalGraphParseResult


@dataclass(frozen=True, slots=True)
class HistoricalPersistenceResult:
    inserted_records: int
    duplicate_records: int


class HistoricalPointConflictError(ValueError):
    """A repeated source identity was returned with a different price."""


class HistoricalPlayerPriceRepository:
    """Store historical graph aggregates separately from live collector rows."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save_parse_result(
        self, result: HistoricalGraphParseResult
    ) -> HistoricalPersistenceResult:
        if not result.quality.is_valid:
            raise ValueError("Cannot persist a historical graph with invalid parse quality")
        return await self.save_observations(result.observations)

    async def save_observations(
        self, observations: tuple[HistoricalGraphObservation, ...]
    ) -> HistoricalPersistenceResult:
        if not observations:
            return HistoricalPersistenceResult(inserted_records=0, duplicate_records=0)
        values = [item.model_dump() for item in observations]
        inserted = (
            await self._session.scalars(
                insert(HistoricalPlayerPricePointRecord)
                .values(values)
                .on_conflict_do_nothing(
                    constraint="uq_historical_player_price_point_identity"
                )
                .returning(HistoricalPlayerPricePointRecord.id)
            )
        ).all()
        inserted_count = len(inserted)
        identities = [
            (item.player_id, item.platform, item.observed_at, item.graph_range, item.source)
            for item in observations
        ]
        existing = (
            await self._session.execute(
                select(
                    HistoricalPlayerPricePointRecord.player_id,
                    HistoricalPlayerPricePointRecord.platform,
                    HistoricalPlayerPricePointRecord.observed_at,
                    HistoricalPlayerPricePointRecord.graph_range,
                    HistoricalPlayerPricePointRecord.source,
                    HistoricalPlayerPricePointRecord.price,
                ).where(
                    tuple_(
                        HistoricalPlayerPricePointRecord.player_id,
                        HistoricalPlayerPricePointRecord.platform,
                        HistoricalPlayerPricePointRecord.observed_at,
                        HistoricalPlayerPricePointRecord.graph_range,
                        HistoricalPlayerPricePointRecord.source,
                    ).in_(identities)
                )
            )
        ).all()
        stored_prices = {
            (row.player_id, row.platform, row.observed_at, row.graph_range, row.source): row.price
            for row in existing
        }
        submitted_prices: dict[tuple[object, ...], int] = {}
        for item in observations:
            key = (item.player_id, item.platform, item.observed_at, item.graph_range, item.source)
            previous_submitted = submitted_prices.setdefault(key, item.price)
            stored_price = stored_prices.get(key)
            if previous_submitted != item.price or stored_price != item.price:
                await self._session.rollback()
                raise HistoricalPointConflictError(
                    "A historical point source identity already exists with a different price"
                )
        await self._session.commit()
        return HistoricalPersistenceResult(
            inserted_records=inserted_count,
            duplicate_records=len(observations) - inserted_count,
        )

    async def get_for_player(
        self,
        player_id: str,
        platform: str,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[HistoricalPlayerPricePointRecord]:
        statement: Select[tuple[HistoricalPlayerPricePointRecord]] = select(
            HistoricalPlayerPricePointRecord
        ).where(
            HistoricalPlayerPricePointRecord.player_id == player_id,
            HistoricalPlayerPricePointRecord.platform == platform,
        )
        if start is not None:
            statement = statement.where(HistoricalPlayerPricePointRecord.observed_at >= start)
        if end is not None:
            statement = statement.where(HistoricalPlayerPricePointRecord.observed_at <= end)
        statement = statement.order_by(
            HistoricalPlayerPricePointRecord.observed_at,
            HistoricalPlayerPricePointRecord.graph_range,
        )
        return list((await self._session.scalars(statement)).all())
