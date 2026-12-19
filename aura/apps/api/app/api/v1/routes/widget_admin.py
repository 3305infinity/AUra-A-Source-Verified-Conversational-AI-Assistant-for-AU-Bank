"""Widget registration, for the tenant that owns the widget.

Tenant-scoped, not platform-admin. A customer manages their own embeds; there
is no cross-tenant widget list here, because there is no operational reason for
one and every cross-tenant read is a thing that has to be got right forever.

These routes use `CurrentUser`, so a widget session cannot reach them: the
default-deny in `dependencies/auth.py` refuses a widget identity, and in any
case a widget session holds no Clerk token. That is §5.5 — "a widget must not
be able to access internal admin APIs" — enforced by which dependency the
route asks for rather than by a check inside it.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.logging import get_logger
from app.db.models import Widget
from app.dependencies.auth import CurrentUser
from app.dependencies.db import get_db_session
from app.repositories.widgets import WidgetRepository
from app.schemas.widget import (
    WidgetAppearance,
    WidgetCreate,
    WidgetPage,
    WidgetRead,
    WidgetUpdate,
)

logger = get_logger(__name__)
router = APIRouter(prefix="/widgets", tags=["widgets"])


def _to_read(widget: Widget) -> WidgetRead:
    """Explicit projection. `owner_id` is deliberately not in `WidgetRead`."""
    return WidgetRead(
        id=widget.id,
        public_id=widget.public_id,
        name=widget.name,
        allowed_origins=list(widget.allowed_origins or []),
        appearance=WidgetAppearance.model_validate(widget.config or {}),
        revoked_at=widget.revoked_at,
        created_at=widget.created_at,
        updated_at=widget.updated_at,
    )


@router.post(
    "",
    response_model=WidgetRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register an embeddable widget",
)
async def create_widget(
    body: WidgetCreate,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> WidgetRead:
    """Create a widget and mint its public id.

    The id is generated server-side and is not settable from the request. A
    customer-chosen id would be guessable ("acme-bank"), and a guessable embed
    id is one a competitor can drop onto their own page to run up the owner's
    usage.
    """
    repo = WidgetRepository(session)
    widget = await repo.create(
        owner_id=user.id,
        name=body.name,
        allowed_origins=body.allowed_origins,
        config=body.appearance.model_dump(mode="json"),
    )
    await session.commit()
    logger.info("widget_created", widget_id=widget.public_id)
    return _to_read(widget)


@router.get("", response_model=WidgetPage, summary="List your widgets")
async def list_widgets(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> WidgetPage:
    repo = WidgetRepository(session)
    items = await repo.list_for_owner(user.id, limit=limit, offset=offset)
    total = await repo.count_for_owner(user.id)
    return WidgetPage(
        items=[_to_read(widget) for widget in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{widget_id}", response_model=WidgetRead, summary="Read one widget")
async def get_widget(
    widget_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> WidgetRead:
    repo = WidgetRepository(session)
    widget = await repo.get_for_owner(widget_id, user.id)
    if widget is None:
        # Another tenant's widget is indistinguishable from one that does not
        # exist, the same rule the rest of the API follows.
        raise NotFoundError("Widget not found.")
    return _to_read(widget)


@router.patch("/{widget_id}", response_model=WidgetRead, summary="Update a widget")
async def update_widget(
    widget_id: uuid.UUID,
    body: WidgetUpdate,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> WidgetRead:
    """Change presentation, origins, or revocation state.

    `public_id` is absent from `WidgetUpdate` and cannot be rotated here. A
    rotation would silently break every page already embedding the old id;
    the honest operation is to revoke and register a new one, which makes the
    breakage explicit and intentional.
    """
    repo = WidgetRepository(session)
    widget = await repo.get_for_owner(widget_id, user.id)
    if widget is None:
        raise NotFoundError("Widget not found.")

    if body.name is not None:
        widget.name = body.name
    if body.allowed_origins is not None:
        widget.allowed_origins = body.allowed_origins
    if body.appearance is not None:
        widget.config = body.appearance.model_dump(mode="json")

    if body.revoked is True:
        await repo.revoke(widget)
    elif body.revoked is False:
        await repo.restore(widget)

    await session.commit()
    await session.refresh(widget)
    logger.info("widget_updated", widget_id=widget.public_id, revoked=not widget.is_live)
    return _to_read(widget)


@router.delete(
    "/{widget_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke a widget",
)
async def revoke_widget(
    widget_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Revoke rather than delete.

    DELETE is the verb a customer reaches for, and revocation is what they
    actually want: the embed stops working everywhere immediately, including
    on pages they no longer control, and the row stays so that requests from
    those pages can be told apart from probes.
    """
    repo = WidgetRepository(session)
    widget = await repo.get_for_owner(widget_id, user.id)
    if widget is None:
        raise NotFoundError("Widget not found.")
    await repo.revoke(widget)
    await session.commit()
    logger.info("widget_revoked", widget_id=widget.public_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
