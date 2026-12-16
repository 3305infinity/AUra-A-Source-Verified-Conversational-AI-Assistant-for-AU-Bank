"""User repository."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models import User

logger = get_logger(__name__)


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_identity(self, issuer: str, subject: str) -> User | None:
        """Look up by the exact (issuer, subject) pair.

        The comparison is byte-exact. PostgreSQL's default collation makes
        `user_abc` and `USER_ABC` different values, which is what keeps the four
        Phase 0 SEC-02 collision cases distinct.
        """
        stmt = select(User).where(
            User.auth_issuer == issuer,
            User.auth_subject == subject,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        return await self._session.get(User, user_id)

    async def get_or_create(self, issuer: str, subject: str) -> User:
        """Return the existing user, or create one on first sight.

        Two requests for a brand-new identity can race here. Rather than lock,
        we let the unique constraint arbitrate: the loser catches
        IntegrityError, rolls back to a savepoint and re-reads. The constraint
        is the authority, so the outcome is correct under concurrency.
        """
        existing = await self.get_by_identity(issuer, subject)
        if existing is not None:
            return existing

        user = User(auth_issuer=issuer, auth_subject=subject)
        try:
            # Nested transaction (SAVEPOINT) so a conflict does not poison the
            # caller's outer transaction.
            async with self._session.begin_nested():
                self._session.add(user)
                await self._session.flush()
        except IntegrityError:
            logger.info("user_create_raced")
            raced = await self.get_by_identity(issuer, subject)
            if raced is None:
                # The violation was not the identity constraint — surface it.
                raise
            return raced

        logger.info("user_created", user_id=str(user.id))
        return user
