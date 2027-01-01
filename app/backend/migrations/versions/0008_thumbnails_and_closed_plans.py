"""a thumbnail for a project, and plans that the user closed

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("thumbnail_asset_id", sa.Integer(), nullable=True))
    op.add_column("tasks", sa.Column("plan_closed_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("tasks", "plan_closed_at")
    op.drop_column("projects", "thumbnail_asset_id")
