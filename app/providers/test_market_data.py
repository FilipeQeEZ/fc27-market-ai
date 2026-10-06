"""Deterministic fixture provider for development and integration checks."""

from datetime import datetime, timezone

from app.providers.market_data import RawMarketObservation


class TestMarketDataProvider:
    """Return a fixed batch without network access or wall-clock dependence."""

    __test__ = False

    name = "test-market-data"

    async def fetch_observations(self) -> tuple[RawMarketObservation, ...]:
        return (
            RawMarketObservation("test-card-001", "pc", 1200, datetime(2026, 10, 6, 12, 0, tzinfo=timezone.utc)),
            RawMarketObservation("test-card-002", "pc", 8500, datetime(2026, 10, 6, 12, 5, tzinfo=timezone.utc)),
            RawMarketObservation("test-card-003", "pc", 42000, datetime(2026, 10, 6, 12, 10, tzinfo=timezone.utc)),
            RawMarketObservation("test-card-004", "pc", 175000, datetime(2026, 10, 6, 12, 15, tzinfo=timezone.utc)),
        )
