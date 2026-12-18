"""add tenant_id columns

Revision ID: 4ed7ceee8ad7
Revises: b7c1d4e6f8a2
Create Date: 2026-10-21 12:54:59.398758

"""
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '4ed7ceee8ad7'
down_revision: str | Sequence[str] | None = 'b7c1d4e6f8a2'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Таблицы, которым добавляется tenant_id (multi-tenancy, RLS).
_TENANT_TABLES = (
    'agent_recommendations',
    'marketplace_orders',
    'products',
    'ai_usage_daily',
)


def _has_column(conn: Any, table: str, name: str) -> bool:
    """Колонка уже есть (например, добавлена через crm_app/db.py::_run_migrations)."""
    rows = conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
    return any(row[1] == name for row in rows)


def _has_index(conn: Any, table: str, name: str) -> bool:
    """Индекс уже есть — иначе create_index упадёт на duplicate index name."""
    rows = conn.exec_driver_sql(f"PRAGMA index_list({table})").fetchall()
    return any(row[1] == name for row in rows)


def _has_table(conn: Any, name: str) -> bool:
    """Таблица уже есть — иначе create_table упадёт на table already exists."""
    rows = conn.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchall()
    return bool(rows)


def upgrade() -> None:
    """Add tenant_id columns (multi-tenancy, RLS) + outbox_events table.

    Идемпотентно: prod crm.db уже содержит часть этих объектов (схема добавлена
    через crm_app/db.py::_run_migrations при старте приложения), а alembic_version
    остался на b7c1d4e6f8a2. Без guard'ов `alembic upgrade head` падал с
    "duplicate column name: tenant_id" / "table outbox_events already exists".
    """
    conn = op.get_bind()

    # ── tenant_id: 4 tables. NULL for old rows (backwards compat). ──────────

    for table in _TENANT_TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            if not _has_column(conn, table, 'tenant_id'):
                batch_op.add_column(sa.Column('tenant_id', sa.String(length=36), nullable=True))
            index_name = f'ix_{table}_tenant_id'
            if not _has_index(conn, table, index_name):
                batch_op.create_index(batch_op.f(index_name), ['tenant_id'], unique=False)

    # ── outbox_events (Transactional Outbox, v1.3 prep) ──────────────────────

    if not _has_table(conn, 'outbox_events'):
        op.create_table(
            'outbox_events',
            sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
            sa.Column('event_type', sa.String(length=64), nullable=False),
            sa.Column('payload', sa.JSON(), nullable=False),
            sa.Column('status', sa.String(length=16), nullable=False),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('published_at', sa.DateTime(), nullable=True),
            sa.CheckConstraint("status IN ('pending','published','failed')", name="chk_outbox_event_status"),
        )
        op.create_index(op.f('ix_outbox_events_event_type'), 'outbox_events', ['event_type'], unique=False)
        op.create_index('idx_outbox_status_created', 'outbox_events', ['status', 'created_at'], unique=False)


def downgrade() -> None:
    """Drop outbox_events + tenant_id columns."""
    conn = op.get_bind()

    if _has_table(conn, 'outbox_events'):
        if _has_index(conn, 'outbox_events', 'idx_outbox_status_created'):
            op.drop_index('idx_outbox_status_created', table_name='outbox_events')
        if _has_index(conn, 'outbox_events', op.f('ix_outbox_events_event_type')):
            op.drop_index(op.f('ix_outbox_events_event_type'), table_name='outbox_events')
        op.drop_table('outbox_events')

    for table in reversed(_TENANT_TABLES):
        with op.batch_alter_table(table, schema=None) as batch_op:
            index_name = f'ix_{table}_tenant_id'
            if _has_index(conn, table, index_name):
                batch_op.drop_index(batch_op.f(index_name))
            if _has_column(conn, table, 'tenant_id'):
                batch_op.drop_column('tenant_id')
