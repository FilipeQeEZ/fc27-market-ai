"""Schemas for local browser-collector requests and responses."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.market_context import MarketContextPage
from app.models.market_data import MarketPlayerSnapshot


MAX_CAPTURE_HTML_CHARACTERS = 15_000_000


class MarketPlayerListCaptureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2_048)
    capture_id: UUID | None = None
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
    success: bool
    capture_id: UUID
    observed_at: datetime
    accepted: int
    rejected: int
    persisted: bool
    persistence_status: Literal["persisted", "duplicate_capture", "skipped_invalid_quality"]
    stored_records: int


class MarketContextCaptureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page_type: MarketContextPage
    url: str = Field(min_length=1, max_length=2_048)
    capture_id: UUID
    captured_at: datetime
    html: str = Field(min_length=1, max_length=MAX_CAPTURE_HTML_CHARACTERS)
    title: str | None = Field(default=None, max_length=512)

    @field_validator("captured_at")
    @classmethod
    def captured_at_must_be_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("captured_at must include a timezone")
        return value


class MarketContextCaptureResponse(BaseModel):
    source: Literal["futbin"] = "futbin"
    page_type: MarketContextPage
    url: str
    captured_at: datetime
    title: str | None
    parser_status: Literal["success", "invalid_quality"]
    quality: ParseQualityResponse
    success: bool
    capture_id: UUID
    observed_at: datetime
    parsed_records: int
    accepted: int
    rejected: int
    persisted: bool
    persistence_status: Literal["persisted", "duplicate_capture", "skipped_invalid_quality"]
    stored_records: int


class CaptureStatusItemResponse(BaseModel):
    capture_id: UUID
    captured_at: datetime
    observed_at: datetime
    status: Literal["success", "invalid_quality", "parser_error"]
    quality_valid: bool | None
    accepted_rows: int
    rejected_rows: int
    parsed_records: int
    stored_records: int
    error_message: str | None


class MarketPlayerCaptureStatusResponse(BaseModel):
    last_successful_capture: CaptureStatusItemResponse | None
    last_failed_capture: CaptureStatusItemResponse | None


class CollectorRunStatusResponse(BaseModel):
    capture_id: UUID
    captured_at: datetime
    observed_at: datetime
    status: Literal["success", "invalid_quality", "parser_error"]
    quality_valid: bool | None
    accepted_rows: int
    rejected_rows: int
    parsed_records: int
    error_message: str | None


class CollectorSourceMonitoringResponse(BaseModel):
    last_successful_capture: CollectorRunStatusResponse | None
    last_failed_capture: CollectorRunStatusResponse | None


class CollectorMonitoringResponse(BaseModel):
    sources: dict[Literal["market-player-list", "priceranges", "market"], CollectorSourceMonitoringResponse]
