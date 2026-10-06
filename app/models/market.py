"""Small domain types for normalized market price observations."""

from datetime import datetime
from enum import StrEnum

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator


class MarketPlatform(StrEnum):
    """Supported market platform identifiers."""

    PC = "pc"


class PriceObservation(BaseModel):
    """A provider-independent observation of one card's market price."""

    model_config = ConfigDict(frozen=True)

    card_id: str = Field(
        min_length=1,
        validation_alias=AliasChoices("card_id", "item_id"),
        description="Normalized player/card identifier",
    )
    platform: MarketPlatform
    price: int = Field(strict=True, gt=0, description="Price in in-game coins")
    observed_at: datetime
    source: str = Field(
        min_length=1,
        validation_alias=AliasChoices("source", "provider"),
        description="Source provider identifier",
    )

    @field_validator("card_id", "source")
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

    @property
    def item_id(self) -> str:
        """Compatibility with the M1.1 provider contract terminology."""
        return self.card_id

    @property
    def provider(self) -> str:
        """Compatibility with the M1.1 provider contract terminology."""
        return self.source


# Keep the M1.1 public type name working while standardizing on PriceObservation.
MarketPriceSnapshot = PriceObservation
