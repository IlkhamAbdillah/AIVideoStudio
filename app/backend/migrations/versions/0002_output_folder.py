"""where the copy of a finished video is in the output folder

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("video_outputs", sa.Column("exported_path", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("video_outputs", "exported_path")
