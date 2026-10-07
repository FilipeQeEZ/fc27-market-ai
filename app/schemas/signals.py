"""HTTP contracts for deterministic M4.1 read-time signals."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


SignalTypeSchema = Literal[
    "UNDERVALUED_DIP", "MOMENTUM_ENTRY", "MARKET_PANIC",
    "RANGE_CHANGE_OPPORTUNITY", "MARKET_RECOVERY", "RELATIVE_STRENGTH",
]
ActionSchema = Literal["BUY", "SELL", "WATCH", "AVOID"]
RiskSchema = Literal["LOW", "MEDIUM", "HIGH", "UNKNOWN"]
DirectionSchema = Literal["up", "down", "flat", "unknown"]
HorizonSchema = Literal["VERY_SHORT", "SHORT", "MEDIUM", "LONG", "UNKNOWN"]
StatusSchema = Literal[
    "available", "no_signal", "insufficient_history", "insufficient_quality",
    "stale_data", "partial",
]


class SignalEvidenceResponse(BaseModel):
    metric: str
    platform: str | None
    value: float | int | str | None
    observed_at: datetime
    source_id: str | None
    note: str


class TradingSignalResponse(BaseModel):
    signal_id: UUID
    signal_type: SignalTypeSchema
    player_id: str | None
    platform: str | None
    action: ActionSchema
    score: int = Field(ge=0, le=100)
    confidence: int = Field(ge=0, le=100)
    risk: RiskSchema
    current_price: int | None
    reference_price: float | None
    expected_direction: DirectionSchema
    expected_move_percent: float | None
    time_horizon: HorizonSchema
    entry_conditions: list[str]
    invalidation_conditions: list[str]
    evidence: list[SignalEvidenceResponse]
    generated_at: datetime
    observed_at: datetime | None
    data_status: str
    reason: str


class SignalCheckResponse(BaseModel):
    signal_type: SignalTypeSchema
    status: Literal["generated", "not_generated", "insufficient_history", "stale_data",
                    "insufficient_quality", "conflicting_evidence"]
    reason: str


class SignalAnalysisResponse(BaseModel):
    as_of: datetime
    status: StatusSchema
    player_id: str | None
    platform: str | None
    input_coverage: Literal["complete", "truncated"]
    truncated_sources: list[str]
    signals: list[TradingSignalResponse]
    checks: list[SignalCheckResponse]


class SignalListResponse(BaseModel):
    as_of: datetime
    status: StatusSchema
    input_coverage: Literal["complete", "truncated"]
    truncated_sources: list[str]
    total_count: int
    offset: int
    limit: int
    signals: list[TradingSignalResponse]
