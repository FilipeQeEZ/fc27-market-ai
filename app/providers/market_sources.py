"""Provider contracts describe requested data, independent of collection method."""

from collections.abc import Sequence
from typing import Protocol

from app.models.market_data import (
    ConsumableSnapshot,
    ManagerPriceSnapshot,
    MarketIndexSnapshot,
    MarketPlayerSnapshot,
    PriceRangeEvent,
    SalesObservation,
)
from app.parsers.futbin_player_page import FutbinPlayerPage


class MarketPlayerListProvider(Protocol):
    def get_market_players(self, *, platform: str | None = None) -> Sequence[MarketPlayerSnapshot]: ...


class PriceRangeProvider(Protocol):
    def get_price_range_events(self) -> Sequence[PriceRangeEvent]: ...


class MarketIndexProvider(Protocol):
    def get_market_index(self) -> MarketIndexSnapshot: ...


class PlayerPageProvider(Protocol):
    def get_player_page(self, player_id: str, *, slug: str | None = None) -> FutbinPlayerPage: ...


class SalesHistoryProvider(Protocol):
    def get_sales_history(self, player_id: str, *, platform: str) -> Sequence[SalesObservation]: ...


class ConsumableProvider(Protocol):
    def get_consumables(self, *, platform: str | None = None) -> Sequence[ConsumableSnapshot]: ...


class ManagerPriceProvider(Protocol):
    def get_manager_prices(self, *, platform: str | None = None) -> Sequence[ManagerPriceSnapshot]: ...
