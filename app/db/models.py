"""SQLAlchemy persistence models."""

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PriceObservationRecord(Base):
    """Stored market observation, optimized for card/platform history reads."""

    __tablename__ = "price_observations"
    __table_args__ = (
        CheckConstraint("price > 0", name="ck_price_observations_price_positive"),
        Index(
            "ix_price_observations_card_platform_time",
            "card_id",
            "platform",
            "observed_at",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    card_id: Mapped[str] = mapped_column(String(100), nullable=False)
    platform: Mapped[str] = mapped_column(String(20), nullable=False)
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
