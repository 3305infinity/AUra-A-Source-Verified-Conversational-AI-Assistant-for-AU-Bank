"""Wire shapes for corpus status and starter questions.

`provisional_*` is on the wire on purpose. It would be easy to publish only
the authorised counts and let a thin corpus look like an empty one, but an
operator looking at a demo that says "awaiting authorised content" needs to
know whether the database is empty or holds three fixtures that do not
qualify. Those are different problems with different fixes.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from app.schemas.common import AuraModel
from app.services.corpus.suggestions import CorpusState


class SuggestionRead(AuraModel):
    """A starter question that has been verified against the corpus."""

    text: str = Field(description="Sent verbatim to the answer endpoint.")
    label: str = Field(description="Short chip label.")
    source_title: str | None = Field(
        default=None, description="Document the heading was derived from."
    )
    source_url: str | None = Field(
        default=None, description="Canonical URL of that document's source."
    )


class CorpusStatusResponse(AuraModel):
    """Whether the assistant has authorised knowledge, and what to offer."""

    state: CorpusState = Field(
        description=(
            "awaiting_content: nothing authorised is indexed. "
            "indexed_without_suggestions: authorised content exists but no "
            "derived question survived verification. ready: both."
        )
    )

    authorised_documents: int = Field(
        default=0,
        ge=0,
        description="Documents from an APPROVED source that still passes the allowlist.",
    )
    authorised_chunks: int = Field(default=0, ge=0)

    provisional_documents: int = Field(
        default=0,
        ge=0,
        description=(
            "Indexed but not demonstrable — test fixtures, and uploads with "
            "no source provenance. Never counted as knowledge."
        ),
    )
    provisional_chunks: int = Field(default=0, ge=0)

    last_indexed_at: datetime | None = Field(default=None, description="Newest authorised chunk.")
    approved_domains: list[str] = Field(
        default_factory=list,
        description="Domains on the approved-source allowlist. Empty means nothing is crawlable.",
    )

    suggestions: list[SuggestionRead] = Field(
        default_factory=list,
        description=(
            "Verified starter questions. Empty whenever they could not be "
            "verified — there is no hand-written fallback."
        ),
    )
