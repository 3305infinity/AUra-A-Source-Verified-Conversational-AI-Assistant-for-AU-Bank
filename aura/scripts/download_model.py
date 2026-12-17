"""Download the pinned BGE-M3 weights into the local Hugging Face cache.

    python scripts/download_model.py

This is a **separate, deliberate step**. The application never downloads weights
on its own: `AURA_EMBEDDING_ALLOW_DOWNLOAD` defaults to false and the provider
sets `HF_HUB_OFFLINE=1` before loading, so a 2.2 GB transfer can never be
triggered by an incoming request or by starting the API.

The revision is pinned. Downloading `main` would make the vectors in the
database silently incomparable with vectors generated later, and nothing would
report it — the dimension would still be 1024.

Nothing here contacts the network unless you run it.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Make `app` importable when run as a plain script from the repository root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from app.core.config import get_settings


def download_whisper(model: str, verify: bool) -> int:
    """Fetch a faster-whisper model into the local cache.

    Separate from the embedding download for the same reason it exists at all:
    the API must never pull hundreds of megabytes because a request arrived.
    `AURA_ASR_ALLOW_DOWNLOAD` defaults to false, so without this step a missing
    model is an error that names this script.
    """
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print(
            "faster-whisper is not installed. Install the ASR extra:\n"
            "    pip install -e '.[asr-local]'",
            file=sys.stderr,
        )
        return 2

    sizes = {
        "tiny": "~75 MB",
        "base": "~145 MB",
        "small": "~480 MB",
        "medium": "~1.5 GB",
        "large-v3": "~3.1 GB",
    }
    print(f"Downloading faster-whisper model '{model}' ({sizes.get(model, 'size varies')})")

    try:
        loaded = WhisperModel(model, device="cpu", compute_type="int8")
    except Exception as exc:
        print(f"Download or load failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(f"Model '{model}' is cached and loadable on CPU.")

    if verify:
        # Verifying with real audio needs a fixture this script cannot
        # fabricate, so the check is deliberately limited to "the model loads
        # and exposes a transcribe entry point" — stated plainly rather than
        # dressed up as an inference test.
        if not hasattr(loaded, "transcribe"):
            print("Loaded object has no transcribe method.", file=sys.stderr)
            return 1
        print("Verified: model loads and exposes transcribe().")
        print("Note: this does not transcribe audio. Run the asr_local tests for that.")
    return 0


def download_reranker(model: str, revision: str | None, verify: bool) -> int:
    """Fetch the cross-encoder reranker into the local cache.

    Same contract as the embedding download: `AURA_RERANKER_ALLOW_DOWNLOAD`
    defaults to false and `CrossEncoderReranker` sets `HF_HUB_OFFLINE` before
    constructing the model, so the weights can only arrive through this script.
    The reranker is optional — retrieval works without it, reporting
    `reranking.applied: false` — so a missing model is a configuration state,
    not a fault.
    """
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        print(
            "huggingface_hub is not installed. Install the embeddings extra:\n"
            "    pip install -e '.[embeddings-local]'",
            file=sys.stderr,
        )
        return 2

    print(f"Downloading reranker {model} @ {revision or 'main'}")
    print("This is roughly 2.3 GB and will take several minutes.")
    try:
        path = snapshot_download(repo_id=model, revision=revision)
    except Exception as exc:
        print(f"Download failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"Cached at: {path}")

    if verify:
        import asyncio
        import uuid

        from app.services.retrieval.rerank.cross_encoder import CrossEncoderReranker

        reranker = CrossEncoderReranker(
            model_name=model,
            model_revision=revision,
            device=get_settings().reranker_device,
            # Already cached by this point; no further network access.
            allow_download=False,
        )
        # Two passages where the ordering is not in doubt, so a wrong result
        # means the model is broken rather than the test being subtle.
        passages = [
            (uuid.uuid4(), "The annual card fee is 199 rupees."),
            (uuid.uuid4(), "Branches open at half past nine in the morning."),
        ]
        outcome = asyncio.run(reranker.rerank("What is the annual card fee?", passages))
        if not outcome.applied or not outcome.items:
            print("Reranker loaded but produced no scores.", file=sys.stderr)
            return 1
        print(f"Loaded OK. scored={len(outcome.items)} top_score={outcome.items[0].score:.4f}")
        if outcome.items[0].chunk_id != passages[0][0]:
            print(
                "WARNING: the fee passage did not rank first. The model loads, "
                "but check the revision.",
                file=sys.stderr,
            )
            return 1

    return 0


def main() -> int:
    settings = get_settings()

    parser = argparse.ArgumentParser(
        description="Download pinned model weights (embeddings by default)."
    )
    parser.add_argument("--model", default=settings.embedding_model_name)
    parser.add_argument("--revision", default=settings.embedding_model_revision)
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Load the model after download and assert its output dimension.",
    )
    parser.add_argument(
        "--whisper",
        action="store_true",
        help="Download a faster-whisper ASR model instead of the embedding model.",
    )
    parser.add_argument(
        "--whisper-model",
        default=settings.asr_local_model,
        help="Whisper model size: tiny, base, small, medium, large-v3.",
    )
    parser.add_argument(
        "--reranker",
        action="store_true",
        help="Download the cross-encoder reranker instead of the embedding model.",
    )
    parser.add_argument(
        "--reranker-model",
        default=settings.reranker_model_name,
        help="Reranker repo id, e.g. BAAI/bge-reranker-v2-m3.",
    )
    parser.add_argument(
        "--reranker-revision",
        default=settings.reranker_model_revision,
        help="Pinned reranker revision. Defaults to the configured value.",
    )
    args = parser.parse_args()

    if args.whisper:
        return download_whisper(args.whisper_model, args.verify)

    if args.reranker:
        return download_reranker(args.reranker_model, args.reranker_revision, args.verify)

    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        print(
            "huggingface_hub is not installed. Install the embeddings extra:\n"
            "    pip install -e '.[embeddings-local]'",
            file=sys.stderr,
        )
        return 2

    print(f"Downloading {args.model} @ {args.revision}")
    print("This is roughly 2.2 GB and will take several minutes.")
    path = snapshot_download(repo_id=args.model, revision=args.revision)
    print(f"Cached at: {path}")

    if args.verify:
        from app.services.embeddings.bge_m3 import BGEM3EmbeddingProvider

        provider = BGEM3EmbeddingProvider(
            model_name=args.model,
            model_revision=args.revision,
            dimension=settings.embedding_dimension,
            device=settings.embedding_device,
            normalize=settings.embedding_normalize,
            # Already in cache by this point; no further network access.
            allow_download=False,
        )
        result = provider.embed_documents(["AUra verification sentence."])
        print(f"Loaded OK. dimension={result.dimension} normalized={result.normalized}")
        if result.dimension != settings.embedding_dimension:
            print("DIMENSION MISMATCH", file=sys.stderr)
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
