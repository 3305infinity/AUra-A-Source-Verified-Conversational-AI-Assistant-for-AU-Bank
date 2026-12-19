"""Widget registry access.

Two lookups with deliberately different shapes:

* `get_for_owner` is the operator's path and is always tenant-scoped.
* `get_by_public_id` is the anonymous path and is **not** tenant-scoped,
  because an anonymous caller has no tenant. It returns the row including its
  `owner_id`, and every caller must treat that owner id as "who this widget
  belongs to", never as "who is asking". Nothing in the request proves
  ownership (§5.10) and nothing here pretends otherwise.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Widget

#: 32 URL-safe characters from `token_urlsafe(24)`. Comfortably above the
#: database's 16-character floor, and random rather than sequential so one
#: valid id reveals nothing about any other.
_PUBLIC_ID_BYTES = 24


def new_public_id() -> str:
    return secrets.token_urlsafe(_PUBLIC_ID_BYTES)


class WidgetRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ---- anonymous path --------------------------------------------------- #

    async def get_by_public_id(self, public_id: str) -> Widget | None:
        """Look up a widget by its embed id, regardless of tenant.

        Returns revoked widgets too. The caller decides what a revoked widget
        means; hiding it here would make "revoked" and "never existed"
        indistinguishable to the code that needs to log the difference, even
        though they are deliberately indistinguishable to the client.
        """
        result = await self._session.execute(select(Widget).where(Widget.public_id == public_id))
        return result.scalar_one_or_none()

    # ---- operator path ---------------------------------------------------- #

    async def get_for_owner(self, widget_id: uuid.UUID, owner_id: uuid.UUID) -> Widget | None:
        result = await self._session.execute(
            select(Widget).where(Widget.id == widget_id, Widget.owner_id == owner_id)
        )
        return result.scalar_one_or_none()

    async def list_for_owner(self, owner_id: uuid.UUID, *, limit: int, offset: int) -> list[Widget]:
        result = await self._session.execute(
            select(Widget)
            .where(Widget.owner_id == owner_id)
            .order_by(Widget.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    async def count_for_owner(self, owner_id: uuid.UUID) -> int:
        result = await self._session.execute(
            select(func.count()).select_from(Widget).where(Widget.owner_id == owner_id)
        )
        return int(result.scalar_one())

    async def create(
        self,
        *,
        owner_id: uuid.UUID,
        name: str,
        allowed_origins: list[str],
        config: dict[str, object],
    ) -> Widget:
        widget = Widget(
            owner_id=owner_id,
            public_id=new_public_id(),
            name=name,
            allowed_origins=allowed_origins,
            config=config,
        )
        self._session.add(widget)
        await self._session.flush()
        await self._session.refresh(widget)
        return widget

    async def revoke(self, widget: Widget) -> Widget:
        if widget.revoked_at is None:
            widget.revoked_at = datetime.now(UTC)
            await self._session.flush()
            await self._session.refresh(widget)
        return widget

    async def restore(self, widget: Widget) -> Widget:
        if widget.revoked_at is not None:
            widget.revoked_at = None
            await self._session.flush()
            await self._session.refresh(widget)
        return widget
