"""HTTP response contracts for the deterministic M3.3 event layer."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


EventTypeSchema = Literal[
    "MARKET_WIDE_MOVE", "MARKET_REGIME_CHANGE", "ANOMALY_CLUSTER",
    "PRICE_RANGE_EVENT", "MARKET_SHOCK", "POSSIBLE_EXTERNAL_EVENT",
]
DirectionSchema = Literal["bullish", "bearish", "neutral"]
SeveritySchema = Literal["low", "moderate", "high"]
RegimeSchema = Literal[
    "CALM", "BULLISH", "BEARISH", "HIGH_VOLATILITY", "SHOCK",
    "TRANSITION", "INSUFFICIENT_HISTORY", "STALE_DATA",
]
DataQualitySchema = Literal["high", "moderate", "low", "insufficient"]


class EventEvidenceResponse(BaseModel):
    metric: str
    platform: str | None
    value: float | int | str | None
    observed_at: datetime
    source_id: str | None
    note: str


class MarketEventResponse(BaseModel):
    event_id: UUID
    event_type: EventTypeSchema
    platform: str | None
    platforms_involved: list[str]
    start_time: datetime
    end_time: datetime
    detected_at: datetime
    direction: DirectionSchema
    magnitude: float | None
    magnitude_unit: str | None
    severity: SeveritySchema
    confidence: int | None = Field(default=None, ge=0, le=100)
    data_quality: DataQualitySchema
    current_regime: RegimeSchema | None
    previous_regime: RegimeSchema | None
    data_sufficiency: str
    supporting_evidence: list[EventEvidenceResponse]
    source_timestamps: list[datetime]
    cause_unknown: bool
    external_confirmation_required: bool


class EventAnalysisResponse(BaseModel):
    as_of: datetime
    status: Literal["available", "partial", "no_events", "no_clusters",
                    "insufficient_history", "stale_data"]
    input_coverage: Literal["complete", "truncated"]
    truncated_sources: list[str]
    events: list[MarketEventResponse]


class RegimePlatformResponse(BaseModel):
    platform: str
    state: RegimeSchema
    previous_state: RegimeSchema
    changed_at: datetime | None
    confidence: int | None = Field(default=None, ge=0, le=100)
    data_quality: DataQualitySchema
    evidence: list[EventEvidenceResponse]


class MarketRegimeResponse(BaseModel):
    as_of: datetime
    current_state: RegimeSchema
    previous_state: RegimeSchema
    changed_at: datetime | None
    confidence: int | None = Field(default=None, ge=0, le=100)
    data_quality: DataQualitySchema
    status: str
    input_coverage: Literal["complete", "truncated"]
    truncated_sources: list[str]
    platforms: list[RegimePlatformResponse]
    supporting_evidence: list[EventEvidenceResponse]
