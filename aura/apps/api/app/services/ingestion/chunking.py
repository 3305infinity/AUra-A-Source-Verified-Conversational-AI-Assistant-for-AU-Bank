"""Deterministic, metadata-preserving chunking.

Two properties are non-negotiable and both are tested:

**Determinism.** The same input and configuration always produce byte-identical
chunks. No randomness, no dict iteration order, no time or UUID in the chunking
decision. Re-ingesting a document must not silently change its chunk boundaries,
or embeddings drift against stored vectors.

**Provenance preservation.** Page number, section title and media timestamps
flow from `TextSegment` onto every chunk derived from it. A chunk that cannot
say where it came from is not citable, and citation is the point of AUra's
evidence layer.

Segments are never merged across provenance boundaries. Two PDF pages do not
share a chunk even when both are short, because a chunk spanning pages 6 and 7
cannot honestly claim either number. That costs some chunk-count efficiency and
buys citation correctness.

The splitter is recursive-by-separator, the same family as Cook_GPT's
(Phase 0 found the parameters were genuinely tuned, and they carry forward), but
written explicitly here so the boundary rules are inspectable and testable
rather than inherited from a library's defaults.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.services.ingestion.base import ExtractionResult, TextSegment
from app.services.ingestion.normalization import (
    content_fingerprint,
    detect_script_language,
    normalize_text,
)

# Tried in order. Earlier separators are preferred, so a chunk breaks at a
# paragraph if it can, a sentence if it must, and mid-word only as a last resort.
DEFAULT_SEPARATORS: tuple[str, ...] = (
    "\n\n",  # paragraph
    "\n",  # line
    "। ",  # Devanagari danda — sentence end in Hindi
    ". ",  # sentence
    "! ",
    "? ",
    "; ",
    ", ",
    " ",  # word
    "",  # character (last resort)
)


@dataclass(frozen=True, slots=True)
class Chunk:
    """One chunk, with the provenance of the segment it came from."""

    index: int
    content: str
    page_number: int | None = None
    section_title: str | None = None
    start_time_seconds: float | None = None
    end_time_seconds: float | None = None
    extraction_method: str | None = None
    language: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def content_hash(self) -> str:
        """Stable hash of this chunk's text.

        Computed from the normalised form, so a chunk whose only difference is
        whitespace is recognised as unchanged and its vector is carried forward
        instead of being regenerated (Step 8 incremental reprocessing).
        """
        return content_fingerprint(self.content)


@dataclass(frozen=True, slots=True)
class ChunkingConfig:
    chunk_size: int = 1200
    chunk_overlap: int = 150
    min_chunk_chars: int = 50
    separators: tuple[str, ...] = DEFAULT_SEPARATORS

    def __post_init__(self) -> None:
        if self.chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        if self.chunk_overlap < 0:
            raise ValueError("chunk_overlap must not be negative")
        if self.chunk_overlap >= self.chunk_size:
            # Would make the window fail to advance.
            raise ValueError("chunk_overlap must be smaller than chunk_size")


def _split_recursive(text: str, config: ChunkingConfig) -> list[str]:
    """Split `text` into pieces of at most `chunk_size`, preferring clean breaks."""
    if len(text) <= config.chunk_size:
        return [text] if text else []

    for separator in config.separators:
        if separator == "":
            # Hard character split — only reached when no separator helps.
            return [text[i : i + config.chunk_size] for i in range(0, len(text), config.chunk_size)]

        if separator not in text:
            continue

        parts = text.split(separator)
        pieces: list[str] = []
        current = ""

        for part in parts:
            candidate = part if not current else current + separator + part
            if len(candidate) <= config.chunk_size:
                current = candidate
                continue

            if current:
                pieces.append(current)
            if len(part) > config.chunk_size:
                # This single part is still too long: recurse with the
                # remaining, finer separators.
                finer = ChunkingConfig(
                    chunk_size=config.chunk_size,
                    chunk_overlap=config.chunk_overlap,
                    min_chunk_chars=config.min_chunk_chars,
                    separators=config.separators[config.separators.index(separator) + 1 :],
                )
                pieces.extend(_split_recursive(part, finer))
                current = ""
            else:
                current = part

        if current:
            pieces.append(current)
        return [piece for piece in pieces if piece]

    return [text]


def _apply_overlap(pieces: list[str], config: ChunkingConfig) -> list[str]:
    """Prefix each piece with the tail of the previous one.

    Overlap preserves context across a boundary so a sentence split in two is
    still retrievable from either side.
    """
    if config.chunk_overlap == 0 or len(pieces) <= 1:
        return pieces

    out = [pieces[0]]
    for index in range(1, len(pieces)):
        previous = pieces[index - 1]
        tail = (
            _overlap_tail(previous, config.chunk_overlap)
            if len(previous) > config.chunk_overlap
            else previous
        )
        out.append(tail + pieces[index])
    return out


def _overlap_tail(previous: str, overlap: int) -> str:
    """The last `overlap` characters, advanced to the next word boundary.

    A plain `previous[-overlap:]` slice cuts wherever the character count
    lands, which is routinely inside a word. That fragment is then stored,
    embedded and — because the extractive provider quotes retrieved text —
    offered to the reader as a claim:

        "nk waives the annual maintenance charge for account holders aged 60"

    which is "Example Bank waives ..." with the first eight characters gone.
    It is cited, it is verbatim against the chunk, and it opens mid-word. A
    reader cannot tell whether the bank is named "nk" or whether something has
    been lost, and the sentence is unquotable either way.

    Advancing to the next whitespace costs at most one partial word of
    context and always starts the overlap at a real word. When the tail holds
    no whitespace at all — a single long token, a URL — the slice is returned
    unchanged rather than dropping the overlap entirely, because context
    matters more than tidiness and no word is being broken that was not
    already one unbroken token.
    """
    tail = previous[-overlap:]
    boundary = tail.find(" ")
    if boundary == -1:
        return tail
    # `boundary + 1` so the tail begins at the word, not at the space.
    return tail[boundary + 1 :]


def chunk_segment(segment: TextSegment, config: ChunkingConfig, start_index: int) -> list[Chunk]:
    """Chunk a single segment, carrying its provenance onto every piece."""
    # Normalise once, here, so chunk boundaries are computed on exactly the text
    # that gets stored and hashed. Normalising later would let a boundary fall
    # at an index that no longer exists in the stored string.
    text = normalize_text(segment.text)
    if not text:
        return []

    pieces = _apply_overlap(_split_recursive(text, config), config)

    # The extraction method belongs to the segment, so every piece of it shares
    # one value; computing it per piece would be identical work repeated.
    extraction_method = segment.metadata.get("extraction_method")
    if not isinstance(extraction_method, str):
        extraction_method = None

    chunks: list[Chunk] = []
    for offset, piece in enumerate(pieces):
        content = piece.strip()
        if not content:
            continue
        # Drop sub-minimum fragments, but never drop the only piece — a short
        # document must still produce one chunk.
        if len(content) < config.min_chunk_chars and len(pieces) > 1:
            continue

        chunks.append(
            Chunk(
                index=start_index + len(chunks),
                content=content,
                page_number=segment.page_number,
                section_title=segment.section_title,
                start_time_seconds=segment.start_time_seconds,
                end_time_seconds=segment.end_time_seconds,
                extraction_method=extraction_method,
                # Detected per chunk, not per document: a bilingual rate card
                # genuinely has Hindi chunks and English chunks, and a
                # document-level label would be wrong for half of them.
                language=detect_script_language(content),
                metadata={
                    **segment.metadata,
                    "piece_index": offset,
                    "piece_count": len(pieces),
                },
            )
        )
    return chunks


def chunk_extraction(result: ExtractionResult, config: ChunkingConfig | None = None) -> list[Chunk]:
    """Chunk a whole extraction result.

    Each segment is chunked independently so that provenance is never blurred
    across a page or timestamp boundary. Indices are contiguous across the
    document.
    """
    config = config or ChunkingConfig()
    chunks: list[Chunk] = []
    for segment in result.segments:
        chunks.extend(chunk_segment(segment, config, start_index=len(chunks)))
    return chunks
