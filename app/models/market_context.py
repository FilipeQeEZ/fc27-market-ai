"""Capture metadata shared by FUTBIN context pages."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


MarketContextPage = Literal["priceranges", "market"]
MarketContextCaptureStatus = Literal["success", "invalid_quality", "parser_error"]


class _FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class MarketContextRejection(_FrozenModel):
    row_number: int = Field(ge=1)
    reason: str


class MarketContextCaptureRun(_FrozenModel):
    capture_id: UUID
    page_type: MarketContextPage
    url: str
    title: str | None = None
    captured_at: datetime
    observed_at: datetime
    status: MarketContextCaptureStatus
    quality_valid: bool | None = None
    total_rows: int = Field(default=0, ge=0)
    accepted_rows: int = Field(default=0, ge=0)
    rejected_rows: int = Field(default=0, ge=0)
    parsed_records: int = Field(default=0, ge=0)
    rejections: tuple[MarketContextRejection, ...] = ()
    error_message: str | None = None
