"""Provider-neutral contracts for FUTBIN Data Hub observations."""

from datetime import datetime
from typing import Literal

from pydantic import Field

from app.models.market_data import _FrozenModel


Platform = Literal["pc", "ps"]


class DataHubValuePickRecord(_FrozenModel):
    card_id: str
    name: str
    version_name: str
    category: str
    actual_price: int = Field(gt=0)
    actual_text: str
    expected_price: int = Field(gt=0)
    expected_text: str
    percent: float
    percent_text: str
    coins: float
    coins_text: str
    marker_radius: float = Field(gt=0)


class DataHubValuePickList(_FrozenModel):
    score: str
    view: str
    records: tuple[DataHubValuePickRecord, ...]


class DataHubValuePickGroup(_FrozenModel):
    key: str
    label: str
    card_count_text: str
    lists: tuple[DataHubValuePickList, ...]


class DataHubValuePickSnapshot(_FrozenModel):
    platform: Platform
    source: str
    source_url: str
    captured_at: datetime
    groups: tuple[DataHubValuePickGroup, ...]


class DataHubPricePremiumEstimate(_FrozenModel):
    percent: float
    percent_text: str
    coins: float
    coins_text: str
    coins_with_unit_text: str
    geometric_means_text: str
    cards_used_text: str
    uncertain: bool
    range_text: str


class DataHubPricePremiumRecord(_FrozenModel):
    category_key: str
    label: str
    variant: Literal["base", "plus"]
    series_label: str
    is_goalkeeper: bool
    raw: DataHubPricePremiumEstimate | None
    adjusted: DataHubPricePremiumEstimate | None
    unsupported_notes: dict[str, str]
    no_estimate_notes: dict[str, str]


class DataHubPricePremiumSnapshot(_FrozenModel):
    platform: Platform
    dimension: Literal["playstyles"]
    source: str
    source_url: str
    captured_at: datetime
    records: tuple[DataHubPricePremiumRecord, ...]


class DataHubFodderPoint(_FrozenModel):
    source_point_at: datetime
    source_date_text: str
    fodder: float = Field(gt=0)
    fodder_text: str
    cheapest: float = Field(gt=0)
    cheapest_text: str
    card_count_text: str
    thin: bool


class DataHubFodderRelease(_FrozenModel):
    source_point_at: datetime
    source_date_text: str
    text: str


class DataHubFodderSnapshot(_FrozenModel):
    platform: Platform
    rating: int = Field(ge=1, le=99)
    label: str
    main: bool
    source: str
    source_url: str
    captured_at: datetime
    points: tuple[DataHubFodderPoint, ...]
    releases: tuple[DataHubFodderRelease, ...]
