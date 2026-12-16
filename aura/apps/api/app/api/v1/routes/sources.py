"""Source endpoints.

Every handler takes `CurrentUser` and passes `user.id` to a repository method
that applies it as a WHERE predicate. No handler reads an owner from the
request. That is the Phase 0 SEC-03 fix, enforced at the query layer as Step 5
requires.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.db.models import ApprovalStatus
from app.dependencies.auth import CurrentUser
from app.dependencies.db import get_db_session
from app.repositories.sources import SourceRepository
from app.schemas.common import Page
from app.schemas.source import SourceCreate, SourceRead

logger = get_logger(__name__)
router = APIRouter(prefix="/sources", tags=["sources"])


@router.post(
    "",
    response_model=SourceRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a source",
)
async def create_source(
    payload: SourceCreate,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SourceRead:
    """Create a source owned by the authenticated user.

    Always created PENDING. A client cannot set `approval_status`; the schema
    has no such field and forbids extras.
    """
    repo = SourceRepository(session)

    if payload.canonical_url:
        existing = await repo.find_by_url(user.id, payload.canonical_url)
        if existing is not None:
            raise ConflictError(
                "A source with this URL is already registered.",
                log_context={"source_id": str(existing.id)},
            )

    source = await repo.create(
        owner_id=user.id,
        title=payload.title,
        source_type=payload.source_type,
        canonical_url=payload.canonical_url,
        approval_status=ApprovalStatus.PENDING,
    )
    await session.commit()
    logger.info("source_created", source_id=str(source.id))
    return SourceRead.model_validate(source)


@router.get("", response_model=Page[SourceRead], summary="List sources")
async def list_sources(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    approval_status: ApprovalStatus | None = None,
) -> Page[SourceRead]:
    """List the authenticated user's sources. Never another tenant's."""
    repo = SourceRepository(session)
    items = await repo.list_for_owner(
        user.id, limit=limit, offset=offset, approval_status=approval_status
    )
    total = await repo.count_for_owner(user.id, approval_status=approval_status)
    return Page[SourceRead](
        items=[SourceRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{source_id}", response_model=SourceRead, summary="Get a source")
async def get_source(
    source_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SourceRead:
    """Fetch one source.

    A source owned by another tenant produces the same 404 as one that does not
    exist — existence must not leak across tenants (Step 5).
    """
    repo = SourceRepository(session)
    source = await repo.get_for_owner(source_id, user.id)
    if source is None:
        raise NotFoundError("Source not found.")
    return SourceRead.model_validate(source)
