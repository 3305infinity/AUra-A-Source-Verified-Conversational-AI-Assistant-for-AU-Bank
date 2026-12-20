"""Storage dependency."""

from __future__ import annotations

from fastapi import Request

from app.services.storage import StorageBackend


def get_storage(request: Request) -> StorageBackend:
    """Return the storage backend created during lifespan startup."""
    storage = getattr(request.app.state, "storage", None)
    if storage is None:
        raise RuntimeError("Storage backend is not initialised.")
    return storage
