"""Source request/response schemas.

Note what is absent from `SourceCreate`: there is no `owner_id` field. Ownership
is taken from the authenticated user and cannot be expressed by a client.
Combined with `extra="forbid"`, sending one is a 422 rather than something a
reader has to check is ignored downstream.

`approval_status` is also absent. A client cannot self-approve a source; it is
always created PENDING. Approval is an administrative action arriving in a
later phase.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import Field, field_validator

from app.db.models import ApprovalStatus, SourceType
from app.schemas.common import AuraModel


class SourceCreate(AuraModel):
    title: Annotated[str, Field(min_length=1, max_length=512)]
    source_type: SourceType = SourceType.OTHER
    canonical_url: Annotated[str | None, Field(max_length=2048)] = None

    @field_validator("title")
    @classmethod
    def _title_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be blank")
        return cleaned

    @field_validator("canonical_url")
    @classmethod
    def _validate_url(cls, value: str | None) -> str | None:
        """Restrict to http/https.

        Blocks `file://`, `javascript:` and similar. A source URL is rendered
        back to users and may later be fetched by an ingestion worker, so the
        scheme is constrained at the boundary rather than at every point of use.
        """
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        lowered = cleaned.lower()
        if not (lowered.startswith("http://") or lowered.startswith("https://")):
            raise ValueError("canonical_url must be an http(s) URL")
        return cleaned


class SourceRead(AuraModel):
    id: uuid.UUID
    title: str
    source_type: SourceType
    canonical_url: str | None
    approval_status: ApprovalStatus
    created_at: datetime
    updated_at: datetime
