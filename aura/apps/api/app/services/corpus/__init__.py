"""Corpus-level questions: what is indexed, and what can it actually answer?

Everything else in `services/` answers a *user's* question. This package
answers the product's questions about itself — how much authorised content is
indexed, whether the assistant is ready to be demonstrated, and which starter
questions the corpus can genuinely satisfy.
"""

from app.services.corpus.suggestions import (
    CorpusState,
    CorpusStatus,
    Suggestion,
    SuggestionService,
)

__all__ = [
    "CorpusState",
    "CorpusStatus",
    "Suggestion",
    "SuggestionService",
]
