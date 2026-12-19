"""Standing in for a provider that is unavailable — only when asked to.

A fallback is a liability dressed as a convenience. The failure it invites is
specific: an operator configures a hosted model, the model's credentials
expire at 3am, every answer quietly starts coming from somewhere else, and the
dashboards stay green because requests still return 200. Nobody finds out
until someone compares two answers to the same question.

So this wrapper exists, and three things constrain it.

**It is off by default.** `answer_fallback_provider` is empty unless an
operator sets it. With no fallback configured this class is never constructed,
and a provider failure surfaces as `GENERATION_FAILED` with the evidence
attached — which is a true statement about what happened.

**The substitute cannot generate.** `Settings` restricts the setting to
`extractive` or `disabled`. Both are incapable of emitting a token that is not
already in an approved document, so falling back can only ever make the answer
more conservative, never less grounded. One hosted model can never stand in
for another: that would silently change which third party received the bank's
documents, and the request's rule against falling back to an ungrounded model
response is exactly this case.

**It is loud.** Every substitution logs at warning level with the reason, and
the resulting `DraftAnswer` carries the *substitute's* name — so the answer
that reaches the client says `extractive`, not `bedrock`. A caller rendering
the provider name sees what actually produced the text.

Only unavailability triggers it. A malformed response, a parse failure or a
timeout is a fault in a working provider and stays a fault; silently rerouting
those would hide a model that has started returning garbage, which is the
failure most worth noticing.
"""

from __future__ import annotations

from app.core.logging import get_logger
from app.services.answers.base import (
    AnswerProvider,
    AnswerProviderUnavailableError,
    DraftAnswer,
    Language,
)
from app.services.retrieval.evidence import Evidence

logger = get_logger(__name__)

__all__ = ["FallbackAnswerProvider"]


class FallbackAnswerProvider(AnswerProvider):
    """Tries `primary`, and on unavailability only, tries `substitute`."""

    def __init__(self, primary: AnswerProvider, substitute: AnswerProvider) -> None:
        self._primary = primary
        self._substitute = substitute
        # The composite reports the primary's name, because that is what the
        # operator configured. A *drafted answer* still reports whichever
        # provider produced it — the two are different questions and the
        # second one is the one a reader cares about.
        self.name = primary.name

    @property
    def model_name(self) -> str | None:
        return self._primary.model_name

    def is_ready(self) -> bool:
        """Ready if either can run. The substitute is a real capability, not
        a placeholder, so a configured fallback genuinely makes the service
        able to answer when the primary cannot."""
        return self._primary.is_ready() or self._substitute.is_ready()

    async def draft(
        self,
        question: str,
        evidence: tuple[Evidence, ...],
        *,
        language: Language,
    ) -> DraftAnswer:
        try:
            return await self._primary.draft(question, evidence, language=language)
        except AnswerProviderUnavailableError as exc:
            logger.warning(
                "answer_provider_fallback",
                primary=self._primary.name,
                substitute=self._substitute.name,
                reason=type(exc).__name__,
                # The exception text can name a model id or an AWS error code;
                # the type is enough to say which class of fault occurred.
            )
            return await self._substitute.draft(question, evidence, language=language)
