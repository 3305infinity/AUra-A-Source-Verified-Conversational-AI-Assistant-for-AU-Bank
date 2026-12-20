"""The storage seam, and the S3 adapter behind it.

`S3Storage` is tested against a stub client rather than a live bucket: AWS
provisioning is deferred for this project, so there is no runtime evidence for
this backend and these tests do not pretend to supply any. What they do check
is the behaviour that is the adapter's own — key handling, the size cap, the
temporary-file lifetime and the missing-object mapping — none of which S3
itself would catch for us.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.core.errors import PayloadTooLargeError
from app.services.storage.local import LocalStorage
from app.services.storage.s3 import S3Storage


class _Body:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload
        self.closed = False

    def read(self) -> bytes:
        return self._payload

    def close(self) -> None:
        self.closed = True


class _NotFoundError(Exception):
    """Shaped like a botocore ClientError, without importing botocore."""

    def __init__(self, code: str = "NoSuchKey") -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class StubS3Client:
    """Just enough S3 to exercise the adapter."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.uploads: list[tuple[str, str]] = []

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, _Body]:  # noqa: N803
        if Key not in self.objects:
            raise _NotFoundError()
        return {"Body": _Body(self.objects[Key])}

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, int]:  # noqa: N803
        if Key not in self.objects:
            raise _NotFoundError("404")
        return {"ContentLength": len(self.objects[Key])}

    def upload_file(self, filename: str, bucket: str, key: str) -> None:
        self.objects[key] = Path(filename).read_bytes()
        self.uploads.append((filename, key))

    def delete_object(self, *, Bucket: str, Key: str) -> None:  # noqa: N803
        self.objects.pop(Key, None)


async def _stream(*blocks: bytes) -> AsyncIterator[bytes]:
    for block in blocks:
        yield block


@pytest.fixture
def client() -> StubS3Client:
    return StubS3Client()


@pytest.fixture
def storage(client: StubS3Client) -> S3Storage:
    return S3Storage("aura-test-bucket", prefix="env/dev", client=client)


class TestS3Storage:
    OWNER = uuid.UUID("0cfb1b92-1fa3-4f13-8c93-51fa71c506b2")

    @pytest.mark.asyncio
    async def test_a_written_object_can_be_read_back(self, storage: S3Storage):
        stored = await storage.write_stream(
            _stream(b"hello ", b"world"), owner_id=self.OWNER, max_bytes=1024
        )
        assert stored.size_bytes == 11
        assert storage.read_bytes(stored.storage_key) == b"hello world"

    @pytest.mark.asyncio
    async def test_the_key_is_owner_scoped_and_prefixed(
        self, storage: S3Storage, client: StubS3Client
    ):
        """Tenant isolation has to be visible in the key, not just in the database.

        A bucket policy can only scope what the key makes expressible.
        """
        stored = await storage.write_stream(_stream(b"x"), owner_id=self.OWNER, max_bytes=1024)
        assert stored.storage_key.startswith(f"{self.OWNER}/")
        assert client.uploads[0][1] == f"env/dev/{stored.storage_key}"

    @pytest.mark.asyncio
    async def test_the_key_carries_no_user_supplied_data(self, storage: S3Storage):
        """Same guarantee as the local backend: no filename, not even an extension."""
        stored = await storage.write_stream(_stream(b"x"), owner_id=self.OWNER, max_bytes=1024)
        _owner, _, suffix = stored.storage_key.partition("/")
        uuid.UUID(suffix)  # raises if anything else got in

    @pytest.mark.asyncio
    async def test_an_oversized_upload_never_reaches_the_bucket(
        self, storage: S3Storage, client: StubS3Client
    ):
        """The cap is applied while reading, so a refusal costs no transfer."""
        with pytest.raises(PayloadTooLargeError):
            await storage.write_stream(
                _stream(b"a" * 50, b"b" * 50), owner_id=self.OWNER, max_bytes=60
            )
        assert client.objects == {}
        assert client.uploads == []

    @pytest.mark.asyncio
    async def test_a_refused_upload_leaves_no_temporary_file(self, storage: S3Storage):
        """The partial buffer is removed before the exception propagates."""
        before = set(Path(__import__("tempfile").gettempdir()).glob("*.partial"))
        with pytest.raises(PayloadTooLargeError):
            await storage.write_stream(_stream(b"a" * 100), owner_id=self.OWNER, max_bytes=10)
        after = set(Path(__import__("tempfile").gettempdir()).glob("*.partial"))
        assert after <= before

    @pytest.mark.asyncio
    async def test_local_path_yields_a_real_file_and_removes_it(self, storage: S3Storage):
        """The whole reason `local_path` is a context manager.

        The extractors need a file on disk; the temporary copy must not
        survive the extraction that asked for it.
        """
        stored = await storage.write_stream(
            _stream(b"%PDF-1.4"), owner_id=self.OWNER, max_bytes=1024
        )
        with storage.local_path(stored.storage_key) as path:
            assert path.read_bytes() == b"%PDF-1.4"
            captured = path
        assert not captured.exists()

    def test_a_missing_object_reads_as_a_missing_file(self, storage: S3Storage):
        """Callers should not have to know botocore's error vocabulary."""
        with pytest.raises(FileNotFoundError):
            storage.read_bytes(f"{self.OWNER}/{uuid.uuid4()}")

    def test_exists_is_false_rather_than_an_error(self, storage: S3Storage):
        assert storage.exists(f"{self.OWNER}/{uuid.uuid4()}") is False

    @pytest.mark.asyncio
    async def test_delete_reports_whether_anything_was_there(self, storage: S3Storage):
        stored = await storage.write_stream(_stream(b"x"), owner_id=self.OWNER, max_bytes=1024)
        assert storage.delete(stored.storage_key) is True
        assert storage.delete(stored.storage_key) is False

    def test_a_traversal_shaped_key_is_refused(self, storage: S3Storage):
        """Keys are generated, so this means a bug — but it is the last gate.

        Without it, `../` in a key would address another environment's prefix
        in the same bucket.
        """
        for key in ("../other/env", "/absolute", "", "a\\b"):
            with pytest.raises(ValueError):
                storage._object_key(key)

    def test_a_bucket_is_required(self):
        with pytest.raises(ValueError):
            S3Storage("", client=StubS3Client())


class TestBackendsAgree:
    """What `importing.py` and the pipeline depend on being true of both."""

    OWNER = uuid.UUID("0cfb1b92-1fa3-4f13-8c93-51fa71c506b2")

    @pytest.mark.asyncio
    async def test_both_backends_return_the_same_digest_and_size(self, tmp_path: Path):
        """The import route hashes what it reads back, so the two must agree.

        If they did not, the same PDF delivered by hand and by crawl would
        build separate version histories.
        """
        payload = b"%PDF-1.4 shared bytes"
        local = LocalStorage(tmp_path)
        remote = S3Storage("b", client=StubS3Client())

        local_stored = await local.write_stream(
            _stream(payload), owner_id=self.OWNER, max_bytes=1024
        )
        remote_stored = await remote.write_stream(
            _stream(payload), owner_id=self.OWNER, max_bytes=1024
        )

        assert local_stored.sha256 == remote_stored.sha256
        assert local_stored.size_bytes == remote_stored.size_bytes
        assert local.read_bytes(local_stored.storage_key) == remote.read_bytes(
            remote_stored.storage_key
        )

    @pytest.mark.asyncio
    async def test_local_path_works_the_same_way_on_both(self, tmp_path: Path):
        payload = b"shared"
        local = LocalStorage(tmp_path)
        remote = S3Storage("b", client=StubS3Client())
        local_stored = await local.write_stream(
            _stream(payload), owner_id=self.OWNER, max_bytes=1024
        )
        remote_stored = await remote.write_stream(
            _stream(payload), owner_id=self.OWNER, max_bytes=1024
        )

        with (
            local.local_path(local_stored.storage_key) as a,
            remote.local_path(remote_stored.storage_key) as b,
        ):
            assert a.read_bytes() == b.read_bytes() == payload
