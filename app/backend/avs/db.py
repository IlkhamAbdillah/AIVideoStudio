"""SQLite access, migrations and backups."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

log = logging.getLogger("avs.db")
KEEP_BACKUPS = 10
MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def _engine(path: Path, begin: str):
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False, "timeout": 30})

    @event.listens_for(engine, "connect")
    def _connect(connection, _):
        connection.isolation_level = None  # SQLAlchemy's "begin" event below controls transactions
        for pragma in ("journal_mode=WAL", "foreign_keys=ON", "synchronous=NORMAL"):
            connection.execute(f"PRAGMA {pragma}")

    @event.listens_for(engine, "begin")
    def _begin(connection):
        connection.exec_driver_sql(begin)

    return engine


class Database:
    def __init__(self, folder: Path) -> None:
        self.path = folder / "studio.db"
        self.backups = folder / "backups"
        self._read = _engine(self.path, "BEGIN")
        # Taking the write lock up front avoids failed upgrades from read to write.
        self._write = _engine(self.path, "BEGIN IMMEDIATE")
        self._reader = sessionmaker(self._read, expire_on_commit=False)
        self._writer = sessionmaker(self._write, expire_on_commit=False)

    @contextmanager
    def read(self) -> Iterator[Session]:
        with self._reader() as session:
            yield session

    @contextmanager
    def write(self) -> Iterator[Session]:
        """Commits on success. Never do slow work inside: it blocks every other writer."""
        with self._writer() as session, session.begin():
            yield session

    def _alembic(self) -> AlembicConfig:
        config = AlembicConfig()
        config.set_main_option("script_location", str(MIGRATIONS))
        return config

    def migrate(self) -> None:
        config = self._alembic()
        with self._read.connect() as connection:
            current = MigrationContext.configure(connection).get_current_revision()
        head = ScriptDirectory.from_config(config).get_current_head()
        if current == head:
            return
        if current is not None:
            self.backup("before-migration")
        with self._write.connect() as connection:
            # SQLite changes a column by building the table again. Dropping the old table must not count as deleting its
            # rows. The setting only takes effect outside a transaction, so it goes to the driver before one begins.
            driver = connection.connection.driver_connection
            driver.execute("PRAGMA foreign_keys=OFF")
            try:
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
                if broken := connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall():
                    raise RuntimeError(f"the migration would leave {len(broken)} rows without their parent")
                connection.commit()
            finally:
                connection.rollback()
                driver.execute("PRAGMA foreign_keys=ON")
        log.info("database migrated from %s to %s", current, head)

    def revision(self) -> str | None:
        with self._read.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()

    def check(self) -> str:
        with self._read.connect() as connection:
            return connection.execute(text("PRAGMA quick_check")).scalar_one()

    def backup(self, reason: str = "manual") -> Path:
        self.backups.mkdir(parents=True, exist_ok=True)
        target = self.backups / f"studio-{datetime.now(UTC):%Y%m%d-%H%M%S-%f}-{reason}.db"
        source, copy = sqlite3.connect(self.path), sqlite3.connect(target)
        try:
            source.backup(copy)
        finally:
            source.close()
            copy.close()
        target.chmod(0o600)
        for old in sorted(self.backups.glob("studio-*.db"))[:-KEEP_BACKUPS]:
            old.unlink(missing_ok=True)
        return target

    def last_backup(self) -> datetime | None:
        files = sorted(self.backups.glob("studio-*.db"))
        return datetime.fromtimestamp(files[-1].stat().st_mtime, UTC) if files else None

    def dispose(self) -> None:
        self._read.dispose()
        self._write.dispose()
