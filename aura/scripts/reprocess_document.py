"""Re-run ingestion for documents that already exist.

Why this exists
---------------
Changing the embedding model invalidates every stored vector. The vectors are
keyed by `(content_hash, model_name, model_revision)`, so after a model change
nothing is reusable and the corpus has to be embedded again. There is no API
route for that: `POST /documents/{id}/retry` deliberately refuses a COMPLETED
document, because for a *user* a finished document being silently reprocessed
is a bug, not a feature. Re-embedding is an operator action, so it lives here.

This reuses the worker's own code path — `build_pipeline(...).process(...)`,
exactly what `JobRunner._do_document_ingest` calls. It is not a second
pipeline, and it inherits the pipeline's guarantees: existing chunks and
embeddings for the document are deleted before new ones are written, so
reprocessing cannot duplicate rows, and the document row itself is updated in
place rather than replaced.

Usage
-----
    python scripts/reprocess_document.py --document <uuid> --owner <uuid>
    python scripts/reprocess_document.py --all-for-owner <uuid> [--dry-run]

Run it with the same environment the worker uses: the provider that gets used
is whatever `AURA_EMBEDDING_PROVIDER` resolves to at the time.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

from sqlalchemy import select  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.db.models import Document  # noqa: E402
from app.db.session import dispose_engine, get_sessionmaker, init_engine  # noqa: E402
from app.services.ingestion.pipeline import build_pipeline  # noqa: E402


async def _documents_for_owner(session, owner_id: uuid.UUID) -> list[uuid.UUID]:
    rows = await session.execute(
        select(Document.id).where(Document.owner_id == owner_id).order_by(Document.created_at)
    )
    return [row[0] for row in rows.all()]


async def reprocess(
    document_ids: list[uuid.UUID], owner_id: uuid.UUID, *, dry_run: bool
) -> int:
    settings = Settings()
    print(f"embedding provider : {settings.embedding_provider}")
    print(f"embedding model    : {settings.embedding_model_name}")
    print(f"embedding revision : {settings.embedding_model_revision}")
    print(f"documents          : {len(document_ids)}")

    if settings.embedding_provider == "fake":
        print(
            "\nREFUSING: the provider is 'fake'. Reprocessing now would replace "
            "whatever is stored with deterministic nonsense vectors.\n"
            "Set AURA_EMBEDDING_PROVIDER=bge_m3 first."
        )
        return 1

    if dry_run:
        for document_id in document_ids:
            print(f"  would reprocess {document_id}")
        return 0

    failures = 0
    sessionmaker = get_sessionmaker()
    for document_id in document_ids:
        async with sessionmaker() as session:
            pipeline = build_pipeline(session, settings)
            outcome = await pipeline.process(document_id, owner_id)
            await session.commit()
        status = outcome.status.value
        print(
            f"  {document_id}  {status:10} chunks={outcome.chunks_created} "
            f"embedded={outcome.embeddings_created} reused={outcome.embeddings_reused}"
        )
        if status != "completed":
            failures += 1
            if outcome.message:
                print(f"      {outcome.message}")

    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--document", help="document UUID to reprocess")
    parser.add_argument("--owner", required=True, help="owner UUID (tenant isolation)")
    parser.add_argument(
        "--all-for-owner",
        action="store_true",
        help="reprocess every document belonging to --owner",
    )
    parser.add_argument("--dry-run", action="store_true", help="list targets, change nothing")
    args = parser.parse_args()

    if not args.document and not args.all_for_owner:
        parser.error("pass --document <uuid> or --all-for-owner")

    owner_id = uuid.UUID(args.owner)

    async def run() -> int:
        init_engine(Settings())
        try:
            if args.all_for_owner:
                async with get_sessionmaker()() as session:
                    ids = await _documents_for_owner(session, owner_id)
            else:
                ids = [uuid.UUID(args.document)]
            if not ids:
                print("no documents matched")
                return 0
            return await reprocess(ids, owner_id, dry_run=args.dry_run)
        finally:
            await dispose_engine()

    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main())
