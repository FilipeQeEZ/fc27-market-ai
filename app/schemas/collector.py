"""Schemas for local browser-collector requests and responses."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.market_data import MarketPlayerSnapshot


MAX_CAPTURE_HTML_CHARACTERS = 15_000_000


class MarketPlayerListCaptureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2_048)
    captured_at: datetime
    html: str = Field(min_length=1, max_length=MAX_CAPTURE_HTML_CHARACTERS)
    title: str | None = Field(default=None, max_length=512)

    @field_validator("captured_at")
    @classmethod
    def captured_at_must_be_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("captured_at must include a timezone")
        return value


class RejectedRowResponse(BaseModel):
    row_number: int
    reason: str


class ParseQualityResponse(BaseModel):
    is_valid: bool
    total_rows: int
    accepted_rows: int
    rejected_rows: int
    rejections: list[RejectedRowResponse]


class MarketPlayerListCaptureResponse(BaseModel):
    source: Literal["futbin"] = "futbin"
    url: str
    captured_at: datetime
    title: str | None
    parser_status: Literal["success", "invalid_quality"]
    quality: ParseQualityResponse
    records: list[MarketPlayerSnapshot]
