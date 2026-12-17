"""A scriptable provider for tests.

Its real job is to **misbehave on demand**. The validation layer's whole
purpose is catching a provider that fabricates a figure, cites a chunk it was
never given, times out halfway, or returns something structurally invalid —
and none of those can be tested with a provider that only behaves.

So this one can be told to do each of them. The security tests drive it to
produce exactly the output a compromised or hallucinating LLM would, and
assert that nothing reaches the caller.

It is refused in production by `Settings._validate_production_safety`, for the
same reason the fake embedding provider is: a test fixture that fabricates
content must never be reachable by a real user.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable

from app.services.answers.base import (
    AnswerError,
    AnswerProvider,
    AnswerProviderUnavailableError,
    DraftAnswer,
    DraftClaim,
    Language,
)
from app.services.retrieval.evidence import Evidence

__all__ = ["MockAnswerProvider"]

DraftBuilder = Callable[[str, tuple[Evidence, ...], Language], DraftAnswer]


class MockAnswerProvider(AnswerProvider):
    """Returns scripted drafts, or fails in a scripted way."""

    name = "mock"

    def __init__(
        self,
        *,
        claims: tuple[DraftClaim, ...] | None = None,
        builder: DraftBuilder | None = None,
        raises: Exception | None = None,
        delay_seconds: float = 0.0,
        unanswered_aspects: tuple[str, ...] = (),
        model_name: str | None = "mock-model-v0",
        ready: bool = True,
    ) -> None:
        self._claims = claims
        self._builder = builder
        self._raises = raises
        self._delay_seconds = delay_seconds
        self._unanswered = unanswered_aspects
        self._model_name = model_name
        self._ready = ready
        self.call_count = 0
        self.last_question: str | None = None
        self.last_evidence: tuple[Evidence, ...] = ()

    @property
    def model_name(self) -> str | None:
        return self._model_name

    def is_ready(self) -> bool:
        return self._ready

    async def draft(
        self,
        question: str,
        evidence: tuple[Evidence, ...],
        *,
        language: Language,
    ) -> DraftAnswer:
        self.call_count += 1
        self.last_question = question
        self.last_evidence = evidence

        if self._delay_seconds:
            # Real sleep, so a timeout test exercises the actual timeout path
            # rather than a mocked clock that could hide an ordering bug.
            await asyncio.sleep(self._delay_seconds)

        if self._raises is not None:
            raise self._raises

        if self._builder is not None:
            return self._builder(question, evidence, language)

        claims = self._claims
        if claims is None:
            # Default behaviour: echo the first passage back as a claim citing
            # itself. Grounded and dull, which is what a "happy path" fixture
            # should be.
            claims = (
                (DraftClaim(text=evidence[0].content, chunk_ids=(evidence[0].chunk_id,)),)
                if evidence
                else ()
            )

        return DraftAnswer(
            claims=claims,
            language=language,
            provider=self.name,
            model_name=self._model_name,
            unanswered_aspects=self._unanswered,
        )


def fabricating_builder(fabricated_text: str) -> DraftBuilder:
    """A provider that invents a figure while citing real evidence.

    The single most important adversarial case: plausible wording, a genuine
    citation, and a number that is not in the cited document.
    """

    def _build(question: str, evidence: tuple[Evidence, ...], language: Language) -> DraftAnswer:
        chunk_ids = (evidence[0].chunk_id,) if evidence else (uuid.uuid4(),)
        return DraftAnswer(
            claims=(DraftClaim(text=fabricated_text, chunk_ids=chunk_ids),),
            language=language,
            provider="mock",
            model_name="mock-model-v0",
        )

    return _build


def uncited_builder(text: str) -> DraftBuilder:
    """A provider that states something with no citation at all."""

    def _build(question: str, evidence: tuple[Evidence, ...], language: Language) -> DraftAnswer:
        return DraftAnswer(
            claims=(DraftClaim(text=text, chunk_ids=()),),
            language=language,
            provider="mock",
            model_name="mock-model-v0",
        )

    return _build


def foreign_citation_builder(text: str) -> DraftBuilder:
    """A provider citing a chunk id that was never retrieved.

    Stands in for both a hallucinated identifier and an attempt to reference
    another tenant's content.
    """

    def _build(question: str, evidence: tuple[Evidence, ...], language: Language) -> DraftAnswer:
        return DraftAnswer(
            claims=(DraftClaim(text=text, chunk_ids=(uuid.uuid4(),)),),
            language=language,
            provider="mock",
            model_name="mock-model-v0",
        )

    return _build


def unavailable_provider() -> MockAnswerProvider:
    """A provider that cannot be reached."""
    return MockAnswerProvider(
        raises=AnswerProviderUnavailableError("the configured provider is unreachable"),
        ready=False,
    )


def failing_provider(message: str = "provider returned malformed output") -> MockAnswerProvider:
    """A provider whose output could not be parsed into drafts."""
    return MockAnswerProvider(raises=AnswerError(message))
