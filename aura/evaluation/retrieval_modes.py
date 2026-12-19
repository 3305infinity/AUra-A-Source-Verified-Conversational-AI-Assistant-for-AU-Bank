"""Hybrid against its two halves, on identical inputs.

`keyword` and `dense` are not alternative production paths — the service
always runs both and fuses them. They exist here because without them there is
no way to show that fusion earns its keep, and "we use hybrid retrieval" is an
architecture claim rather than a measurement until someone compares it to the
alternatives on the same questions.

This module is imported by both `scripts/evaluate_retrieval.py` and the
dataset runner so that the two reports cannot drift into measuring different
things under the same three names.
"""

from __future__ import annotations

import uuid

from app.services.retrieval.fusion import reciprocal_rank_fusion
from app.services.retrieval.service import RetrievalRequest, RetrievalService

__all__ = ["MODES", "ranked_keys"]

MODES = ("keyword", "dense", "hybrid")


async def ranked_keys(
    service: RetrievalService,
    query: str,
    owner_id: uuid.UUID,
    key_of: dict[uuid.UUID, str],
    *,
    mode: str,
    top_k: int,
) -> tuple[list[str], bool]:
    """Ranked chunk keys for one mode, and whether the pipeline abstained."""
    if mode == "hybrid":
        response = await service.retrieve(
            RetrievalRequest(query=query, top_k=top_k), owner_id=owner_id
        )
        keys = [key_of[item.chunk_id] for item in response.evidence if item.chunk_id in key_of]
        return keys, response.assessment.should_abstain

    if mode == "keyword":
        results = await service._keyword.search(query, owner_id, limit=top_k)
    elif mode == "dense":
        embedding = await service._dense.embed(query)
        results = await service._dense.search_with_embedding(embedding, owner_id, limit=top_k)
    else:
        raise ValueError(f"Unknown mode: {mode}")

    fused = reciprocal_rank_fusion(results, k=service._settings.retrieval_rrf_k, limit=top_k)
    keys = [key_of[c.chunk_id] for c in fused if c.chunk_id in key_of]
    # A single retriever has no assessment of its own; "found nothing" is the
    # only abstention signal available to it.
    return keys, not keys
