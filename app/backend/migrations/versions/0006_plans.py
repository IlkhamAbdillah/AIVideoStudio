"""a plan before production, whose steps are tasks

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("planning", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("tasks", sa.Column("plan_task_id", sa.Integer(), nullable=True))
    op.add_column("tasks", sa.Column("plan_step", sa.Integer(), nullable=True))
    op.add_column("tasks", sa.Column("plan_until", sa.Integer(), nullable=True))


def downgrade() -> None:
    for name in ("plan_until", "plan_step", "plan_task_id", "planning"):
        op.drop_column("tasks", name)
