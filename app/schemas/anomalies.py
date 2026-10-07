"""API response contracts for deterministic anomaly analyses."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


AnomalyTypeSchema = Literal[
    "PRICE_LEVEL_ANOMALY", "PRICE_MOVE_ANOMALY", "RELATIVE_MARKET_ANOMALY",
    "PRICE_RANGE_ANOMALY", "MARKET_ANOMALY",
]
SeveritySchema = Literal["low", "medium", "high"]
CheckStatusSchema = Literal[
    "anomaly", "normal", "insufficient_history", "insufficient_quality", "stale_data"
]
AnalysisStatusSchema = Literal[
    "anomaly", "normal", "insufficient_history", "insufficient_quality", "stale_data"
]


class AnomalyEvidenceResponse(BaseModel):
    metric: str
    window: str | None
    actual_value: float | int | None
    reference_value: float | int | None
    threshold: float | int | None
    observed_at: datetime
    note: str


class MarketAnomalyResponse(BaseModel):
    anomaly_id: UUID
    anomaly_type: AnomalyTypeSchema
    player_id: str | None
    platform: str | None
    detected_at: datetime
    anomaly_score: int = Field(ge=0, le=100)
    severity: SeveritySchema
    confidence: int = Field(ge=0, le=100)
    confidence_status: Literal["weak", "moderate", "strong"]
    primary_metric: str
    baseline_value: float | int | None
    actual_value: float | int | None
    deviation: float | int | None
    supporting_evidence: list[AnomalyEvidenceResponse]
    feature_timestamps: list[datetime]
    data_sufficiency: Literal["heuristic", "statistical_baseline", "single_event"]


class AnomalyCheckResponse(BaseModel):
    anomaly_type: AnomalyTypeSchema
    status: CheckStatusSchema
    reason: str


class AnomalyAnalysisResponse(BaseModel):
    analyzed_at: datetime
    status: AnalysisStatusSchema
    player_id: str | None
    platform: str | None
    anomalies: list[MarketAnomalyResponse]
    checks: list[AnomalyCheckResponse]
