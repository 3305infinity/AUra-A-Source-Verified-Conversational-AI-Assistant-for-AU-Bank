# syntax=docker/dockerfile:1.7
# =============================================================================
# AUra API image.
#
# One image runs three roles -- web, Celery worker, Celery beat -- selected by
# the command. They share a code base and a dependency set, and building three
# near-identical images would triple the pull time on a small instance for no
# benefit.
#
# Size is dominated by one dependency. `embeddings-local` pulls torch, which is
# roughly 2 GB installed, and BGE-M3 adds a 2.2 GB model at first use. That is
# the price of running embeddings on our own hardware instead of sending every
# question to a third party, and it is why this deployment targets a small
# always-on instance rather than a scale-to-zero serverless runtime: a 5 GB
# cold start is not a cold start, it is an outage.
#
# The model is NOT baked into the image. It is mounted from a host volume that
# survives redeploys, so a new image version does not re-download 2.2 GB.
# =============================================================================

ARG PYTHON_VERSION=3.11.9

# --- builder ----------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

# `build-essential` is needed for the few packages without manylinux wheels.
# `libpq-dev` is not: asyncpg speaks the wire protocol directly and needs no
# libpq, which is one fewer system dependency to patch.
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential git \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /build

# Dependency layer first, so a code change does not re-resolve or re-download
# two gigabytes of torch.
COPY pyproject.toml README.md ./
COPY apps/api/app/__init__.py apps/api/app/__init__.py

# CPU-only torch. The default index serves CUDA builds on Linux, which are
# ~2.5 GB larger and useless without a GPU this deployment does not have.
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
RUN pip install --upgrade pip setuptools wheel \
 && pip install --index-url https://download.pytorch.org/whl/cpu torch==2.6.0 \
 && pip install ".[embeddings-local]" \
 && pip uninstall -y pip setuptools wheel || true

# --- runtime ----------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PATH="/opt/venv/bin:$PATH" \
    # Keep every model download under one path so it can be a mounted volume.
    HF_HOME=/models \
    SENTENCE_TRANSFORMERS_HOME=/models \
    # Weights are never fetched during startup. The entrypoint refuses to
    # start if they are missing; see deploy/entrypoint.sh for why.
    HF_HUB_OFFLINE=1

# curl is for the container healthcheck only. No compiler, no git, no shell
# utilities beyond what the base image already carries.
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 aura \
 && mkdir -p /models /var/lib/aura \
 && chown -R aura:aura /models /var/lib/aura

COPY --from=builder /opt/venv /opt/venv

WORKDIR /srv/aura
COPY --chown=aura:aura apps/api ./apps/api
COPY --chown=aura:aura migrations ./migrations
COPY --chown=aura:aura alembic.ini ./alembic.ini
COPY --chown=aura:aura scripts ./scripts
COPY --chown=aura:aura deploy/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

ENV PYTHONPATH=/srv/aura/apps/api:/srv/aura

USER aura
EXPOSE 8000

# Readiness, not liveness: a container that is up but cannot reach its
# database, its broker, or -- since the probe now runs a real inference -- its
# embedding model is reported unhealthy rather than healthy.
#
# `--start-period=300s`, not 120s. Loading BGE-M3 was *measured* at 70s on a
# 1.0-vCPU cgroup reading the weights from a warm bind mount
# (`REQUEST_Y_LOCAL_READINESS_REPORT.md`). The instance reads 2.2 GB from a
# cold gp3 volume instead, which is slower, and a start period shorter than the
# load marks a container unhealthy for doing exactly what it is supposed to be
# doing. `--timeout=10s` for the same reason: the probe answers in ~30 ms once
# warm, but the *first* call after a restart competes with the model load.
HEALTHCHECK --interval=30s --timeout=10s --start-period=300s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/health/ready || exit 1

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["web"]
