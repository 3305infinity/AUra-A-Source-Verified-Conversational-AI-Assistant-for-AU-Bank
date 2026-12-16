"""Database session dependency."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_sessionmaker


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """Yield a request-scoped session.

    Rolls back and closes on any exception. Routes commit explicitly at their
    own transaction boundary, so that a read-only handler never leaves an open
    transaction and a write handler controls exactly what is atomic.
    """
    factory = get_sessionmaker()
    session = factory()
    try:
        yield session
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()
