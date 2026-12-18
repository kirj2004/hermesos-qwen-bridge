"""DB context — DI через app.state вместо глобальных переменных.

Решает race condition: глобальные _engine и _session_maker в app.py
могли быть перезаписаны при одновременных запросах.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .db import create_db, get_engine, get_session_maker

CRM_DATA_DIR = Path(__file__).resolve().parent / "data"
DB_PATH = CRM_DATA_DIR / "crm.db"


def get_session_factory(db_path: str | Path | None = None) -> async_sessionmaker[AsyncSession]:
    """Возвращает async_sessionmaker для БД."""
    path = db_path or os.getenv("CRM_DB_PATH", str(DB_PATH))
    engine = get_engine(path)
    return get_session_maker(engine)


async def init_db(app) -> None:
    """Привязывает session factory к app.state."""
    # Не перезаписывать, если фабрика уже установлена (тесты, повторный вызов)
    if hasattr(app.state, "db_session_factory") and app.state.db_session_factory is not None:
        return
    db_path = os.getenv("CRM_DB_PATH", str(DB_PATH))
    await create_db(db_path)
    app.state.db_session_factory = get_session_factory(db_path)


async def get_db(request: Request):
    """FastAPI dependency: выдаёт session из app.state."""
    async with request.app.state.db_session_factory() as session:
        yield session
