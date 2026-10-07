"""Typed, provider-neutral contracts for normalized market data."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class MarketPlayerSnapshot(_FrozenModel):
    player_id: str
    player_name: str
    player_url: str
    platform: str
    current_price: int | None = Field(default=None, gt=0)
    updated_text: str | None = None
    updated_age_seconds: int | None = Field(default=None, ge=0)
    trend_percent: float | None = None
    ea_average: int | None = Field(default=None, ge=0)
    difference_percent: float | None = None
    difference_coins: int | None = Field(default=None, ge=0)
    ea_tax: int | None = Field(default=None, ge=0)
    after_tax: int | None = Field(default=None, ge=0)
    sales_url: str | None = None
    source: str
    observed_at: datetime | None = None


class CaptureRowRejection(_FrozenModel):
    row_number: int = Field(ge=1)
    reason: str


class MarketPlayerCaptureRun(_FrozenModel):
    """Metadata and quality outcome for one idempotent browser capture event."""

    capture_id: UUID
    url: str
    title: str | None = None
    captured_at: datetime
    observed_at: datetime
    status: Literal["success", "invalid_quality", "parser_error"]
    quality_valid: bool | None = None
    total_rows: int = Field(default=0, ge=0)
    accepted_rows: int = Field(default=0, ge=0)
    rejected_rows: int = Field(default=0, ge=0)
    parsed_records: int = Field(default=0, ge=0)
    rejections: tuple[CaptureRowRejection, ...] = ()
    error_message: str | None = None


class MarketPlayerCaptureStatus(_FrozenModel):
    capture_id: UUID
    captured_at: datetime
    observed_at: datetime
    status: Literal["success", "invalid_quality", "parser_error"]
    quality_valid: bool | None = None
    accepted_rows: int = Field(ge=0)
    rejected_rows: int = Field(ge=0)
    parsed_records: int = Field(ge=0)
    stored_records: int = Field(ge=0)
    error_message: str | None = None


class PlayerPageMarketSnapshot(_FrozenModel):
    """Provider-neutral market data observed on a player's detail page."""

    platform: str
    current_lowest_price: int | None = Field(default=None, gt=0)
    recent_prices: tuple[int, ...] = ()
    price_update_text: str | None = None
    price_age_seconds: int | None = Field(default=None, ge=0)
    price_range_min: int | None = Field(default=None, ge=0)
    price_range_max: int | None = Field(default=None, ge=0)
    source: str
    observed_at: datetime | None = None


class PlayerPageSnapshot(_FrozenModel):
    """Source-neutral identity and platform markets for a player page."""

    player_id: str
    player_name: str | None = None
    markets: dict[str, PlayerPageMarketSnapshot]


class PriceRangeEvent(_FrozenModel):
    player_id: str
    player_name: str
    rating: int = Field(ge=0, le=99)
    position: str
    version: str
    old_min: int = Field(ge=0)
    old_max: int = Field(ge=0)
    new_min: int = Field(ge=0)
    new_max: int = Field(ge=0)
    updated_on: date
    source: str
    observed_at: datetime | None = None

    @model_validator(mode="after")
    def validate_price_ranges(self) -> "PriceRangeEvent":
        if self.old_min > self.old_max:
            raise ValueError("old_min must be less than or equal to old_max")
        if self.new_min > self.new_max:
            raise ValueError("new_min must be less than or equal to new_max")
        return self


class HistoricalPricePoint(_FrozenModel):
    timestamp: datetime
    value: float
    source: str
    platform: str | None = None


class MarketTopMover(_FrozenModel):
    player_id: str
    player_name: str
    player_url: str
    period: str
    direction: Literal["gainer", "loser"]
    change_percent: float
    current_price: int | None = Field(default=None, gt=0)
    source: str
    platform: str | None = None


class MarketIndexSnapshot(_FrozenModel):
    current_index: dict[str, float]
    intraday_series: dict[str, tuple[HistoricalPricePoint, ...]]
    daily_series: dict[str, tuple[HistoricalPricePoint, ...]]
    momentum_percent: dict[str, float]
    top_movers: tuple[MarketTopMover, ...] = ()
    source: str
    observed_at: datetime | None = None


class SalesObservation(_FrozenModel):
    player_id: str
    platform: str
    price: int = Field(gt=0)
    observed_at: datetime
    source: str
    sale_id: str | None = None


class ConsumableSnapshot(_FrozenModel):
    item_id: str
    name: str
    platform: str
    price: int | None = Field(default=None, gt=0)
    min_price: int | None = Field(default=None, ge=0)
    max_price: int | None = Field(default=None, ge=0)
    boost: tuple[str, ...] = ()
    preferred_positions: tuple[str, ...] = ()
    source: str
    observed_at: datetime | None = None


class ManagerPriceSnapshot(_FrozenModel):
    country_id: str | None = None
    country: str
    card_tier: str
    platform: str | None
    price: int | None = Field(default=None, gt=0)
    source: str
    observed_at: datetime | None = None
