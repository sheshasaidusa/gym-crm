"""gym app: queue of access changes the app still has to be told about

Revision ID: f7d2b94a6c83
Revises: e6c1a83f5b72
Create Date: 2026-12-29 01:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f7d2b94a6c83"
down_revision: Union[str, Sequence[str], None] = "e6c1a83f5b72"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "app_access_changes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("gym_id", sa.Uuid(), nullable=False),
        sa.Column("app_user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["gym_id"],
            ["gyms.id"],
            name=op.f("fk_app_access_changes_gym_id_gyms"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_app_access_changes")),
    )
    op.create_index(op.f("ix_app_access_changes_gym_id"), "app_access_changes", ["gym_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_app_access_changes_gym_id"), table_name="app_access_changes")
    op.drop_table("app_access_changes")
