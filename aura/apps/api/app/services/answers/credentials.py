"""Detecting and removing banking credentials a user should never have sent.

A customer-facing assistant will eventually be handed an OTP. Someone will
paste a card number to ask whether the annual fee applies to it, or type a
net-banking password into the wrong box. None of that is an attack; it is an
ordinary mistake with an expensive consequence, and the system's job is to
make the mistake harmless.

Three things happen when this module fires, and the order matters:

1. **The text is redacted before it is stored.** Not after, not on display.
   A conversation row is a durable record, and "never retain" has to mean the
   secret never reaches the table — a redaction applied at render time still
   leaves the OTP sitting in Postgres and in every backup of it.
2. **The turn is refused rather than answered.** A credential in a question
   almost always means the user believes they are talking to something that
   can act on their account. Answering the surrounding question normally would
   confirm that belief.
3. **Nothing is sent to a provider.** The refusal happens before retrieval and
   therefore before any hosted model sees the text.

Detection is keyword-anchored on purpose, with one exception. A bare run of
digits is not evidence of anything — "what is the fee on 100000 rupees" and a
PIN are both digits — so every rule but one requires a word like `otp`, `cvv`
or `password` next to the number. The exception is a 13-19 digit string that
passes the Luhn checksum, which is specific enough to stand alone: random
digit runs pass Luhn one time in ten, and amounts of that length are not
things people type.

The failure modes are opposite in cost and that asymmetry drives the tuning. A
false positive refuses one answerable question and tells the user why. A false
negative writes a live credential into the database. So the Luhn rule is the
only unanchored one, and the anchored rules are kept broad.

NOTE: `redact` never shortens or reflows text it does not replace, and never
logs what it removed. The removed value is the thing being protected; putting
it in a log line moves it rather than deleting it.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass

__all__ = [
    "REFUSAL_MESSAGE",
    "CredentialFinding",
    "CredentialKind",
    "find_credentials",
    "redact_credentials",
    "redact_for_external_provider",
]

#: What replaces a detected secret. Fixed width regardless of the original, so
#: the placeholder does not leak the length of what it replaced.
_PLACEHOLDER = "[redacted]"


class CredentialKind(str, enum.Enum):
    CARD_NUMBER = "card_number"
    CVV = "cvv"
    OTP = "otp"
    PIN = "pin"
    # S105 flags the literal as a hardcoded password. It is the name of a
    # category of secret, in the module whose job is to delete them.
    PASSWORD = "password"  # noqa: S105


@dataclass(frozen=True, slots=True)
class CredentialFinding:
    """That a credential was present, and of what kind.

    Deliberately does NOT carry the matched value. A finding travels into logs
    and into an API response; the secret must not travel with it.
    """

    kind: CredentialKind
    #: Character span in the original text, so a caller can redact without
    #: re-running detection.
    start: int
    end: int


# --------------------------------------------------------------------------- #
# Patterns
# --------------------------------------------------------------------------- #

#: 13-19 digits, optionally grouped by spaces or hyphens. Validated by Luhn
#: below; the pattern alone is far too broad to act on.
_CARD_CANDIDATE = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")

#: Keyword-anchored rules. Each captures the secret in group `value` so the
#: label itself survives redaction — "my otp is [redacted]" reads correctly and
#: tells the user what was removed, where blanking the whole match would not.
_ANCHORED: tuple[tuple[CredentialKind, re.Pattern[str]], ...] = (
    (
        CredentialKind.CVV,
        re.compile(
            r"\b(?:cvv|cvc|cvv2|card\s+verification(?:\s+(?:value|code))?)\b"
            # `(?:is...)?` is not optional decoration. Without it, `\W{0,12}`
            # cannot bridge "value is 4821" — " is " contains word characters —
            # so the most natural phrasing of the thing being detected was the
            # one phrasing that slipped through.
            r"\W{0,12}(?:is\W{0,4})?(?P<value>\d{3,4})\b",
            re.IGNORECASE,
        ),
    ),
    (
        CredentialKind.OTP,
        re.compile(
            r"\b(?:otp|o\.t\.p|one[\s-]*time[\s-]*(?:password|passcode|pin|code)"
            r"|verification\s+code|auth(?:entication)?\s+code)\b"
            r"\W{0,12}(?:is\W{0,4})?(?P<value>\d{4,8})\b",
            re.IGNORECASE,
        ),
    ),
    (
        CredentialKind.PIN,
        re.compile(
            # `code` is deliberately NOT a PIN keyword. In India a "PIN code"
            # is a six-digit POSTAL code, so "my pin code is 302001, which
            # branch is nearest" is an ordinary branch-locator question —
            # and including `code` here refused it outright. A six-digit UPI
            # PIN is genuinely ambiguous with a postal code on digits alone,
            # and the phrase "pin code" always resolves that ambiguity the
            # postal way.
            r"\b(?:(?:atm|upi|card|debit|credit|transaction|txn|mpin|m-pin)\s*pin"
            r"|pin\s*(?:number|no\.?)|mpin)\b"
            r"\W{0,12}(?:is\W{0,4})?(?P<value>\d{4,6})\b",
            re.IGNORECASE,
        ),
    ),
    # Bare "pin" needs an explicit assignment ("my pin is 1234"), because `pin`
    # also appears in "pin the document". `pin code is 302001` does not reach
    # this rule: `\W{0,4}` cannot span the word "code".
    (
        CredentialKind.PIN,
        re.compile(
            r"\bpin\b\W{0,4}(?:is|=|:)\W{0,4}(?P<value>\d{4,6})\b",
            re.IGNORECASE,
        ),
    ),
    (
        CredentialKind.PASSWORD,
        re.compile(
            r"\b(?:password|passcode|passphrase|login\s+credential"
            r"|net\s*banking\s+(?:password|credential))s?\b"
            r"\W{0,4}(?:is|=|:)\W{0,4}(?P<value>\S{3,64})",
            re.IGNORECASE,
        ),
    ),
)

REFUSAL_MESSAGE = (
    "This message appeared to contain a confidential credential such as an "
    "OTP, PIN, password, CVV or full card number, so it was not answered and "
    "the credential was removed before the message was saved. Never share "
    "these with anyone, including this assistant — AU Bank staff will not ask "
    "for them. If a credential was shared here, treat it as compromised and "
    "change it through AU Bank's official app, website or customer care. This "
    "assistant provides general information from published documents only and "
    "cannot access or act on any account."
)


def _luhn_ok(digits: str) -> bool:
    """The checksum every payment card number satisfies.

    Used to separate a card number from any other long run of digits. It is a
    filter, not proof: a reference number can satisfy Luhn by chance, and
    refusing one of those is the cheap direction of the error.
    """
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def find_credentials(text: str) -> tuple[CredentialFinding, ...]:
    """Locate credential-shaped values. Returns spans, never the values."""
    if not text or not text.strip():
        return ()

    findings: list[CredentialFinding] = []

    for match in _CARD_CANDIDATE.finditer(text):
        digits = re.sub(r"[ -]", "", match.group(0))
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            findings.append(
                CredentialFinding(CredentialKind.CARD_NUMBER, match.start(), match.end())
            )

    for kind, pattern in _ANCHORED:
        for match in pattern.finditer(text):
            start, end = match.span("value")
            # Skip a value already covered by a card-number span, so one secret
            # is not reported twice under two kinds.
            if any(f.start <= start and end <= f.end for f in findings):
                continue
            findings.append(CredentialFinding(kind, start, end))

    return tuple(sorted(findings, key=lambda f: f.start))


def redact_credentials(text: str) -> tuple[str, tuple[CredentialFinding, ...]]:
    """Replace every detected credential with a fixed placeholder.

    Returns the cleaned text and what was found. Overlapping spans are merged
    by taking the earliest start, so a value matched by two rules is replaced
    once rather than producing nested placeholders.
    """
    findings = find_credentials(text)
    if not findings:
        return text, ()

    pieces: list[str] = []
    cursor = 0
    for finding in findings:
        if finding.start < cursor:
            # Already inside a replaced span.
            continue
        pieces.append(text[cursor : finding.start])
        pieces.append(_PLACEHOLDER)
        cursor = finding.end
    pieces.append(text[cursor:])

    return "".join(pieces), findings


# --------------------------------------------------------------------------- #
# Identifiers that must not leave the deployment
# --------------------------------------------------------------------------- #
#
# Credentials above are *refused*: handing over an OTP means the user thinks
# they are talking to something that can act on their account, and answering
# the surrounding question would confirm that belief.
#
# Identity numbers are different. "My PAN is ABCDE1234F, what is the tax on FD
# interest?" is a legitimate, answerable question — the PAN contributes nothing
# to the answer, because AUra answers from published documents and cannot look
# anyone up. Refusing it would be unhelpful; sending it to AWS would be
# careless. So these are redacted on the way out and the question is answered.
#
# This closes a measured gap. `redact_text` in `core/logging.py` already
# catches PAN, Aadhaar, IFSC and the rest — but only on the way to a log. The
# question itself went to the provider verbatim, so the identifier was
# protected from the log file and not from the third party. Redaction has to
# happen before transmission, not merely before logging.
#
# **Deliberately narrower than the log rules.** `redact_text` also strips any
# bare 9-18 digit run, which is right for a log and wrong here: "what is the
# interest on 100000000 rupees" would lose its amount and the model would be
# asked a different question than the user typed. Only formats with enough
# structure to be unambiguous are matched, and the residual gap is recorded in
# docs/security-model.md rather than papered over.

_EXTERNAL_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    # A JWT or bearer token pasted into a question. Unambiguous.
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\b"),
        "[redacted-token]",
    ),
    # Indian PAN: five letters, four digits, one letter. No ordinary banking
    # word has this shape.
    (re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"), "[redacted-pan]"),
    # IFSC: four letters, a literal zero, six alphanumerics.
    (re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b"), "[redacted-ifsc]"),
    # Aadhaar: twelve digits, optionally grouped, never starting 0 or 1.
    # Twelve digits is far longer than any rupee amount a person types.
    (re.compile(r"\b[2-9][0-9]{3}[\s-]?[0-9]{4}[\s-]?[0-9]{4}\b"), "[redacted-aadhaar]"),
    # Email and Indian mobile: identifying, and never needed to answer a
    # question about a published product.
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[redacted-email]",
    ),
    (re.compile(r"(?:\+91[\s-]?)?\b[6-9][0-9]{9}\b"), "[redacted-phone]"),
    # UPI virtual payment address: handle@psp, where the handle is not a
    # domain. Matched after email so a real address wins.
    (
        re.compile(r"\b[A-Za-z0-9.\-_]{3,}@(?:upi|paytm|ybl|okaxis|oksbi|okhdfcbank)\b"),
        "[redacted-upi]",
    ),
)


def redact_for_external_provider(text: str) -> tuple[str, tuple[str, ...]]:
    """Strip identifying numbers before text crosses the deployment boundary.

    Returns the cleaned text and the *labels* of what was removed — never the
    values. The labels are what makes the redaction observable in a log or a
    metric without the log becoming the new leak.

    Applied to every provider, not only the hosted one. A local provider has no
    use for a PAN either, and a control that exists on one of two paths is not
    a control — the same reasoning that put the credential check in this
    service rather than in the route.
    """
    if not text:
        return text, ()

    removed: list[str] = []
    cleaned = text
    for pattern, placeholder in _EXTERNAL_REDACTIONS:
        cleaned, count = pattern.subn(placeholder, cleaned)
        if count:
            removed.append(placeholder.strip("[]"))
    return cleaned, tuple(removed)
