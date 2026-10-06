"""Make repeated provider observations idempotent.

Revision ID: 0002_observation_identity
Revises: 0001_price_observations
Create Date: 2026-10-06
"""

from typing import Sequence, Union

from alembic import op


revision: str = "0002_observation_identity"
down_revision: Union[str, None] = "0001_price_observations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index("ix_price_observations_card_platform_time", table_name="price_observations")
    op.create_unique_constraint(
        "uq_price_observations_identity",
        "price_observations",
        ["card_id", "platform", "observed_at", "source"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_price_observations_identity",
        "price_observations",
        type_="unique",
    )
    op.create_index(
        "ix_price_observations_card_platform_time",
        "price_observations",
        ["card_id", "platform", "observed_at"],
        unique=False,
    )
