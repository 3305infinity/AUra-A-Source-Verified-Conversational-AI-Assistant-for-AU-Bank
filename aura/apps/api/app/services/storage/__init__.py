"""Blob storage: the seam, the two backends, and the one place that chooses.

`build_storage` is the only thing that should decide which backend is in use.
Call sites take a `StorageBackend` and must not branch on the setting
themselves — a consumer that knows it is talking to a filesystem is a consumer
that will reach for a Path.
"""

from __future__ import annotations

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.storage.base import StorageBackend, StoredObject
from app.services.storage.local import LocalStorage

__all__ = ["LocalStorage", "StorageBackend", "StoredObject", "build_storage"]

logger = get_logger(__name__)


def build_storage(settings: Settings) -> StorageBackend:
    """The configured backend. Defaults to local."""
    if settings.storage_backend == "s3":
        from app.services.storage.s3 import S3Storage

        logger.info("storage_backend_selected", backend="s3", bucket=settings.s3_bucket)
        return S3Storage(
            settings.s3_bucket,
            prefix=settings.s3_prefix,
            region=settings.s3_region or settings.bedrock_region or None,
        )
    return LocalStorage(settings.storage_root)
