"""Readiness must fail when a required dependency is genuinely unusable.

The defect these cover: `/health/ready` used to report the embedding provider
by echoing `settings.embedding_provider` into the response. A process whose
model file was missing, whose `torch` import failed, or which could no longer
run inference returned exactly the same 200 as a healthy one. Under the
Compose and load-balancer healthchecks in `docs/deployment.md`, such a
container would be routed live traffic.

Each test here drives a failure an operator has actually hit — missing weights,
a missing dependency, a wrong vector width, a schema behind the code, a dead
broker — rather than asserting the shape of the JSON.
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.core.config import Settings
from app.services.embeddings.base import ModelLoadError
from app.services.health.probes import (
    EmbeddingReadinessProbe,
    ProbeResult,
    probe_redis,
    redis_required,
)


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "embedding_provider": "fake",
        "embedding_dimension": 8,
        "health_embedding_ttl_seconds": 300.0,
        "health_embedding_failure_ttl_seconds": 30.0,
        "health_embedding_timeout_seconds": 5.0,
    }
    base.update(overrides)
    return Settings(**base)


class TestEmbeddingProbeRunsRealInference:
    async def test_a_working_provider_is_up_and_reports_its_width(self) -> None:
        probe = EmbeddingReadinessProbe(_settings(), embed=lambda: _value(8))
        result = await probe.check()
        assert result.status == "up"
        assert result.is_blocking is False
        assert "8" in (result.detail or "")

    async def test_missing_model_weights_make_the_service_not_ready(self) -> None:
        """The exact failure the old check could not see."""
        probe = EmbeddingReadinessProbe(
            _settings(), embed=lambda: _raise(ModelLoadError("no weights at /models/bge-m3"))
        )
        result = await probe.check()
        assert result.status == "down"
        assert result.is_blocking is True

    async def test_a_missing_dependency_is_reported_as_such(self) -> None:
        probe = EmbeddingReadinessProbe(
            _settings(), embed=lambda: _raise(ModuleNotFoundError("No module named 'torch'"))
        )
        result = await probe.check()
        assert result.status == "down"
        assert "dependency" in (result.detail or "")

    async def test_failed_inference_is_down_even_though_the_model_loaded(self) -> None:
        probe = EmbeddingReadinessProbe(
            _settings(), embed=lambda: _raise(RuntimeError("CUDA error"))
        )
        assert (await probe.check()).status == "down"

    async def test_a_wrong_vector_width_is_down_not_up(self) -> None:
        """Worse than an outage: the vectors are stored and incomparable."""
        probe = EmbeddingReadinessProbe(
            _settings(embedding_dimension=1024), embed=lambda: _value(8)
        )
        result = await probe.check()
        assert result.status == "down"
        assert "1024" in (result.detail or "") and "8" in (result.detail or "")

    async def test_the_detail_never_carries_a_filesystem_path(self) -> None:
        probe = EmbeddingReadinessProbe(
            _settings(),
            embed=lambda: _raise(
                ModelLoadError("/home/aura/models/bge-m3/model.safetensors missing")
            ),
        )
        detail = (await probe.check()).detail or ""
        assert "/home/aura" not in detail
        assert ".safetensors" not in detail


class TestEmbeddingProbeCost:
    async def test_a_success_is_cached_rather_than_re_embedded(self) -> None:
        """Readiness is polled every 10s; real inference each time is not free."""
        calls = 0

        async def embed() -> int:
            nonlocal calls
            calls += 1
            return 8

        probe = EmbeddingReadinessProbe(_settings(), embed=embed)
        for _ in range(5):
            assert (await probe.check()).status == "up"
        assert calls == 1, "the provider was re-exercised on every probe"

    async def test_a_stale_success_is_re_checked(self) -> None:
        calls = 0
        clock = 1000.0

        async def embed() -> int:
            nonlocal calls
            calls += 1
            return 8

        probe = EmbeddingReadinessProbe(
            _settings(health_embedding_ttl_seconds=60.0),
            embed=embed,
            clock=lambda: clock,
        )
        await probe.check()
        clock += 61.0
        await probe.check()
        assert calls == 2, "a verdict older than its TTL must not be trusted"

    async def test_a_failure_is_retried_sooner_than_a_success(self) -> None:
        """A recovered dependency must be noticed quickly."""
        clock = 1000.0
        probe = EmbeddingReadinessProbe(
            _settings(
                health_embedding_ttl_seconds=300.0, health_embedding_failure_ttl_seconds=10.0
            ),
            embed=lambda: _raise(ModelLoadError("boom")),
            clock=lambda: clock,
        )
        assert (await probe.check()).status == "down"

        calls = 0

        async def recovered() -> int:
            nonlocal calls
            calls += 1
            return 8

        # Simulate the dependency coming back.
        probe._embed = recovered
        clock += 11.0
        assert (await probe.check()).status == "up"
        assert calls == 1

    async def test_concurrent_probes_share_one_model_load(self) -> None:
        """Two callers must not start two multi-gigabyte loads."""
        calls = 0

        async def embed() -> int:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.05)
            return 8

        probe = EmbeddingReadinessProbe(_settings(), embed=embed)
        results = await asyncio.gather(*(probe.check() for _ in range(6)))
        assert calls == 1
        assert all(r.status == "up" for r in results)


class TestSlowFirstLoad:
    async def test_a_slow_load_answers_initialising_rather_than_hanging(self) -> None:
        async def embed() -> int:
            await asyncio.sleep(5)
            return 8

        probe = EmbeddingReadinessProbe(
            _settings(health_embedding_timeout_seconds=0.1), embed=embed
        )
        result = await probe.check()
        assert result.status == "initialising"
        assert result.is_blocking is True, "still loading means not ready"
        await probe.aclose()

    async def test_the_load_continues_after_the_probe_returns(self) -> None:
        """Cancelling would restart the load on every poll and never finish."""
        started = asyncio.Event()

        async def embed() -> int:
            started.set()
            await asyncio.sleep(0.5)
            return 8

        probe = EmbeddingReadinessProbe(
            _settings(health_embedding_timeout_seconds=0.1), embed=embed
        )
        assert (await probe.check()).status == "initialising"
        await started.wait()
        await asyncio.sleep(0.7)
        assert (await probe.check()).status == "up"


class TestRedisDependencyPolicy:
    """An unused dependency must not take a working service out of rotation."""

    def test_redis_is_required_for_a_celery_queue(self) -> None:
        assert redis_required(_settings(job_queue="celery")) is True

    def test_redis_is_required_for_the_shared_rate_limiter(self) -> None:
        assert redis_required(_settings(job_queue="disabled", rate_limit_backend="redis")) is True

    def test_redis_is_not_required_without_a_queue_or_shared_limiter(self) -> None:
        assert redis_required(_settings(job_queue="disabled", rate_limit_backend="memory")) is False

    async def test_an_unneeded_redis_never_blocks_readiness(self) -> None:
        result = await probe_redis(_settings(job_queue="disabled", rate_limit_backend="memory"))
        assert result.status == "not_required"
        assert result.is_blocking is False

    async def test_a_required_but_dead_redis_blocks_readiness(self) -> None:
        # Port 1 is reserved and never listening.
        result = await probe_redis(
            _settings(job_queue="celery", redis_url="redis://127.0.0.1:1/0", celery_broker_url="")
        )
        assert result.status == "down"
        assert result.is_blocking is True

    async def test_the_redis_detail_never_echoes_the_url(self) -> None:
        """The broker URL routinely carries a password."""
        result = await probe_redis(
            _settings(
                job_queue="celery",
                redis_url="redis://:sup3rsecret@127.0.0.1:1/0",
                celery_broker_url="",
            )
        )
        assert "sup3rsecret" not in (result.detail or "")


class TestProbeResultSemantics:
    def test_only_usable_states_are_non_blocking(self) -> None:
        assert ProbeResult("up").is_blocking is False
        assert ProbeResult("not_required").is_blocking is False
        for status in ("down", "initialising", "unknown"):
            assert ProbeResult(status).is_blocking is True, status


# --------------------------------------------------------------------------- #
# Endpoint-level behaviour
# --------------------------------------------------------------------------- #


class TestLivenessIsIndependentOfDependencies:
    async def test_liveness_stays_200_when_embeddings_are_broken(self, app_client: Any) -> None:
        """Restarting a process whose model file is missing fixes nothing."""
        app = app_client._transport.app
        app.state.embedding_probe = _BrokenProbe()

        response = await app_client.get("/health/live")
        assert response.status_code == 200
        assert response.json()["status"] == "alive"


class TestReadinessEndpoint:
    async def test_a_healthy_process_is_ready(self, app_client: Any) -> None:
        response = await app_client.get("/health/ready")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "ready"
        assert body["checks"]["embeddings"]["status"] == "up"
        assert body["checks"]["migrations"]["status"] == "up"

    async def test_a_broken_embedding_provider_returns_503(self, app_client: Any) -> None:
        app = app_client._transport.app
        app.state.embedding_probe = _BrokenProbe()

        response = await app_client.get("/health/ready")
        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "not_ready"
        assert body["checks"]["embeddings"]["status"] == "down"

    async def test_readiness_exercises_the_provider_rather_than_echoing_config(
        self, app_client: Any
    ) -> None:
        """The regression itself: configuration says bge_m3, inference fails."""
        app = app_client._transport.app
        app.state.embedding_probe = _BrokenProbe()

        response = await app_client.get("/health/ready")
        assert response.status_code == 503, (
            "readiness reported healthy from the configured provider name while "
            "the provider could not embed anything"
        )


class _BrokenProbe:
    """Stands in for a provider that cannot embed."""

    async def check(self) -> ProbeResult:
        return ProbeResult("down", detail="The embedding model could not be loaded.")

    async def aclose(self) -> None:
        return None


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


async def _value(dimension: int) -> int:
    return dimension


async def _raise(exc: Exception) -> int:
    raise exc
