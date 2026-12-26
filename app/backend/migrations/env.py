"""Alembic environment. The application passes its own connection; see avs/db.py."""

from alembic import context

from avs.models import Base, UTCDateTime


def render_item(kind, item, _):
    """Migrations must not depend on application code, which may change later."""
    return "sa.DateTime()" if kind == "type" and isinstance(item, UTCDateTime) else False


connection = context.config.attributes["connection"]
context.configure(connection=connection, target_metadata=Base.metadata, render_as_batch=True, render_item=render_item)
with context.begin_transaction():
    context.run_migrations()
