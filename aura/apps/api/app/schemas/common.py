"""Shared schema types."""

from __future__ import annotations

from typing import Annotated, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class AuraModel(BaseModel):
    """Base model.

    `extra="forbid"` is deliberate and load-bearing: a request carrying an
    unexpected field is rejected rather than silently ignored. That is what
    makes "the client cannot supply owner_id" a guarantee rather than a
    convention — an attempt to send `owner_id` produces a 422, instead of
    passing through unnoticed and leaving a reader unsure whether it mattered.
    """

    model_config = ConfigDict(extra="forbid", from_attributes=True)


class PaginationParams(AuraModel):
    limit: Annotated[int, Field(ge=1, le=100)] = 50
    offset: Annotated[int, Field(ge=0, le=100_000)] = 0


class Page(AuraModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class ErrorDetail(AuraModel):
    code: str
    message: str
    correlation_id: str
    details: dict[str, object] | None = None


class ErrorResponse(AuraModel):
    """The single error envelope. Documented in the OpenAPI schema."""

    error: ErrorDetail
