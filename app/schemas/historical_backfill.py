"""API contracts for explicit, bounded historical backfill runs."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.collector import MAX_CAPTURE_HTML_CHARACTERS


class HistoricalBackfillCaptureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2048)
    captured_at: datetime
    html: str = Field(min_length=1, max_length=MAX_CAPTURE_HTML_CHARACTERS)
    title: str | None = Field(default=None, max_length=512)
    duration_ms: int = Field(default=0, ge=0)
    retry_count: int = Field(default=0, ge=0, le=3)

    @field_validator("captured_at")
    @classmethod
    def aware_capture_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("captured_at must include a timezone")
        return value


class HistoricalBackfillFailureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    error_code: Literal["navigation_error", "capture_error", "network_error", "page_timeout"]
    error_reason: str = Field(min_length=1, max_length=1000)
    duration_ms: int = Field(ge=0)
    retry_count: int = Field(default=0, ge=0, le=3)


class HistoricalBackfillCardResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    player_id: str
    player_name: str
    url: str
    ordinal: int
    status: Literal["pending", "success", "failed"]


class HistoricalBackfillRunResponse(BaseModel):
    run_id: UUID
    status: str
    selected_ids: list[str]
    cards: list[dict[str, Any]]
    started_at: datetime
    completed_at: datetime | None
    total_duration_ms: int | None
    report: dict[str, Any] | None


class HistoricalBackfillNextResponse(BaseModel):
    run: HistoricalBackfillRunResponse
    next_card: dict[str, Any] | None


class HistoricalBackfillCaptureResponse(BaseModel):
    run_id: UUID
    player_id: str
    status: Literal["success", "failed"]
    accepted_points: int = 0
    rejected_points: int = 0
    duplicate_points: int = 0
    pc_points: int = 0
    ps_points: int = 0
    data_quality: dict[str, Any] = Field(default_factory=dict)
