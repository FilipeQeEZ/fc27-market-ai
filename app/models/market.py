"""Small domain types for normalized market price observations."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class MarketPlatform(StrEnum):
    """Supported market platform identifiers."""

    PC = "pc"


class MarketPriceSnapshot(BaseModel):
    """A provider-independent observation of one card's market price."""

    model_config = ConfigDict(frozen=True)

    item_id: str = Field(min_length=1, description="Normalized player/card identifier")
    platform: MarketPlatform
    price: int = Field(gt=0, description="Price in in-game coins")
    observed_at: datetime
    provider: str = Field(min_length=1, description="Source provider identifier")

    @field_validator("item_id", "provider")
    @classmethod
    def strip_identifiers(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Identifier cannot be blank.")
        return normalized

    @field_validator("observed_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("observed_at must include a timezone.")
        return value
