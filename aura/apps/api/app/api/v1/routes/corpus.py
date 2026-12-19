"""Corpus status endpoint.

The welcome screen asks this before it renders anything. It is a `GET`
because the question carries no user text — the only input is the caller's
identity, and the answer is cacheable.

Tenancy is not a parameter, for the same reason it is not one on
`/retrieval/search`: the owner is `user.id` from the verified token. One
tenant can never see another's corpus status or be offered a starter question
derived from another tenant's documents.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.dependencies.auth import CurrentUser
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session
from app.schemas.corpus import CorpusStatusResponse, SuggestionRead
from app.services.corpus.suggestions import SuggestionService

logger = get_logger(__name__)
router = APIRouter(prefix="/corpus", tags=["corpus"])


@router.get(
    "/status",
    response_model=CorpusStatusResponse,
    summary="Corpus readiness and verified starter questions",
)
async def corpus_status(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> CorpusStatusResponse:
    """Report whether the assistant has authorised knowledge to answer from.

    Always 200. "Nothing is indexed" is a state the client must render, not
    an error — a 404 here would make an honest empty corpus indistinguishable
    from a missing endpoint, and the welcome screen would have no way to tell
    the user which it was.

    Every returned suggestion has already been put through hybrid retrieval
    and reached non-abstaining evidence. If verification could not run, the
    list is empty rather than unverified.
    """
    status = await SuggestionService(session, settings).status(user.id)

    return CorpusStatusResponse(
        state=status.state,
        authorised_documents=status.authorised_documents,
        authorised_chunks=status.authorised_chunks,
        provisional_documents=status.provisional_documents,
        provisional_chunks=status.provisional_chunks,
        last_indexed_at=status.last_indexed_at,
        approved_domains=list(status.approved_domains),
        suggestions=[
            SuggestionRead(
                text=item.text,
                label=item.label,
                source_title=item.source_title,
                source_url=item.source_url,
            )
            for item in status.suggestions
        ],
    )
