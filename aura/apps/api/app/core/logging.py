"""Structured logging with PII redaction.

Phase 0 SEC-10 found Cook_GPT logging the user identifier together with raw
query text (`app.py:103`) and the full retrieved-document content (`app.py:106`)
at DEBUG, with `logging.basicConfig(level=DEBUG)` applied globally — to the
application *and* every third-party library.

The policy here:

* Redaction happens in a structlog processor, so it applies to **every** event
  regardless of log level or call site. It is not something an individual
  `logger.info()` call can forget.
* Values are redacted by key (an allowlist of known-sensitive names) **and** by
  pattern (PAN, Aadhaar, card, account, JWT, email, phone) applied to free text.
* Tenant identifiers are hashed, never logged raw, so that operators can still
  correlate events for one user without the log becoming an identity dump.

Honest scope note — this is deliberately stated here and in
docs/security-model.md rather than being claimed as complete:

    These patterns catch the *formatted* Indian PII shapes they describe. They
    will not catch an account number split across a line break, a PAN embedded
    without word boundaries, or free-form personal narrative. Redaction is a
    second line of defence. The first is not logging the field at all, which is
    why document content and full query text are never passed to the logger.

`tests/unit/test_logging_redaction.py` covers every pattern below. Any pattern
added here must come with a test, or the claim in the docs becomes false.
"""

from __future__ import annotations

import hashlib
import logging
import re
import sys
from typing import Any

import structlog

# ---------------------------------------------------------------------------
# Keys whose values are replaced wholesale, regardless of content.
# ---------------------------------------------------------------------------
SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "auth",
        "token",
        "jwt",
        "id_token",
        "access_token",
        "refresh_token",
        "session_token",
        "api_key",
        "apikey",
        "secret",
        "client_secret",
        "password",
        "passwd",
        "pwd",
        "credential",
        "credentials",
        "cookie",
        "set-cookie",
        "private_key",
        "pan",
        "aadhaar",
        "aadhar",
        "account_number",
        "card_number",
        "cvv",
        "ifsc",
        # Content-bearing fields. These must never reach logs even unredacted.
        "content",
        "page_content",
        "text",
        "document_content",
        "chunk_content",
        "query",
        "query_text",
        "transcript",
        "prompt",
        # Answer generation. A generated answer quotes document content and a
        # question is user text that may name a person or an account, so
        # neither belongs in a log even when it looks harmless.
        "question",
        "answer",
        "answer_text",
        "claim",
        "claim_text",
        "completion",
        "evidence",
    }
)

REDACTED = "[REDACTED]"

# ---------------------------------------------------------------------------
# Patterns applied to free-text values.
#
# Ordering matters: JWT before the generic long-token rule, and Aadhaar before
# the generic digit-run rule, so the more specific label wins.
# ---------------------------------------------------------------------------
_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # JWT: three base64url segments. Checked first — it is unambiguous.
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\b"),
        "[REDACTED_JWT]",
    ),
    # Bearer header value.
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]+"), "Bearer [REDACTED]"),
    # Indian PAN: 5 letters, 4 digits, 1 letter.
    (re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"), "[REDACTED_PAN]"),
    # Aadhaar: 12 digits, optionally grouped 4-4-4. Must not start with 0 or 1.
    (re.compile(r"\b[2-9][0-9]{3}[\s-]?[0-9]{4}[\s-]?[0-9]{4}\b"), "[REDACTED_AADHAAR]"),
    # Payment cards: 13-19 digits, optionally grouped.
    (
        re.compile(r"\b(?:[0-9]{4}[\s-]?){3}[0-9]{1,7}\b"),
        "[REDACTED_CARD]",
    ),
    # Bank account numbers: bare runs of 9-18 digits.
    (re.compile(r"\b[0-9]{9,18}\b"), "[REDACTED_ACCOUNT]"),
    # IFSC: 4 letters, 0, 6 alphanumerics.
    (re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b"), "[REDACTED_IFSC]"),
    # Email.
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    # Indian mobile numbers, with or without +91.
    (re.compile(r"(?:\+91[\s-]?)?\b[6-9][0-9]{9}\b"), "[REDACTED_PHONE]"),
)

# Values longer than this are truncated before pattern matching, to bound the
# cost of regex work on an accidentally-large field.
_MAX_SCAN_CHARS = 2048


def redact_text(value: str) -> str:
    """Apply every redaction pattern to a free-text value."""
    if len(value) > _MAX_SCAN_CHARS:
        value = value[:_MAX_SCAN_CHARS] + "...[TRUNCATED]"
    for pattern, replacement in _PATTERNS:
        value = pattern.sub(replacement, value)
    return value


def hash_identity(value: str) -> str:
    """Stable, non-reversible identifier for correlating log events.

    Truncated to 16 hex characters — enough to correlate within a service,
    short enough to stay readable, and not reversible to the original subject.
    """
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return f"sha256:{digest[:16]}"


def _redact_value(key: str, value: Any) -> Any:
    """Redact one key/value pair, recursing into containers."""
    if key.lower() in SENSITIVE_KEYS:
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: _redact_value(str(k), v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_redact_value(key, item) for item in value]
    return value


def redaction_processor(
    _logger: Any, _method_name: str, event_dict: structlog.types.EventDict
) -> structlog.types.EventDict:
    """structlog processor enforcing the redaction policy on every event."""
    return {key: _redact_value(str(key), value) for key, value in event_dict.items()}


def configure_logging(level: str = "INFO", *, json_output: bool = True) -> None:
    """Configure structlog and the stdlib root logger.

    Unlike Cook_GPT's global `basicConfig(level=DEBUG)`, third-party loggers are
    pinned to WARNING. Turning AUra's own level up to DEBUG does not turn on
    verbose logging inside httpx, asyncpg or sqlalchemy — which is where request
    headers and connection strings would otherwise surface.
    """
    numeric_level = getattr(logging, level.upper(), logging.INFO)

    renderer: structlog.types.Processor = (
        structlog.processors.JSONRenderer()
        if json_output
        else structlog.dev.ConsoleRenderer(colors=False)
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            # Redaction runs last among transforms, so it sees everything that
            # earlier processors added, and runs before rendering.
            redaction_processor,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=True,
    )

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=numeric_level,
        force=True,
    )

    # Keep third-party libraries quiet. SEC-10: global DEBUG is how connection
    # strings and request headers end up in logs.
    for noisy in (
        "httpx",
        "httpcore",
        "asyncpg",
        "sqlalchemy.engine",
        "sqlalchemy.pool",
        "uvicorn.access",
        "multipart",
        "python_multipart",
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Return a bound structlog logger."""
    return structlog.get_logger(name)
