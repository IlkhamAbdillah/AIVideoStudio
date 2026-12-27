"""conversations without a project, and the tokens of each answer

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chat_messages", sa.Column("usage", sa.JSON(), nullable=True))
    op.add_column("chat_messages", sa.Column("cost_usd", sa.Float(), nullable=True))
    with op.batch_alter_table("chats") as table:
        table.alter_column("project_id", existing_type=sa.Integer(), nullable=True)
        table.add_column(sa.Column("session_cost", sa.Float(), nullable=True))


def downgrade() -> None:
    op.execute("DELETE FROM chat_messages WHERE chat_id IN (SELECT id FROM chats WHERE project_id IS NULL)")
    op.execute("DELETE FROM chats WHERE project_id IS NULL")
    with op.batch_alter_table("chats") as table:
        table.alter_column("project_id", existing_type=sa.Integer(), nullable=False)
        table.drop_column("session_cost")
    op.drop_column("chat_messages", "cost_usd")
    op.drop_column("chat_messages", "usage")
