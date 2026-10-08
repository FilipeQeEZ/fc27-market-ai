"""Contracts for aggregated historical player-page graph observations."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.parsers._quality import ParseQuality


GraphRange = Literal["14_days", "daily"]
GraphResolution = Literal["hourly_like", "daily"]
FutbinPlatform = Literal["pc", "ps"]


class HistoricalGraphObservation(BaseModel):
    """One positive-price point from a FUTBIN historical chart series.

    ``observed_at`` is the source graph's timestamp. ``captured_at`` is when
    this HTML snapshot was collected; the values are intentionally distinct.
    """

    model_config = ConfigDict(frozen=True)

    player_id: str = Field(min_length=1, max_length=100)
    platform: FutbinPlatform
    observed_at: datetime
    price: int = Field(gt=0)
    resolution: GraphResolution
    graph_range: GraphRange
    source: str = Field(min_length=1, max_length=100)
    source_url: str | None = Field(default=None, max_length=2048)
    captured_at: datetime

    @field_validator("observed_at", "captured_at")
    @classmethod
    def require_aware_timestamps(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamps must be timezone-aware")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def resolution_matches_graph_range(self) -> "HistoricalGraphObservation":
        expected = "hourly_like" if self.graph_range == "14_days" else "daily"
        if self.resolution != expected:
            raise ValueError("resolution must match the observed FUTBIN graph range")
        return self


class HistoricalPointRejection(BaseModel):
    model_config = ConfigDict(frozen=True)

    platform: FutbinPlatform
    graph_range: GraphRange
    row_number: int = Field(ge=1)
    reason: str


class HistoricalGraphParseResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    player_id: str
    observations: tuple[HistoricalGraphObservation, ...]
    quality: ParseQuality
    rejections: tuple[HistoricalPointRejection, ...] = ()
    source_url: str | None = None


def merge_historical_views(
    observations: tuple[HistoricalGraphObservation, ...]
    | list[HistoricalGraphObservation],
) -> tuple[HistoricalGraphObservation, ...]:
    """Merge graph views without interpolating or hiding distinct timestamps.

    At an exact player/platform/timestamp collision, the 14-day hourly-like
    point wins over the daily point. Nonmatching daily timestamps remain as
    separate observations, including within the broader overlapping span.
    """
    selected: dict[tuple[str, str, datetime], HistoricalGraphObservation] = {}
    for point in observations:
        key = (point.player_id, point.platform, point.observed_at)
        previous = selected.get(key)
        if previous is None:
            selected[key] = point
            continue
        if point.resolution == "hourly_like" and previous.resolution != "hourly_like":
            selected[key] = point
        elif point.resolution == previous.resolution and point.graph_range == previous.graph_range:
            # Repeated identical source points are idempotent. Conflicting
            # values are rejected by the page parser before reaching this merge.
            if point.price != previous.price:
                raise ValueError("Conflicting historical prices at the same source identity")
    return tuple(sorted(
        selected.values(),
        key=lambda item: (item.player_id, item.platform, item.observed_at, item.graph_range),
    ))
