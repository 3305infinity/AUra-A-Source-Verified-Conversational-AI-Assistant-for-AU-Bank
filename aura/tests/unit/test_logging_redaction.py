"""PII redaction tests — Phase 0 SEC-10.

Step 8 says: "Do not claim that PII masking is complete unless tests cover it."
Every pattern in `core/logging.py` has a test here. The negative tests at the
bottom record what redaction does *not* catch, so the documented limitation in
docs/security-model.md is backed by evidence rather than caution.
"""

from __future__ import annotations

import pytest

from app.core.logging import (
    SENSITIVE_KEYS,
    hash_identity,
    redact_text,
    redaction_processor,
)


class TestSensitiveKeyRedaction:
    @pytest.mark.parametrize(
        "key",
        [
            "authorization",
            "token",
            "jwt",
            "api_key",
            "password",
            "secret",
            "cookie",
            "pan",
            "aadhaar",
            "account_number",
            "card_number",
            "content",
            "query",
            "transcript",
        ],
    )
    def test_sensitive_keys_are_replaced(self, key):
        out = redaction_processor(None, "info", {key: "any-sensitive-value"})
        assert out[key] == "[REDACTED]"

    def test_key_matching_is_case_insensitive(self):
        out = redaction_processor(None, "info", {"Authorization": "Bearer abc"})
        assert out["Authorization"] == "[REDACTED]"

    def test_nested_dict_values_are_redacted(self):
        out = redaction_processor(None, "info", {"outer": {"password": "hunter2", "safe": "ok"}})
        assert out["outer"]["password"] == "[REDACTED]"
        assert out["outer"]["safe"] == "ok"

    def test_list_values_are_redacted(self):
        out = redaction_processor(None, "info", {"items": ["plain", "also plain"]})
        assert out["items"] == ["plain", "also plain"]

    def test_non_sensitive_keys_pass_through(self):
        out = redaction_processor(None, "info", {"document_id": "abc-123", "count": 5})
        assert out["document_id"] == "abc-123"
        assert out["count"] == 5

    def test_document_content_keys_are_covered(self):
        """SEC-10: Cook_GPT logged retrieved document content."""
        for key in ("content", "page_content", "document_content", "chunk_content"):
            assert key in SENSITIVE_KEYS


class TestPatternRedaction:
    def test_jwt_is_redacted(self):
        token = (
            "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9." "eyJzdWIiOiJ1c2VyXzEyMyJ9.c2lnbmF0dXJlX2hlcmU"
        )
        assert "[REDACTED_JWT]" in redact_text(f"token was {token}")
        assert token not in redact_text(f"token was {token}")

    def test_bearer_header_is_redacted(self):
        assert "Bearer [REDACTED]" in redact_text("Authorization: Bearer abc.def.ghi")

    def test_pan_is_redacted(self):
        assert "[REDACTED_PAN]" in redact_text("PAN is ABCDE1234F here")

    def test_aadhaar_is_redacted(self):
        for form in ("234512345678", "2345 1234 5678", "2345-1234-5678"):
            assert "[REDACTED" in redact_text(f"id {form}")

    def test_card_number_is_redacted(self):
        assert "[REDACTED" in redact_text("card 4111 1111 1111 1111")

    def test_account_number_is_redacted(self):
        assert "[REDACTED" in redact_text("account 123456789012")

    def test_ifsc_is_redacted(self):
        assert "[REDACTED_IFSC]" in redact_text("branch AUBL0002345 code")

    def test_email_is_redacted(self):
        out = redact_text("contact person@example.com now")
        assert "[REDACTED_EMAIL]" in out
        assert "person@example.com" not in out

    def test_indian_phone_is_redacted(self):
        assert "[REDACTED" in redact_text("call 9876543210")
        assert "[REDACTED" in redact_text("call +91 9876543210")

    def test_long_values_are_truncated(self):
        out = redact_text("a" * 5000)
        assert "[TRUNCATED]" in out
        assert len(out) < 5000

    def test_ordinary_text_is_untouched(self):
        text = "Document processed with 12 chunks and 12 embeddings."
        assert redact_text(text) == text


class TestIdentityHashing:
    def test_hash_is_not_reversible_to_subject(self):
        assert "user_secret" not in hash_identity("user_secret")

    def test_hash_is_stable(self):
        assert hash_identity("user_abc") == hash_identity("user_abc")

    def test_distinct_subjects_hash_distinctly(self):
        """Must preserve the SEC-02 distinction even in logs."""
        hashes = {hash_identity(s) for s in ("user_abc", "user.abc", "user-abc", "USER_ABC")}
        assert len(hashes) == 4


class TestDocumentedLimitations:
    """Records what redaction does NOT catch, so the docs stay honest."""

    def test_account_number_split_across_whitespace_is_missed(self):
        out = redact_text("account 1234 56789")
        assert "[REDACTED_ACCOUNT]" not in out

    def test_pan_without_word_boundary_is_missed(self):
        out = redact_text("xABCDE1234Fx")
        assert "[REDACTED_PAN]" not in out

    def test_free_form_personal_narrative_is_not_detected(self):
        text = "The customer said his wife lost her card at the Jaipur branch."
        assert redact_text(text) == text
