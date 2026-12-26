"""where a project is when it was moved out of the workspace

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("location", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "location")
