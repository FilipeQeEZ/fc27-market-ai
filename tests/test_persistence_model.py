from sqlalchemy import CheckConstraint

from app.db.models import PriceObservationRecord


def test_price_observation_table_has_expected_columns_and_index() -> None:
    table = PriceObservationRecord.__table__

    assert set(table.columns.keys()) == {
        "id",
        "card_id",
        "platform",
        "price",
        "observed_at",
        "source",
    }
    assert table.primary_key.columns.keys() == ["id"]
    assert any(isinstance(item, CheckConstraint) for item in table.constraints)
    assert "ix_price_observations_card_platform_time" in {
        index.name for index in table.indexes
    }
