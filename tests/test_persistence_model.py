from sqlalchemy import CheckConstraint, UniqueConstraint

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
    identity_constraint = next(
        constraint
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    )
    assert identity_constraint.name == "uq_price_observations_identity"
    assert list(identity_constraint.columns.keys()) == ["card_id", "platform", "observed_at", "source"]
