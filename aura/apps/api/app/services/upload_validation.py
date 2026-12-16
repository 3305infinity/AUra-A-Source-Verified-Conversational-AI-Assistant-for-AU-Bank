"""Upload validation: extension, declared MIME type and magic bytes.

Phase 0 SEC-04 found Cook_GPT validating by file extension alone, so
`evil.exe.pdf` was accepted and handed to pypdf, Poppler, ffmpeg and Tesseract —
large native parsers reached by an anonymous caller.

Three checks run here, and all three must agree:

1. **Extension** must be in the allowlist.
2. **Declared Content-Type** must be consistent with that extension. A client
   can lie, which is why it is not the last word.
3. **Magic bytes** of the stored file must match the expected family. This is
   the authoritative check, and it runs *after* the write, against bytes on
   disk, so what gets inspected is what is actually stored.

Order matters: 1 and 2 are cheap and reject before any write; 3 requires the
bytes and so costs a write that may be discarded.

Magic-byte detection is implemented from the signatures below rather than via
`libmagic`. The dependency is declared for future use, but a short explicit
table is auditable, has no native dependency, and covers exactly the formats on
the allowlist — which matters more here than breadth.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from pathlib import Path

from app.core.errors import UnsupportedMediaTypeError, ValidationError


class FileFamily(str, enum.Enum):
    PDF = "pdf"
    TEXT = "text"
    CSV = "csv"
    HTML = "html"
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"


@dataclass(frozen=True, slots=True)
class FileTypeSpec:
    family: FileFamily
    extensions: frozenset[str]
    mime_types: frozenset[str]


SUPPORTED_TYPES: tuple[FileTypeSpec, ...] = (
    FileTypeSpec(
        FileFamily.PDF,
        frozenset({".pdf"}),
        frozenset({"application/pdf", "application/x-pdf"}),
    ),
    FileTypeSpec(
        FileFamily.TEXT,
        frozenset({".txt", ".md"}),
        frozenset({"text/plain", "text/markdown"}),
    ),
    FileTypeSpec(
        FileFamily.CSV,
        frozenset({".csv"}),
        frozenset({"text/csv", "application/csv", "text/plain"}),
    ),
    FileTypeSpec(
        FileFamily.IMAGE,
        frozenset({".png", ".jpg", ".jpeg", ".webp", ".tiff", ".tif"}),
        frozenset({"image/png", "image/jpeg", "image/webp", "image/tiff"}),
    ),
    FileTypeSpec(
        FileFamily.AUDIO,
        frozenset({".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg"}),
        frozenset(
            {
                "audio/wav",
                "audio/x-wav",
                "audio/wave",
                "audio/mpeg",
                "audio/mp4",
                "audio/x-m4a",
                "audio/flac",
                "audio/x-flac",
                "audio/aac",
                "audio/ogg",
            }
        ),
    ),
    FileTypeSpec(
        FileFamily.VIDEO,
        frozenset({".mp4", ".mov", ".mkv", ".webm", ".avi"}),
        frozenset(
            {
                "video/mp4",
                "video/quicktime",
                "video/x-matroska",
                "video/webm",
                "video/x-msvideo",
                # A WebM or Matroska container may hold audio only, and a
                # browser recording one sends an audio/* type for it. The
                # extension still routes to VideoExtractor, which demuxes
                # whichever audio track is present.
                "audio/webm",
                "audio/x-matroska",
            }
        ),
    ),
)

#: Types accepted **only** on the administrator import route, never on the
#: ordinary upload endpoint.
#:
#: HTML is here rather than in `SUPPORTED_TYPES` because of where its bytes
#: come from. Crawled HTML has cleared the approved-source allowlist before it
#: reaches the extractor; supplied HTML has cleared an administrator and an
#: approved source. An arbitrary page uploaded by any authenticated user has
#: cleared nothing, and widening the general upload surface to accept one was
#: never the intent of supporting supplied HTML exports.
#:
#: Keeping the two lists separate is what stops that widening from happening by
#: accident: adding a format for the import workflow cannot silently grant it
#: to every user.
IMPORT_ONLY_TYPES: tuple[FileTypeSpec, ...] = (
    FileTypeSpec(
        FileFamily.HTML,
        frozenset({".html", ".htm"}),
        frozenset({"text/html", "application/xhtml+xml"}),
    ),
)

MEDIA_FAMILIES = frozenset({FileFamily.AUDIO, FileFamily.VIDEO})

_EXTENSION_INDEX: dict[str, FileTypeSpec] = {
    ext: spec for spec in SUPPORTED_TYPES for ext in spec.extensions
}

_IMPORT_EXTENSION_INDEX: dict[str, FileTypeSpec] = {
    **_EXTENSION_INDEX,
    **{ext: spec for spec in IMPORT_ONLY_TYPES for ext in spec.extensions},
}

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(_EXTENSION_INDEX)

#: Everything the import route accepts: the ordinary set plus the import-only
#: additions.
IMPORT_EXTENSIONS: frozenset[str] = frozenset(_IMPORT_EXTENSION_INDEX)


@dataclass(frozen=True, slots=True)
class ValidatedUpload:
    original_filename: str
    extension: str
    family: FileFamily
    declared_mime: str
    effective_mime: str
    max_bytes: int


def _safe_display_filename(raw: str) -> str:
    """Reduce a filename to something safe to store and echo back.

    This is NOT used to build a path — storage keys are generated (see
    `storage/local.py`). It only sanitises the string kept as metadata and
    shown in the UI. Directory components are discarded, control characters
    stripped, and the result length-capped.
    """
    if not raw or not raw.strip():
        raise ValidationError("A filename is required.")

    # Strip any directory component from either path convention.
    candidate = raw.replace("\\", "/").split("/")[-1].strip()
    # Remove control characters and NUL.
    candidate = "".join(ch for ch in candidate if ch.isprintable() and ch != "\x00")
    # A leading dot-dot or a bare dot is meaningless as a display name.
    candidate = candidate.lstrip(".") or "unnamed"

    if len(candidate) > 255:
        stem, _, suffix = candidate.rpartition(".")
        candidate = (stem[:200] + "." + suffix) if suffix else candidate[:255]
    return candidate


def validate_upload_metadata(
    filename: str,
    declared_mime: str | None,
    *,
    max_document_bytes: int,
    max_media_bytes: int,
    allow_import_only: bool = False,
) -> ValidatedUpload:
    """Validate name and declared type. Runs before any byte is written.

    `allow_import_only` additionally accepts `IMPORT_ONLY_TYPES`. It defaults
    to False so the ordinary upload surface cannot widen by omission: a caller
    has to ask for the larger set, and the only caller that does is the
    administrator import route.
    """
    safe_name = _safe_display_filename(filename)
    extension = Path(safe_name).suffix.lower()

    if not extension:
        raise UnsupportedMediaTypeError(
            "The file has no extension, so its type cannot be determined."
        )

    index = _IMPORT_EXTENSION_INDEX if allow_import_only else _EXTENSION_INDEX
    allowed = IMPORT_EXTENSIONS if allow_import_only else SUPPORTED_EXTENSIONS

    spec = index.get(extension)
    if spec is None:
        raise UnsupportedMediaTypeError(
            "Unsupported file type. Supported extensions: " + ", ".join(sorted(allowed))
        )

    declared = (declared_mime or "").split(";")[0].strip().lower()
    # `application/octet-stream` is what browsers send when they cannot tell.
    # Treated as "unknown" rather than "wrong"; the magic-byte check still runs.
    if declared and declared not in spec.mime_types and declared != "application/octet-stream":
        raise UnsupportedMediaTypeError(
            f"Declared content type '{declared}' does not match the "
            f"'{extension}' file extension."
        )

    max_bytes = max_media_bytes if spec.family in MEDIA_FAMILIES else max_document_bytes
    effective = declared if declared and declared in spec.mime_types else sorted(spec.mime_types)[0]

    return ValidatedUpload(
        original_filename=safe_name,
        extension=extension,
        family=spec.family,
        declared_mime=declared or "application/octet-stream",
        effective_mime=effective,
        max_bytes=max_bytes,
    )


# --------------------------------------------------------------------------- #
# Magic bytes
# --------------------------------------------------------------------------- #

# (offset, signature) pairs per family. A match on any pair is sufficient.
_SIGNATURES: dict[FileFamily, tuple[tuple[int, bytes], ...]] = {
    FileFamily.PDF: ((0, b"%PDF-"),),
    FileFamily.IMAGE: (
        (0, b"\x89PNG\r\n\x1a\n"),  # PNG
        (0, b"\xff\xd8\xff"),  # JPEG
        (0, b"RIFF"),  # WEBP (RIFF container; 'WEBP' at 8)
        (0, b"II*\x00"),  # TIFF little-endian
        (0, b"MM\x00*"),  # TIFF big-endian
    ),
    FileFamily.AUDIO: (
        (0, b"RIFF"),  # WAV
        (0, b"ID3"),  # MP3 with ID3 tag
        (0, b"\xff\xfb"),  # MP3 frame sync
        (0, b"\xff\xf3"),
        (0, b"\xff\xf2"),
        (0, b"fLaC"),  # FLAC
        (0, b"OggS"),  # OGG
        (4, b"ftyp"),  # M4A/AAC in an MP4 container
    ),
    FileFamily.VIDEO: (
        (4, b"ftyp"),  # MP4 / MOV
        (0, b"\x1a\x45\xdf\xa3"),  # Matroska / WebM
        (0, b"RIFF"),  # AVI
        (0, b"OggS"),
    ),
}

# TEXT, CSV and HTML have no signature — any byte sequence is legal. They are
# checked for decodability instead, in `validate_file_content`. HTML gets no
# `<` check: a legitimate export may open with a BOM, a doctype, whitespace or
# a comment, so the only honest test is "this is text, not a binary".
_TEXT_LIKE_FAMILIES = frozenset({FileFamily.TEXT, FileFamily.CSV, FileFamily.HTML})

_HEADER_BYTES = 16


def sniff_matches_family(header: bytes, family: FileFamily) -> bool:
    """True when `header` is consistent with `family`."""
    signatures = _SIGNATURES.get(family)
    if signatures is None:
        return True  # text-like families: nothing to match against
    return any(header[offset:].startswith(sig) for offset, sig in signatures)


def validate_file_content(path: Path, family: FileFamily) -> None:
    """Authoritative content check against the bytes on disk.

    Raises UnsupportedMediaTypeError when the content contradicts the claimed
    type. This is what stops `evil.exe.pdf`.
    """
    try:
        with path.open("rb") as handle:
            header = handle.read(_HEADER_BYTES)
    except OSError as exc:
        raise ValidationError("Stored file could not be read for validation.") from exc

    if not header:
        raise ValidationError("The uploaded file is empty.")

    if family in _TEXT_LIKE_FAMILIES:
        # No magic number exists. Reject binary content instead: a NUL byte in
        # the first block means this is not text.
        if b"\x00" in header:
            raise UnsupportedMediaTypeError("File content is binary but a text file was expected.")
        return

    if not sniff_matches_family(header, family):
        raise UnsupportedMediaTypeError(
            "File content does not match its extension or declared type."
        )
