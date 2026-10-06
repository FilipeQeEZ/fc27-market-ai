from datetime import datetime, timezone

import pytest

from app.core.config import Settings
from app.models.market import MarketPlatform, MarketPriceSnapshot


def test_settings_read_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/market")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("DEBUG", "yes")

    settings = Settings.from_env()

    assert settings.database_url == "postgresql://localhost/market"
    assert settings.environment == "test"
    assert settings.debug is True


def test_market_price_snapshot_requires_timezone() -> None:
    snapshot = MarketPriceSnapshot(
        item_id="card-123",
        platform=MarketPlatform.PC,
        price=1250,
        observed_at=datetime(2026, 10, 6, tzinfo=timezone.utc),
        provider="example",
    )

    assert snapshot.price == 1250
    assert snapshot.observed_at.utcoffset().total_seconds() == 0


def test_market_price_snapshot_rejects_naive_timestamp() -> None:
    with pytest.raises(ValueError, match="timezone"):
        MarketPriceSnapshot(
            item_id="card-123",
            platform=MarketPlatform.PC,
            price=1250,
            observed_at=datetime(2026, 10, 6),
            provider="example",
        )
