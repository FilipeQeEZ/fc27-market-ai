"""Persistence operations for price observations."""

from datetime import datetime

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import PriceObservationRecord
from app.models.market import MarketPlatform, PriceObservation


class PriceObservationRepository:
    """Store and query observations without leaking SQL into API routes."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save(self, observation: PriceObservation) -> PriceObservation:
        record = PriceObservationRecord(
            card_id=observation.card_id,
            platform=observation.platform.value,
            price=observation.price,
            observed_at=observation.observed_at,
            source=observation.source,
        )
        self._session.add(record)
        await self._session.commit()
        await self._session.refresh(record)
        return _to_domain(record)

    async def get_for_card(
        self,
        card_id: str,
        platform: MarketPlatform,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[PriceObservation]:
        statement: Select[tuple[PriceObservationRecord]] = select(PriceObservationRecord).where(
            PriceObservationRecord.card_id == card_id,
            PriceObservationRecord.platform == platform.value,
        )
        if start is not None:
            statement = statement.where(PriceObservationRecord.observed_at >= start)
        if end is not None:
            statement = statement.where(PriceObservationRecord.observed_at < end)
        statement = statement.order_by(PriceObservationRecord.observed_at, PriceObservationRecord.id)
        records = (await self._session.scalars(statement)).all()
        return [_to_domain(record) for record in records]


def _to_domain(record: PriceObservationRecord) -> PriceObservation:
    return PriceObservation(
        card_id=record.card_id,
        platform=MarketPlatform(record.platform),
        price=record.price,
        observed_at=record.observed_at,
        source=record.source,
    )
