"""Configuration safety tests.

These prove the fail-closed properties the security model depends on. Each one
corresponds to a Phase 0 finding that was a *default* rather than a bug: the
code did the unsafe thing unless someone remembered to configure it otherwise.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import BGE_M3_DIMENSION, Environment, Settings


def defaults() -> Settings:
    """Settings built from code defaults only.

    `_env_file=None` bypasses any `.env` present in the working tree. Without
    it these tests would assert against the developer's local configuration
    rather than against the shipped defaults, which is the thing under test.
    """
    return Settings(env=Environment.test, _env_file=None)


class TestProductionRefusesUnsafeConfiguration:
    def test_test_override_forbidden_in_production(self):
        with pytest.raises(ValidationError, match="auth_test_override_enabled"):
            Settings(
                env=Environment.production,
                clerk_issuer="https://real.clerk.accounts.dev",
                auth_test_override_enabled=True,
                auth_test_override_secret="x",
                embedding_provider="bge_m3",
            )

    def test_missing_clerk_issuer_forbidden_in_production(self):
        with pytest.raises(ValidationError, match="clerk_issuer"):
            Settings(
                env=Environment.production,
                clerk_issuer="",
                embedding_provider="bge_m3",
            )

    def test_wildcard_cors_forbidden_in_production(self):
        """SEC-08: Cook_GPT's default deployment was wildcard CORS."""
        with pytest.raises(ValidationError, match=r"cors_origins"):
            Settings(
                env=Environment.production,
                clerk_issuer="https://real.clerk.accounts.dev",
                cors_origins=["*"],
                embedding_provider="bge_m3",
            )

    def test_debug_logging_forbidden_in_production(self):
        """SEC-10: global DEBUG is how query text and headers reach logs."""
        with pytest.raises(ValidationError, match="log_level"):
            Settings(
                env=Environment.production,
                clerk_issuer="https://real.clerk.accounts.dev",
                log_level="DEBUG",
                embedding_provider="bge_m3",
            )

    def test_body_logging_forbidden_in_production(self):
        with pytest.raises(ValidationError, match="log_bodies"):
            Settings(
                env=Environment.production,
                clerk_issuer="https://real.clerk.accounts.dev",
                log_bodies=True,
                embedding_provider="bge_m3",
            )

    def test_fake_embeddings_forbidden_in_production(self):
        with pytest.raises(ValidationError, match="embedding_provider"):
            Settings(
                env=Environment.production,
                clerk_issuer="https://real.clerk.accounts.dev",
                embedding_provider="fake",
            )

    def test_mock_asr_forbidden_in_production(self):
        """A fabricated transcript must never reach a customer."""
        with pytest.raises(ValidationError, match="asr_provider"):
            Settings(
                env=Environment.production,
                clerk_issuer="https://real.clerk.accounts.dev",
                embedding_provider="bge_m3",
                asr_provider="mock",
            )

    def test_safe_production_configuration_is_accepted(self):
        settings = Settings(
            env=Environment.production,
            clerk_issuer="https://real.clerk.accounts.dev",
            cors_origins=["https://aura.example.com"],
            # Required in production alongside the origin allowlist: nginx
            # serves `server_name _` and passes the client's Host through, so
            # this is the only place the hostname is checked. See §7b.
            allowed_hosts=["aura.example.com"],
            embedding_provider="bge_m3",
            asr_provider="disabled",
            log_level="INFO",
            # Explicit: the test environment sets AURA_JOB_QUEUE=inline, which
            # production correctly refuses.
            job_queue="celery",
        )
        assert settings.is_production
        assert settings.auth_configured

    def test_inline_job_queue_refused_in_production(self):
        """Step 2: extraction and embedding must not run inside a request."""
        with pytest.raises(ValidationError, match="job_queue='inline'"):
            Settings(
                env=Environment.production,
                clerk_issuer="https://real.clerk.accounts.dev",
                cors_origins=["https://aura.example.com"],
                embedding_provider="bge_m3",
                job_queue="inline",
            )

    def test_retry_backoff_ceiling_must_not_be_below_the_base(self):
        with pytest.raises(ValidationError, match="job_retry_backoff_max_seconds"):
            Settings(job_retry_backoff_seconds=600, job_retry_backoff_max_seconds=60)

    def test_hard_time_limit_must_exceed_soft_limit(self):
        """A soft limit at or above the hard limit never fires, so cleanup never runs."""
        with pytest.raises(ValidationError, match="job_time_limit_seconds"):
            Settings(job_soft_time_limit_seconds=1800, job_time_limit_seconds=1800)


class TestFailClosedDefaults:
    def test_cors_defaults_to_empty_not_wildcard(self):
        """SEC-08: there is no `or "*"` fallback anywhere."""
        assert defaults().cors_origins == []

    def test_auth_not_configured_by_default(self):
        assert defaults().auth_configured is False

    def test_asr_disabled_by_default(self):
        """SEC-07: no transcription provider is reachable until chosen."""
        assert defaults().asr_provider == "disabled"

    def test_ocr_disabled_by_default(self):
        assert defaults().ocr_provider == "disabled"

    def test_model_download_disabled_by_default(self):
        assert defaults().embedding_allow_download is False

    def test_upload_limit_has_a_concrete_default(self):
        """SEC-06: unlike Cook_GPT, a limit always exists."""
        assert defaults().max_upload_bytes > 0


class TestSuiteIsHermetic:
    """The suite must not read the developer's .env.

    Found the hard way: enabling `AURA_AUTH_TEST_OVERRIDE_ENABLED` locally to
    exercise the API by hand flipped three security tests, because `Settings()`
    fell through to the on-disk .env for every field the conftest did not
    explicitly set. A security assertion that depends on an untracked file is
    not an assertion. `tests/conftest.py` clears `env_file`; this guards it.
    """

    def test_settings_does_not_read_the_env_file_under_test(self):
        assert Settings.model_config["env_file"] is None

    def test_override_stays_off_regardless_of_local_env(self):
        """The concrete setting whose leak exposed the problem."""
        assert defaults().auth_test_override_enabled is False


class TestDimensionConsistency:
    def test_default_dimension_is_1024(self):
        """SEC-13: the code default must match the deployed contract."""
        assert defaults().embedding_dimension == 1024
        assert BGE_M3_DIMENSION == 1024

    def test_model_matches_schema_constant(self):
        from app.db.models import Embedding

        column = Embedding.__table__.c.vector
        assert column.type.dim == BGE_M3_DIMENSION


class TestValidators:
    def test_sync_database_url_rejected(self):
        with pytest.raises(ValidationError, match="asyncpg"):
            Settings(
                env=Environment.test,
                database_url="postgresql://user:pass@localhost/db",
            )

    def test_overlap_must_be_smaller_than_chunk_size(self):
        with pytest.raises(ValidationError, match="chunk_overlap"):
            Settings(env=Environment.test, chunk_size=500, chunk_overlap=500)

    def test_override_requires_a_secret(self):
        with pytest.raises(ValidationError, match="auth_test_override_secret"):
            Settings(
                env=Environment.test,
                auth_test_override_enabled=True,
                auth_test_override_secret="",
            )

    def test_cors_origins_parsed_from_comma_separated_string(self):
        settings = Settings(env=Environment.test, cors_origins="http://a.test, http://b.test")
        assert settings.cors_origins == ["http://a.test", "http://b.test"]

    def test_jwks_url_derived_from_issuer(self):
        settings = Settings(env=Environment.test, clerk_issuer="https://x.clerk.accounts.dev")
        assert settings.effective_jwks_url == "https://x.clerk.accounts.dev/.well-known/jwks.json"
