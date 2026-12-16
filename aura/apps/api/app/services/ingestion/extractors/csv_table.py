"""CSV extraction that keeps column names attached to every value.

The failure mode this avoids is specific and matters for banking content. A
rate card chunked as bare rows produces text like:

    Fixed Deposit, 12, 7.25

Retrieved in isolation, nobody — human or model — can tell whether 7.25 is a
rate, a tenure or a fee. So each row is rendered as explicit `header: value`
pairs:

    product: Fixed Deposit | tenure_months: 12 | rate_percent: 7.25

Rows are then grouped into blocks, and **every block repeats the header line**.
That costs some tokens and is worth it: a chunk boundary can never orphan rows
from their column names, which is precisely how a retrieval system ends up
confidently quoting the wrong number.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from app.core.logging import get_logger
from app.services.ingestion.base import (
    ExtractionResult,
    ExtractionStatus,
    ExtractionWarning,
    Extractor,
    TextSegment,
    WarningCode,
)
from app.services.ingestion.extractors.text import decode_bytes

logger = get_logger(__name__)

# Rows per block. Blocks are a pre-chunking unit; the chunker may split further.
_ROWS_PER_BLOCK = 25
# Guard against a pathological CSV exhausting memory.
_MAX_ROWS = 50_000
_MAX_FIELD_CHARS = 2000


class CSVExtractor(Extractor):
    extensions = frozenset({".csv"})

    def extract(self, path: Path, *, original_filename: str) -> ExtractionResult:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            return self._failed(original_filename, f"File could not be read: {type(exc).__name__}")

        if not raw:
            return self._empty(original_filename)

        text, encoding, lossy = decode_bytes(raw)
        warnings: list[ExtractionWarning] = []
        if lossy:
            warnings.append(
                ExtractionWarning(
                    WarningCode.ENCODING_FALLBACK,
                    "Character encoding could not be determined; some characters " "were replaced.",
                    detail={"encoding": encoding},
                )
            )

        # Sniff the delimiter — Indian financial exports are often
        # semicolon-separated. Fall back to comma when sniffing is inconclusive.
        sample = text[:8192]
        try:
            dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(
                sample, delimiters=",;\t|"
            )
        except csv.Error:
            dialect = csv.excel

        reader = csv.reader(io.StringIO(text), dialect)

        try:
            header = next(reader)
        except StopIteration:
            return self._empty(original_filename, tuple(warnings))
        except csv.Error as exc:
            return self._failed(original_filename, f"CSV could not be parsed: {exc}")

        headers = [(col.strip() or f"column_{i + 1}") for i, col in enumerate(header)]
        header_line = "Columns: " + " | ".join(headers)

        rendered_rows: list[str] = []
        malformed = 0
        truncated = False

        for row_number, row in enumerate(reader, start=2):
            if len(rendered_rows) >= _MAX_ROWS:
                truncated = True
                break
            if not any(cell.strip() for cell in row):
                continue

            if len(row) != len(headers):
                # Keep the row — a short or long row still carries information —
                # but record that the file is irregular.
                malformed += 1

            pairs: list[str] = []
            for index, value in enumerate(row):
                cleaned = value.strip()
                if not cleaned:
                    continue
                if len(cleaned) > _MAX_FIELD_CHARS:
                    cleaned = cleaned[:_MAX_FIELD_CHARS] + "..."
                name = headers[index] if index < len(headers) else f"column_{index + 1}"
                pairs.append(f"{name}: {cleaned}")

            if pairs:
                rendered_rows.append(f"Row {row_number}: " + " | ".join(pairs))

        if malformed:
            warnings.append(
                ExtractionWarning(
                    WarningCode.MALFORMED_ROW,
                    f"{malformed} row(s) had a different column count than the header.",
                    detail={"malformed_rows": malformed},
                )
            )
        if truncated:
            warnings.append(
                ExtractionWarning(
                    WarningCode.TRUNCATED,
                    f"Only the first {_MAX_ROWS} rows were indexed.",
                    detail={"max_rows": _MAX_ROWS},
                )
            )

        if not rendered_rows:
            return self._empty(original_filename, tuple(warnings))

        segments: list[TextSegment] = []
        for block_index, start in enumerate(range(0, len(rendered_rows), _ROWS_PER_BLOCK)):
            block = rendered_rows[start : start + _ROWS_PER_BLOCK]
            # Header repeated per block — see module docstring.
            body = header_line + "\n" + "\n".join(block)
            segments.append(
                TextSegment(
                    text=body,
                    section_title=f"Rows {start + 2}-{start + len(block) + 1}",
                    metadata={
                        "extraction_method": "csv",
                        "block_index": block_index,
                        "row_count": len(block),
                        "columns": headers,
                    },
                )
            )

        logger.info("csv_extracted", rows=len(rendered_rows), blocks=len(segments))
        return ExtractionResult(
            status=ExtractionStatus.COMPLETED,
            source_filename=original_filename,
            segments=tuple(segments),
            warnings=tuple(warnings),
            metadata={
                "row_count": len(rendered_rows),
                "column_count": len(headers),
                "columns": headers,
                "encoding": encoding,
            },
        )
