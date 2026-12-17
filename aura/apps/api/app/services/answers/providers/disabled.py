"""The explicitly-disabled provider.

Returning no claims is a working configuration, not a fault. A deployment with
generation switched off still has a functioning retrieval API, and the right
response to "answer this" is a clear refusal plus the evidence, never a
fabricated paragraph.

This exists for the same reason `DisabledReranker` does: the dangerous
shortcut is for an unconfigured component to quietly produce *something*. A
provider that returns zero drafts cannot be mistaken for one that answered,
because the service maps zero verified claims onto
`INSUFFICIENT_EVIDENCE` and the response says generation is disabled.
"""

from __future__ import annotations

from app.services.answers.base import AnswerProvider, DraftAnswer, Language
from app.services.retrieval.evidence import Evidence

__all__ = ["DISABLED_MESSAGE", "DisabledAnswerProvider"]

DISABLED_MESSAGE = (
    "Answer generation is disabled (AURA_ANSWER_PROVIDER=disabled). The "
    "supporting evidence is returned so it can be read directly, but no "
    "answer was composed from it."
)


class DisabledAnswerProvider(AnswerProvider):
    """Produces nothing, and says so."""

    name = "disabled"

    def is_ready(self) -> bool:
        # True: being switched off is a valid state. A readiness probe must
        # not call a deployment unhealthy for running retrieval-only.
        return True

    async def draft(
        self,
        question: str,
        evidence: tuple[Evidence, ...],
        *,
        language: Language,
    ) -> DraftAnswer:
        return DraftAnswer(
            claims=(),
            language=language,
            provider=self.name,
            model_name=None,
        )
