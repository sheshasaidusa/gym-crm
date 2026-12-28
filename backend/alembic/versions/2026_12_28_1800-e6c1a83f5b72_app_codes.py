"""gym app: one-time codes, linked app accounts, and which app a gym has

Revision ID: e6c1a83f5b72
Revises: d5b7013a8e24
Create Date: 2026-12-28 18:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e6c1a83f5b72"
down_revision: Union[str, Sequence[str], None] = "d5b7013a8e24"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("gyms") as t:
        t.add_column(sa.Column("app_gym_id", sa.Uuid(), nullable=True))
        t.create_unique_constraint(op.f("uq_gyms_app_gym_id"), ["app_gym_id"])
    with op.batch_alter_table("member_accounts") as t:
        t.add_column(sa.Column("app_code", sa.String(length=8), nullable=True))
        t.add_column(sa.Column("app_code_expires_at", sa.DateTime(timezone=True), nullable=True))
        t.add_column(sa.Column("app_user_id", sa.Uuid(), nullable=True))
        t.add_column(sa.Column("app_linked_at", sa.DateTime(timezone=True), nullable=True))
        t.add_column(sa.Column("app_last_seen_at", sa.DateTime(timezone=True), nullable=True))
        t.add_column(sa.Column("app_off_at", sa.DateTime(timezone=True), nullable=True))
        t.create_unique_constraint(op.f("uq_member_accounts_app_code"), ["app_code"])
        t.create_unique_constraint(
            "uq_member_accounts_gym_id_app_user_id", ["gym_id", "app_user_id"]
        )
        t.create_index(op.f("ix_member_accounts_app_user_id"), ["app_user_id"])


def downgrade() -> None:
    with op.batch_alter_table("member_accounts") as t:
        t.drop_index(op.f("ix_member_accounts_app_user_id"))
        t.drop_constraint("uq_member_accounts_gym_id_app_user_id", type_="unique")
        t.drop_constraint(op.f("uq_member_accounts_app_code"), type_="unique")
        for name in (
            "app_off_at",
            "app_last_seen_at",
            "app_linked_at",
            "app_user_id",
            "app_code_expires_at",
            "app_code",
        ):
            t.drop_column(name)
    with op.batch_alter_table("gyms") as t:
        t.drop_constraint(op.f("uq_gyms_app_gym_id"), type_="unique")
        t.drop_column("app_gym_id")
