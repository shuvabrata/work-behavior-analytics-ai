"""null event_time

Revision ID: 327d29b5236c
Revises: d4e5f6a7b8c9
Create Date: 2026-12-06 15:03:54.943599

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '327d29b5236c'
down_revision: Union[str, Sequence[str], None] = 'd4e5f6a7b8c9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Allow NULL event_time and keep dedup working under NULLs.

    Downgrade restores NOT NULL and the default NULLS DISTINCT constraint; it
    fails if any NULL-time rows exist, which is intentional and lossy.
    """
    op.alter_column(
        "activity_events", "event_time",
        existing_type=sa.DateTime(timezone=True), nullable=True,
    )
    op.alter_column(
        "activity_actions", "event_time",
        existing_type=sa.DateTime(timezone=True), nullable=True,
    )
    # The dedup constraint includes event_time.  Postgres treats NULL as
    # distinct by default, which would stop ON CONFLICT from matching and
    # let every re-scan insert a duplicate row.  NULLS NOT DISTINCT restores
    # dedup (Postgres 15+; this repo pins 17).
    op.drop_constraint("uq_activity_events_dedup", "activity_events", type_="unique")
    op.create_unique_constraint(
        "uq_activity_events_dedup",
        "activity_events",
        ["source", "entity_type", "entity_id", "event_time", "content_hash"],
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    """Restore NOT NULL and the default NULLS DISTINCT dedup constraint."""
    op.drop_constraint("uq_activity_events_dedup", "activity_events", type_="unique")
    op.create_unique_constraint(
        "uq_activity_events_dedup",
        "activity_events",
        ["source", "entity_type", "entity_id", "event_time", "content_hash"],
    )
    op.alter_column(
        "activity_actions", "event_time",
        existing_type=sa.DateTime(timezone=True), nullable=False,
    )
    op.alter_column(
        "activity_events", "event_time",
        existing_type=sa.DateTime(timezone=True), nullable=False,
    )
