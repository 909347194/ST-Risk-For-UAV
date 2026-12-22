"""Apply only the two additive fleet revisions on local development servers."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.engine import Connection


def upgrade_fleet(connection: Connection) -> bool:
    target = "35a7e0da82cc"
    pending = {"c7d2e4a91b58", "d63c2ac40d91"}
    context = MigrationContext.configure(connection)
    if context.get_current_revision() not in pending:
        return False

    # Concurrent reloads must not both advance alembic_version.
    connection.execute(text("SET LOCAL lock_timeout = '5s'"))
    connection.execute(text("SELECT pg_advisory_xact_lock(3507, 2201)"))
    if context.get_current_revision() not in pending:
        return False
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "alembic"))
    config.attributes["connection"] = connection
    command.upgrade(config, target)
    return True
