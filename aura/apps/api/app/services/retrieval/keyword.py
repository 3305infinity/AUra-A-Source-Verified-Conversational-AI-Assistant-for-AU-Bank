"""PostgreSQL full-text retrieval over chunks.

Ranking is `ts_rank_cd` — cover density — rather than plain `ts_rank`. The
difference matters for the questions this system answers: cover density
rewards a chunk where the query terms appear *close together*, so a passage
saying "the debit card annual fee is Rs 199" outranks a long page that
mentions "debit card" in a header and "fee" four paragraphs later. Plain
`ts_rank` treats those as equally good.

Query construction: OR, not AND
-------------------------------
The query is lexemised with `to_tsvector` and the resulting lexemes are joined
with `|`. Every one of PostgreSQL's ready-made parsers was tried first and
each is wrong for this workload:

* `to_tsquery` demands valid operator syntax and raises a database error on
  ordinary human input — `fees & ` or `card (annual` would be a 500, making
  the parser part of the attack surface as well as a usability problem.
* `plainto_tsquery` and `websearch_to_tsquery` both **AND** unquoted terms.
  Measured on the synthetic set, `websearch_to_tsquery` turns "What is the
  annual fee on a debit card?" into `'annual' & 'fee' & 'debit' & 'card'`,
  which demands all four in one chunk and drops Recall@5 for the keyword half
  to 0.22. Users ask questions, not keyword soup, and a conjunction over a
  nine-word question matches almost nothing.

So the lexemes are ORed and `ts_rank_cd` does the discriminating: a chunk
containing more of the terms, closer together, outranks one containing a
single term in passing. That is the right division of labour for a stage whose
job is to *propose* candidates — fusion and reranking supply the precision.

This is injection-safe: the query text is a bound parameter to `to_tsvector`,
never concatenated into SQL, and the lexemes PostgreSQL emits are its own
output. It is also malformed-input-safe: `to_tsvector` accepts any text, and a
query that lexemises to nothing (empty, punctuation, pure stopwords) yields
NULL through `nullif`, so `@@` matches no rows instead of raising.

The trade-off, stated plainly: quoted phrases and `-exclusion` are **not**
supported, because the websearch syntax that provides them also forces the
conjunction. On a large corpus an OR query can also match a high proportion of
rows, leaving `ts_rank_cd` to rank a wide set; see docs/retrieval.md for the
mitigations if that becomes a problem at scale.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Float, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import CorpusMode
from app.core.logging import get_logger
from app.db.models import Chunk
from app.services.retrieval.base import Candidate, RetrievalMethod
from app.services.retrieval.filters import join_visibility, visible_chunk_predicate

logger = get_logger(__name__)


class KeywordRetriever:
    """Ranked full-text search within one tenant."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        fts_config: str,
        corpus_mode: CorpusMode = CorpusMode.development,
    ) -> None:
        self._session = session
        self._corpus_mode = corpus_mode
        # Must match the configuration the generated column was built with.
        # A mismatch does not error — it silently matches nothing, because the
        # lexemes differ.
        self._fts_config = fts_config

    def _build_tsquery(self, text: str) -> ColumnElement[Any]:
        """Lexemise the query and OR the lexemes together.

        Evaluates to NULL when nothing survives lexemisation — punctuation
        only, or pure stopwords — so the `@@` comparison yields NULL and the
        row is filtered out. `to_tsquery('')` would raise instead.
        """
        lexemes = func.tsvector_to_array(func.to_tsvector(self._fts_config, text))
        ored = func.nullif(func.array_to_string(lexemes, " | "), "")
        return func.to_tsquery(self._fts_config, ored)

    async def search(self, query: str, owner_id: uuid.UUID, *, limit: int) -> list[Candidate]:
        """Return up to `limit` chunks, best first.

        An empty or whitespace-only query returns `[]` rather than raising.
        The caller decides whether that is an error; a retriever's honest
        answer to "find nothing in particular" is nothing.
        """
        text = query.strip()
        if not text:
            return []

        tsquery = self._build_tsquery(text)

        # `search_vector` is a deferred column, so it is named explicitly here
        # rather than loaded with the entity.
        rank = func.ts_rank_cd(Chunk.search_vector, tsquery).cast(Float)

        statement = (
            select(Chunk.id, Chunk.document_id, Chunk.owner_id, rank.label("score"))
            .where(Chunk.search_vector.op("@@")(tsquery))
            .order_by(
                rank.desc(),
                # Deterministic tie-breaking. ts_rank_cd produces exact ties
                # routinely — two chunks with the same terms at the same
                # density score identically — and an unordered tie makes the
                # whole pipeline non-reproducible, because fusion downstream
                # consumes rank position.
                Chunk.document_id.asc(),
                Chunk.chunk_index.asc(),
                Chunk.id.asc(),
            )
            .limit(limit)
        )
        statement = join_visibility(statement).where(
            visible_chunk_predicate(owner_id, self._corpus_mode)
        )

        rows = (await self._session.execute(statement)).all()

        logger.info("keyword_search_completed", results=len(rows), limit=limit)
        return [
            Candidate(
                chunk_id=row.id,
                document_id=row.document_id,
                owner_id=row.owner_id,
                method=RetrievalMethod.KEYWORD,
                rank=position,
                score=float(row.score),
            )
            for position, row in enumerate(rows, start=1)
        ]
