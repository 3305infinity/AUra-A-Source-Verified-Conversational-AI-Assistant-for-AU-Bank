"""Credential detection and redaction.

The failure these protect against is a live OTP or card number written into
`conversation_messages` and then into every backup of it. Detection is
keyword-anchored precisely so that ordinary banking questions full of numbers
survive, so the false-positive cases below matter as much as the detections.
"""

from __future__ import annotations

import pytest

from app.services.answers.credentials import (
    CredentialKind,
    find_credentials,
    redact_credentials,
)


class TestDetection:
    @pytest.mark.parametrize(
        ("text", "kind"),
        [
            ("my otp is 448190", CredentialKind.OTP),
            ("OTP: 123456", CredentialKind.OTP),
            ("the one time password is 90210", CredentialKind.OTP),
            ("cvv 834", CredentialKind.CVV),
            ("my card verification value is 4821", CredentialKind.CVV),
            ("atm pin 4417", CredentialKind.PIN),
            ("my upi pin is 220199", CredentialKind.PIN),
            ("pin is 1234", CredentialKind.PIN),
            ("my password is hunter2secret", CredentialKind.PASSWORD),
            ("net banking password: Aa1!xyzq", CredentialKind.PASSWORD),
        ],
    )
    def test_anchored_credentials_are_found(self, text: str, kind: CredentialKind) -> None:
        findings = find_credentials(text)
        assert [f.kind for f in findings] == [kind]

    def test_a_luhn_valid_card_number_is_found_without_any_keyword(self) -> None:
        # 4111 1111 1111 1111 is the canonical Visa test number and satisfies
        # Luhn. No "card" keyword appears anywhere in the sentence.
        findings = find_credentials("is the annual fee waived for 4111111111111111")
        assert [f.kind for f in findings] == [CredentialKind.CARD_NUMBER]

    def test_a_spaced_card_number_is_found(self) -> None:
        findings = find_credentials("my number is 4111 1111 1111 1111 ok")
        assert [f.kind for f in findings] == [CredentialKind.CARD_NUMBER]


class TestFalsePositives:
    """Questions AUra must still answer.

    Each of these contains digits of a length that a naive rule would flag.
    Refusing them would make the assistant useless for its actual job.
    """

    @pytest.mark.parametrize(
        "question",
        [
            "what is the processing fee on a personal loan of 500000 rupees",
            "what is the interest rate for a 24 month fixed deposit",
            "my pin code is 302001, which branch is nearest",
            "is there a charge above 100000 per transaction",
            "what documents are needed for a 1500000 home loan",
            "what is the minimum balance of 5000 for a savings account",
        ],
    )
    def test_ordinary_banking_questions_are_not_flagged(self, question: str) -> None:
        assert find_credentials(question) == ()

    def test_a_long_digit_run_that_fails_luhn_is_not_a_card_number(self) -> None:
        # 16 digits, Luhn-invalid. An account or reference number shaped like
        # a card must not trigger a refusal on length alone.
        assert find_credentials("reference 4111111111111112") == ()


class TestRedaction:
    def test_the_secret_is_replaced_and_the_label_survives(self) -> None:
        cleaned, findings = redact_credentials("my otp is 448190 please help")
        assert "448190" not in cleaned
        assert cleaned == "my otp is [redacted] please help"
        assert len(findings) == 1

    def test_the_placeholder_does_not_encode_the_original_length(self) -> None:
        short, _ = redact_credentials("otp is 1234")
        long, _ = redact_credentials("otp is 12345678")
        assert short == long == "otp is [redacted]"

    def test_every_credential_in_a_message_is_removed(self) -> None:
        cleaned, findings = redact_credentials("card 4111111111111111 and cvv 834 and otp 112233")
        assert "4111111111111111" not in cleaned
        assert "834" not in cleaned
        assert "112233" not in cleaned
        assert len(findings) == 3

    def test_a_finding_never_carries_the_secret(self) -> None:
        """A finding travels into logs and API responses. The value must not."""
        findings = find_credentials("my otp is 448190")
        for finding in findings:
            assert "448190" not in repr(finding)

    def test_text_without_credentials_is_returned_unchanged(self) -> None:
        question = "what is the annual fee for the credit card"
        cleaned, findings = redact_credentials(question)
        assert cleaned is question
        assert findings == ()
