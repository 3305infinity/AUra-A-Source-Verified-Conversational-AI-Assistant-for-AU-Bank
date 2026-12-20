"""The blob storage seam, and the one method that made it a seam.

`StorageBackend` used to expose `open_path(key) -> Path`, which is the natural
shape for a filesystem and an impossible one for object storage: S3 has no
path to hand back. Every consumer that needed bytes went through that Path,
so the protocol quietly required a local disk.

Two methods replace it:

* `read_bytes` for consumers that just want the content. Most of them do.
* `local_path`, a context manager, for consumers that genuinely need a file —
  the extractors, which hand a path to parsers that stream from disk rather
  than hold a whole PDF in memory. Local storage yields the real file and
  touches nothing; S3 downloads to a temporary file and removes it on exit.

`local_path` is a context manager rather than a plain getter precisely so the
temporary file has a defined lifetime. A `-> Path` return has nowhere to put
the cleanup, which is how the old shape leaked the assumption in the first
place.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

__all__ = ["StorageBackend", "StoredObject"]


@dataclass(frozen=True, slots=True)
class StoredObject:
    """What a write returns: where it went, how big it was, and its digest."""

    storage_key: str
    size_bytes: int
    sha256: str


class StorageBackend(Protocol):
    """Blob storage. Implemented by `LocalStorage` and `S3Storage`."""

    async def write_stream(
        self, stream: AsyncIterator[bytes], *, owner_id: uuid.UUID, max_bytes: int
    ) -> StoredObject:
        """Write a stream, refusing anything over `max_bytes` as it goes."""
        ...

    def read_bytes(self, storage_key: str) -> bytes:
        """The stored object's content. Raises `FileNotFoundError` if absent."""
        ...

    def local_path(self, storage_key: str) -> AbstractContextManager[Path]:
        """A real file holding the object, for the duration of the context.

        The path is valid only inside the `with` block; a backend that had to
        materialise a temporary copy deletes it on exit.
        """
        ...

    def delete(self, storage_key: str) -> bool:
        """Remove the object. Returns False if it was not there."""
        ...

    def exists(self, storage_key: str) -> bool: ...
