"""Persistence operations for price observations."""

from datetime import datetime

from sqlalchemy import Select, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import PriceObservationRecord
from app.models.market import MarketPlatform, PriceObservation


class PriceObservationRepository:
    """Store and query observations without leaking SQL into API routes."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save(self, observation: PriceObservation) -> PriceObservation:
        await self.save_many([observation])
        statement = select(PriceObservationRecord).where(
            PriceObservationRecord.card_id == observation.card_id,
            PriceObservationRecord.platform == observation.platform.value,
            PriceObservationRecord.observed_at == observation.observed_at,
            PriceObservationRecord.source == observation.source,
        )
        record = await self._session.scalar(statement)
        if record is None:
            raise RuntimeError("Saved observation could not be read back.")
        return _to_domain(record)

    async def save_many(self, observations: list[PriceObservation]) -> int:
        """Insert a batch atomically, ignoring repeated source observation keys."""
        if not observations:
            return 0
        values = [
            {
                "card_id": observation.card_id,
                "platform": observation.platform.value,
                "price": observation.price,
                "observed_at": observation.observed_at,
                "source": observation.source,
            }
            for observation in observations
        ]
        statement = (
            insert(PriceObservationRecord)
            .values(values)
            .on_conflict_do_nothing(constraint="uq_price_observations_identity")
            .returning(PriceObservationRecord.id)
        )
        inserted_ids = (await self._session.scalars(statement)).all()
        await self._session.commit()
        return len(inserted_ids)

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
