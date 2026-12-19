"""Writing a rupee figure the way it is written in India.

Python's `{:,}` groups in threes — `5,000,000` — which is the Western
convention. Indian financial writing groups the last three digits and then
in pairs: `50,00,000`, read as fifty lakh. A customer checking an instalment
against a bank statement is reading the second form, and a figure grouped the
other way is one they have to stop and count.

The demo made the mismatch visible in a single screenshot: the sentence said
`5,000,000.00` while the card beside it said `₹50,00,000.00`. Same number,
two conventions, one view.

## Strings, not arithmetic

`Decimal` is formatted to a string once and then regrouped by moving
characters. Nothing here converts to `float`, and nothing re-rounds: the
digits that come in are the digits that go out. That is the same rule the
frontend's `lib/money.ts` follows, for the same reason — an instalment is a
figure somebody may act on.
"""

from __future__ import annotations

import re
from decimal import Decimal

__all__ = ["indian_group", "rupees"]

_DECIMAL = re.compile(r"^(-?)(\d+)(\.\d+)?$")


def _group(digits: str) -> str:
    """Last three digits, then pairs."""
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    pairs = []
    while len(head) > 2:
        pairs.append(head[-2:])
        head = head[:-2]
    if head:
        pairs.append(head)
    return ",".join(reversed(pairs)) + "," + tail


def indian_group(value: Decimal | str) -> str:
    """Group a decimal in the Indian convention, preserving every digit.

    Anything that is not a plain decimal is returned unchanged. A value this
    cannot parse is one it has no business rewriting.
    """
    text = f"{value:f}" if isinstance(value, Decimal) else str(value).strip()
    match = _DECIMAL.match(text)
    if match is None:
        return text
    sign, whole, fraction = match.group(1), match.group(2), match.group(3) or ""
    return f"{sign}{_group(whole)}{fraction}"


def rupees(value: Decimal | str) -> str:
    """The same, with the rupee sign.

    Used only for figures already known to be rupees — a calculator's own
    inputs and outputs. Never applied to a number quoted out of a document:
    a source that wrote "199" may have meant something else, and stamping a
    currency on it would be AUra asserting what the document did not say.
    """
    grouped = indian_group(value)
    return f"₹{grouped}" if _DECIMAL.match(grouped.replace(",", "")) else grouped
