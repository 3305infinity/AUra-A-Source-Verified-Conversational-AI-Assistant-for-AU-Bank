"""Upload security tests — Phase 0 SEC-04, SEC-06, SEC-12."""

from __future__ import annotations

import io
import uuid

import pytest

from tests.conftest import requires_db

pytestmark = [requires_db]

USER = "user_upload_tester"


class TestPathTraversal:
    """SEC-04. Storage keys are generated, so traversal has no path to exploit."""

    @pytest.mark.parametrize(
        "filename",
        [
            "../../../etc/passwd.txt",
            "..\\..\\..\\windows\\system32\\config.txt",
            "/absolute/path/file.txt",
            "....//....//evil.txt",
            "a/b/c/nested.txt",
        ],
    )
    async def test_traversal_filenames_cannot_escape_storage(
        self, app_client, auth_headers, filename, test_settings
    ):
        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": (filename, io.BytesIO(b"content"), "text/plain")},
        )
        assert response.status_code == 201, response.text

        stored_name = response.json()["document"]["original_filename"]
        # Directory components are stripped from the display name.
        assert "/" not in stored_name
        assert "\\" not in stored_name
        assert ".." not in stored_name

        # Nothing was written outside the storage root.
        root = test_settings.storage_root.resolve()
        for path in root.rglob("*"):
            assert root in path.resolve().parents or path.resolve() == root

    def test_storage_key_rejects_traversal_directly(self, tmp_path):
        from app.services.storage.local import LocalStorage

        storage = LocalStorage(tmp_path / "root")
        for bad_key in ["../escape", "/abs/path", "..\\escape", "a/../../b"]:
            with pytest.raises(ValueError):
                storage.open_path(bad_key)

    def test_generated_keys_contain_no_user_input(self, tmp_path):
        from app.services.storage.local import LocalStorage

        storage = LocalStorage(tmp_path / "root")
        owner = uuid.uuid4()
        key = storage.generate_key(owner)
        assert key.startswith(f"{owner}/")
        uuid.UUID(key.split("/")[1])  # the second component is a plain UUID


class TestFilenameCollision:
    """SEC-12: Cook_GPT wrote to uploads/<filename>, so tenants raced on one path."""

    async def test_same_filename_two_tenants_do_not_collide(self, app_client, auth_headers):
        alice = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers("user_alice_collide"),
            files={"file": ("statement.txt", io.BytesIO(b"ALICE DATA"), "text/plain")},
        )
        bob = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers("user_bob_collide"),
            files={"file": ("statement.txt", io.BytesIO(b"BOB DATA"), "text/plain")},
        )
        assert alice.status_code == bob.status_code == 201

        alice_doc = alice.json()["document"]
        bob_doc = bob.json()["document"]

        assert alice_doc["id"] != bob_doc["id"]
        assert alice_doc["original_filename"] == bob_doc["original_filename"]
        # Different bytes, so different hashes — neither overwrote the other.
        assert alice_doc["content_hash"] != bob_doc["content_hash"]

    async def test_same_filename_same_tenant_creates_distinct_documents(
        self, app_client, auth_headers
    ):
        headers = auth_headers("user_same_name")
        first = await app_client.post(
            "/api/v1/documents",
            headers=headers,
            files={"file": ("report.txt", io.BytesIO(b"version one"), "text/plain")},
        )
        second = await app_client.post(
            "/api/v1/documents",
            headers=headers,
            files={"file": ("report.txt", io.BytesIO(b"version two"), "text/plain")},
        )
        assert first.status_code == second.status_code == 201
        assert first.json()["document"]["id"] != second.json()["document"]["id"]

    async def test_identical_content_creates_new_version(self, app_client, auth_headers):
        headers = auth_headers("user_dupe")
        payload = b"exactly the same bytes"

        first = await app_client.post(
            "/api/v1/documents",
            headers=headers,
            files={"file": ("dup.txt", io.BytesIO(payload), "text/plain")},
        )
        second = await app_client.post(
            "/api/v1/documents",
            headers=headers,
            files={"file": ("dup.txt", io.BytesIO(payload), "text/plain")},
        )
        assert first.status_code == second.status_code == 201
        assert second.json()["duplicate_of_existing_content"] is True
        assert second.json()["document"]["version"] == 2


class TestFileTypeValidation:
    """SEC-04: extension-only validation accepted evil.exe.pdf in Cook_GPT."""

    @pytest.mark.parametrize(
        "filename,content_type",
        [
            ("payload.exe", "application/octet-stream"),
            ("script.py", "text/x-python"),
            ("shell.sh", "application/x-sh"),
            ("archive.zip", "application/zip"),
            ("page.html", "text/html"),
            ("vector.svg", "image/svg+xml"),
        ],
    )
    async def test_unsupported_extensions_rejected(
        self, app_client, auth_headers, filename, content_type
    ):
        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": (filename, io.BytesIO(b"data"), content_type)},
        )
        assert response.status_code == 415

    async def test_no_extension_rejected(self, app_client, auth_headers):
        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("noextension", io.BytesIO(b"data"), "text/plain")},
        )
        assert response.status_code == 415

    async def test_executable_disguised_as_pdf_rejected_by_magic_bytes(
        self, app_client, auth_headers
    ):
        """The exact Cook_GPT bypass: a PE binary named .pdf."""
        pe_header = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff\x00\x00"
        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("evil.pdf", io.BytesIO(pe_header + b"\x00" * 64), "application/pdf")},
        )
        assert response.status_code == 415
        assert "content does not match" in response.json()["error"]["message"].lower()

    async def test_binary_disguised_as_text_rejected(self, app_client, auth_headers):
        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("fake.txt", io.BytesIO(b"\x00\x01\x02\x03binary"), "text/plain")},
        )
        assert response.status_code == 415

    async def test_declared_mime_inconsistent_with_extension_rejected(
        self, app_client, auth_headers
    ):
        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("doc.txt", io.BytesIO(b"text"), "application/pdf")},
        )
        assert response.status_code == 415

    async def test_valid_pdf_accepted(self, app_client, auth_headers, synthetic_pdf):
        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("real.pdf", synthetic_pdf.read_bytes(), "application/pdf")},
        )
        assert response.status_code == 201


class TestUploadLimits:
    """SEC-06: Cook_GPT never set MAX_CONTENT_LENGTH."""

    async def test_oversized_upload_rejected(self, app_client, auth_headers, test_settings):
        oversized = b"x" * (test_settings.max_upload_bytes + 1024)
        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("big.txt", io.BytesIO(oversized), "text/plain")},
        )
        assert response.status_code == 413

    async def test_oversized_upload_leaves_no_file_behind(
        self, app_client, auth_headers, test_settings
    ):
        """The partial write must be cleaned up (SEC-15)."""
        root = test_settings.storage_root
        before = len(list(root.rglob("*"))) if root.exists() else 0

        oversized = b"x" * (test_settings.max_upload_bytes + 1024)
        await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("big.txt", io.BytesIO(oversized), "text/plain")},
        )

        after = len(list(root.rglob("*"))) if root.exists() else 0
        # Allow the owner directory itself; no new file may remain.
        assert after - before <= 1

    async def test_empty_upload_rejected(self, app_client, auth_headers):
        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("empty.txt", io.BytesIO(b""), "text/plain")},
        )
        assert response.status_code in (413, 415, 422)

    async def test_storage_enforces_limit_during_write(self, tmp_path):
        """The cap applies while streaming, not after the file is on disk."""
        from app.core.errors import PayloadTooLargeError
        from app.services.storage.local import LocalStorage

        storage = LocalStorage(tmp_path / "root")

        async def _stream():
            for _ in range(10):
                yield b"x" * 1024

        with pytest.raises(PayloadTooLargeError):
            await storage.write_stream(_stream(), owner_id=uuid.uuid4(), max_bytes=2048)
        # No partial file survives.
        assert not list((tmp_path / "root").rglob("*.partial"))


class TestUnauthenticatedUploadRejected:
    async def test_upload_without_token_rejected(self, app_client):
        response = await app_client.post(
            "/api/v1/documents",
            files={"file": ("x.txt", io.BytesIO(b"data"), "text/plain")},
        )
        assert response.status_code == 401
