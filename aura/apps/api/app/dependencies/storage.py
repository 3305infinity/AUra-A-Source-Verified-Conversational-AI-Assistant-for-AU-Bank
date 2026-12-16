"""Storage dependency."""

from __future__ import annotations

from fastapi import Request

from app.services.storage.local import LocalStorage


def get_storage(request: Request) -> LocalStorage:
    """Return the storage backend created during lifespan startup."""
    storage = getattr(request.app.state, "storage", None)
    if storage is None:
        raise RuntimeError("Storage backend is not initialised.")
    return storage
