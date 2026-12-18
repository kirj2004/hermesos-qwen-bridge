"""Alembic environment for HermesOS CRM (crm.db).

Target metadata is the ORM contract: ``crm_app.db.Base.metadata``.

Database selection (same rule as the app, see crm_app/db_context.py):
  1. ``config.attributes["connection"]``, injected by tests (in-memory DB).
  2. ``CRM_DB_PATH`` env var, the path to the SQLite file.
  3. ``sqlalchemy.url`` from alembic.ini (default: crm_app/data/crm.db).
"""

import os
from logging.config import fileConfig

import sqlalchemy as sa
from alembic import context
from sqlalchemy import create_engine, event, pool

from crm_app.db import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

# Tables created by raw DDL at runtime, not by the ORM. They exist in prod,
# so autogenerate against prod would otherwise propose DROP TABLE for them.
# Owners: crm_app/sync.py::_SYNC_STATE_TABLE (CREATE TABLE IF NOT EXISTS).
RUNTIME_MANAGED_TABLES = frozenset({"sync_state"})

# Backup tables written by data-fix migrations (see the ad79e2a53946 docstring).
# They are kept on purpose and have no model.
BACKUP_TABLE_PREFIX = "drift_fix_backup_"


def include_object(obj, name, type_, reflected, compare_to):
    return not (
        type_ == "table" and (name in RUNTIME_MANAGED_TABLES or name.startswith(BACKUP_TABLE_PREFIX))
    )


def compare_type(context, inspected_column, metadata_column, inspected_type, metadata_type):
    """Treat declared-type names that SQLite stores identically as equal.

    SQLite keeps DATETIME and TIMESTAMP as the same values, and BOOLEAN as the
    same 0/1 integers as INTEGER. Reflection reports the name the DDL used, so
    these pairs would show as drift without a real storage difference.
    """
    if context.dialect.name != "sqlite":
        return None
    if isinstance(inspected_type, sa.DateTime) and isinstance(metadata_type, sa.DateTime):
        return False
    if isinstance(inspected_type, sa.Integer) and isinstance(metadata_type, sa.Boolean):
        return False
    return None


def _resolve_url() -> str:
    db_path = os.getenv("CRM_DB_PATH")
    if db_path:
        return f"sqlite:///{db_path}"
    return config.get_main_option("sqlalchemy.url")


def _fk_off_on_connect(dbapi_conn, _record) -> None:
    # Table rebuilds in migrations need FK enforcement off (DROP cascades).
    dbapi_conn.execute("PRAGMA foreign_keys=OFF")


def _configure(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=include_object,
        compare_type=compare_type,
        render_as_batch=True,  # SQLite cannot ALTER most things in place
    )


def run_migrations_offline() -> None:
    context.configure(
        url=_resolve_url(),
        target_metadata=target_metadata,
        include_object=include_object,
        compare_type=compare_type,
        render_as_batch=True,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    injected = config.attributes.get("connection")
    if injected is not None:
        injected.exec_driver_sql("PRAGMA foreign_keys=OFF")
        _configure(injected)
        with context.begin_transaction():
            context.run_migrations()
        return

    engine = create_engine(_resolve_url(), poolclass=pool.NullPool)
    event.listen(engine, "connect", _fk_off_on_connect)
    with engine.connect() as connection:
        _configure(connection)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
