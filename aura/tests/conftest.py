"""Shared test fixtures.

Clerk is mocked with a **real RSA keypair** generated per test session: tokens
are genuinely signed and genuinely verified. The only thing replaced is the
network fetch of the JWKS document. That matters — a mock that stubs out
`verify()` would prove nothing about signature checking, and the security tests
here exist precisely to prove it.

Database tests are gated on a reachable test database and are skipped (never
silently passed) when it is absent. The URL is additionally required to contain
"test", so a mistyped setting cannot point a destructive test at real data.
"""

from __future__ import annotations

import os
import socket
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Set a known-safe configuration BEFORE app modules import Settings.
os.environ.setdefault("AURA_ENV", "test")
os.environ.setdefault("AURA_LOG_LEVEL", "WARNING")
os.environ.setdefault("AURA_EMBEDDING_PROVIDER", "fake")
os.environ.setdefault("AURA_ASR_PROVIDER", "disabled")
os.environ.setdefault("AURA_OCR_PROVIDER", "disabled")
# No broker in the default test run. Tests that need real Celery dispatch opt
# in explicitly and skip when Redis is absent — they never pass silently.
os.environ.setdefault("AURA_JOB_QUEUE", "inline")

# The suite must not inherit the developer's .env. The `setdefault` calls above
# only cover the keys named there; every other field still fell through to the
# on-disk .env, so switching a local setting (say, enabling the auth test
# override for manual API poking) silently changed what the security tests were
# asserting against. Tests then passed or failed based on an untracked file.
#
# Clearing `env_file` makes `Settings()` read only explicit kwargs, OS
# environment and declared defaults. Done before any app module imports
# Settings, so no cached instance predates it.
from app.core.config import Settings as _Settings

_Settings.model_config["env_file"] = None

TEST_ISSUER = "https://test.clerk.accounts.dev"
TEST_KID = "test-key-1"
TEST_OVERRIDE_SECRET = "test-override-secret-value"


# --------------------------------------------------------------------------- #
# RSA keypair + token minting
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="session")
def rsa_keypair() -> dict[str, Any]:
    """A real 2048-bit RSA keypair used to sign and verify test tokens."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    return {
        "private_key": private_key,
        "private_pem": private_pem,
        "public_key": private_key.public_key(),
    }


@pytest.fixture(scope="session")
def jwks_document(rsa_keypair: dict[str, Any]) -> dict[str, Any]:
    """A JWKS document containing the session public key."""
    import base64

    numbers = rsa_keypair["public_key"].public_numbers()

    def b64(value: int) -> str:
        raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    return {
        "keys": [
            {
                "kty": "RSA",
                "kid": TEST_KID,
                "alg": "RS256",
                "use": "sig",
                "n": b64(numbers.n),
                "e": b64(numbers.e),
            }
        ]
    }


@pytest.fixture
def make_token(rsa_keypair: dict[str, Any]):  # type: ignore[no-untyped-def]
    """Mint a signed JWT. Defaults are valid; override to test each failure."""
    import jwt

    def _make(
        subject: str = "user_test_subject",
        *,
        issuer: str = TEST_ISSUER,
        audience: str | None = None,
        expires_in: int = 3600,
        issued_at: int | None = None,
        kid: str = TEST_KID,
        algorithm: str = "RS256",
        key: Any = None,
        include_sub: bool = True,
        extra_claims: dict[str, Any] | None = None,
    ) -> str:
        now = issued_at if issued_at is not None else int(time.time())
        claims: dict[str, Any] = {"iss": issuer, "iat": now, "exp": now + expires_in}
        if include_sub:
            claims["sub"] = subject
        if audience:
            claims["aud"] = audience
        if extra_claims:
            claims.update(extra_claims)

        return jwt.encode(
            claims,
            key if key is not None else rsa_keypair["private_pem"],
            algorithm=algorithm,
            headers={"kid": kid},
        )

    return _make


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #


@pytest.fixture
def test_settings(tmp_path: Path):  # type: ignore[no-untyped-def]
    """Settings for an authenticated test app."""
    from app.core.config import Environment, Settings

    return Settings(
        env=Environment.test,
        clerk_issuer=TEST_ISSUER,
        clerk_jwks_url=f"{TEST_ISSUER}/.well-known/jwks.json",
        storage_root=tmp_path / "storage",
        cors_origins=["http://localhost:5173"],
        embedding_provider="fake",
        auth_test_override_enabled=False,
        database_url=_test_db_url(),
        test_database_url=_test_db_url(),
        job_queue="inline",
        # Empty allowlist unless a test supplies one: the default posture is
        # that nothing is crawlable.
        crawl_allowlist_path=tmp_path / "approved_sources.yaml",
    )


#: Pinned BGE-M3 revision. Must match `.env.example` and the Phase 1 pin.
BGE_M3_MODEL = "BAAI/bge-m3"
BGE_M3_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"


def bge_m3_weights_available() -> tuple[bool, str]:
    """Whether the pinned BGE-M3 revision can be loaded right now.

    Returns the reason as well, so a skip message names the remedy instead of
    leaving a reader to guess why a semantic test did not run. A test that
    needs the real model must skip when it is absent — never pass against the
    fake provider, which would report hash similarity as retrieval quality.
    """
    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        return (
            False,
            "sentence-transformers is not installed (pip install -e '.[embeddings-local]')",
        )

    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:  # pragma: no cover
        return False, "huggingface_hub is not installed"

    cached = try_to_load_from_cache(
        repo_id=BGE_M3_MODEL, filename="config.json", revision=BGE_M3_REVISION
    )
    if not isinstance(cached, str):
        return False, (
            f"{BGE_M3_MODEL}@{BGE_M3_REVISION[:8]} is not in the local HF cache. "
            "Run `python scripts/download_model.py` (~2.2 GB). Semantic "
            "retrieval is NOT verified without it."
        )
    return True, ""


@pytest.fixture
def real_embedding_settings(test_settings):  # type: ignore[no-untyped-def]
    """Test settings that use the real pinned BGE-M3 model.

    Only meaningful for tests marked `real_embeddings`; everything else should
    use `test_settings` and make no claim about semantics.
    """
    return test_settings.model_copy(
        update={
            "embedding_provider": "bge_m3",
            "embedding_model_name": BGE_M3_MODEL,
            "embedding_model_revision": BGE_M3_REVISION,
            "embedding_device": "cpu",
            "embedding_batch_size": 4,
            "embedding_allow_download": False,
        }
    )


def _test_db_url() -> str:
    return os.getenv(
        "AURA_TEST_DATABASE_URL",
        "postgresql+asyncpg://aura:aura_local_dev_password@localhost:5433/aura_test",
    )


# --------------------------------------------------------------------------- #
# Database availability
# --------------------------------------------------------------------------- #


def _database_reachable() -> bool:
    """Cheap TCP probe so the whole suite is not slowed by connection timeouts."""
    url = _test_db_url()
    try:
        hostport = url.split("@")[-1].split("/")[0]
        host, _, port = hostport.partition(":")
        with socket.create_connection((host, int(port or 5432)), timeout=1.5):
            return True
    except Exception:
        return False


DB_AVAILABLE = _database_reachable()

requires_db = pytest.mark.skipif(
    not DB_AVAILABLE,
    reason=(
        "test PostgreSQL is not reachable. Start it with `docker compose up -d` "
        "and run `AURA_MIGRATION_TARGET=test alembic upgrade head`."
    ),
)


# NOTE: no custom `event_loop` fixture. Redefining it is deprecated in
# pytest-asyncio 0.25 and, with function-scoped async fixtures, produced
# cross-file failures where coroutines were left unawaited. The default
# function-scoped loop is correct here.


@pytest_asyncio.fixture
async def db_engine():  # type: ignore[no-untyped-def]
    """Engine bound to the test database.

    Refuses any URL whose database name does not contain "test" — a guard
    against a mistyped environment variable pointing this at real data.
    """
    url = _test_db_url()
    database_name = url.rsplit("/", 1)[-1]
    if "test" not in database_name:
        pytest.fail(
            f"refusing to run destructive tests against database '{database_name}': "
            "the test database name must contain 'test'"
        )

    engine = create_async_engine(url, poolclass=None, echo=False)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db_connection(db_engine):  # type: ignore[no-untyped-def]
    """One connection per test, inside a transaction that is always rolled back.

    Both `db_session` and the application's own sessionmaker bind to this
    connection, so everything a test does — including commits issued by request
    handlers — is undone at teardown. Without this the API tests would leave
    rows behind and pollute each other (duplicate-URL conflicts, stale users).

    `join_transaction_mode="create_savepoint"` is what makes that work: a
    session's `commit()` releases a SAVEPOINT instead of committing the outer
    transaction, so handler code runs unmodified and still rolls back.
    """
    connection = await db_engine.connect()
    transaction = await connection.begin()
    try:
        yield connection
    finally:
        await transaction.rollback()
        await connection.close()


@pytest_asyncio.fixture
async def db_sessionmaker(db_connection):  # type: ignore[no-untyped-def]
    return async_sessionmaker(
        bind=db_connection,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )


@pytest_asyncio.fixture
async def db_session(db_sessionmaker) -> AsyncIterator[AsyncSession]:  # type: ignore[no-untyped-def]
    session = db_sessionmaker()
    try:
        yield session
    finally:
        await session.close()


# --------------------------------------------------------------------------- #
# Application + HTTP client
# --------------------------------------------------------------------------- #


@asynccontextmanager
async def _build_app_client(  # type: ignore[no-untyped-def]
    settings, jwks_document, db_connection, db_sessionmaker, job_queue=None
):
    """Build an app bound to the test's rolled-back connection.

    The app's sessionmaker is bound to the test connection, so request handlers
    commit normally but nothing survives the test.

    `job_queue`, when given, is injected before startup. Phase 2 tests use this
    to simulate a broker outage without needing a real broken Redis.
    """
    import httpx
    from asgi_lifespan import LifespanManager

    from app.core.auth import ClerkTokenVerifier
    from app.core.config import get_settings
    from app.core.security import JWKSCache
    from app.db import session as session_module
    from app.main import create_app

    get_settings.cache_clear()
    app = create_app(settings)

    session_module._engine = db_connection.engine
    session_module._sessionmaker = db_sessionmaker

    class StubJWKSCache(JWKSCache):
        """Real parsing and caching; only the HTTP fetch is replaced."""

        def __init__(self) -> None:
            super().__init__("https://stub.invalid/jwks.json", ttl_seconds=3600)
            self.fetch_count = 0

        async def _fetch(self) -> dict[str, Any]:
            self.fetch_count += 1
            return jwks_document

    stub_cache = StubJWKSCache()
    # Injected BEFORE the lifespan runs. Setting it afterwards left startup to
    # build a real verifier and attempt a live JWKS fetch, costing a ~5 s
    # network timeout in every single test's setup.
    app.state.token_verifier = ClerkTokenVerifier(settings, stub_cache)
    app.state.jwks_stub = stub_cache
    if job_queue is not None:
        app.state.job_queue = job_queue

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client

    get_settings.cache_clear()


@pytest_asyncio.fixture
async def app_client(test_settings, jwks_document, db_connection, db_sessionmaker):  # type: ignore[no-untyped-def]
    """An httpx client against the real app with a stubbed JWKS fetch."""
    async with _build_app_client(
        test_settings, jwks_document, db_connection, db_sessionmaker
    ) as client:
        yield client


@pytest.fixture
def app_client_factory(test_settings, jwks_document, db_connection, db_sessionmaker):  # type: ignore[no-untyped-def]
    """Build an app client with overrides, e.g. a deliberately broken queue."""

    def _factory(*, job_queue=None, settings=None):  # type: ignore[no-untyped-def]
        return _build_app_client(
            settings or test_settings,
            jwks_document,
            db_connection,
            db_sessionmaker,
            job_queue=job_queue,
        )

    return _factory


@pytest.fixture
def auth_headers(make_token):  # type: ignore[no-untyped-def]
    """Authorization header for a given subject."""

    def _headers(subject: str = "user_test_subject", **kwargs: Any) -> dict[str, str]:
        return {"Authorization": f"Bearer {make_token(subject, **kwargs)}"}

    return _headers


# --------------------------------------------------------------------------- #
# Synthetic fixture files — no real customer or banking data
# --------------------------------------------------------------------------- #


@pytest.fixture
def synthetic_text(tmp_path: Path) -> Path:
    path = tmp_path / "synthetic_note.txt"
    path.write_text(
        "AUra synthetic test document.\n\n"
        "This file contains no real customer or account data.\n"
        "Example product: a fictional deposit paying 7.25 percent per annum.\n\n"
        "Second paragraph for chunk boundary testing. " * 5,
        encoding="utf-8",
    )
    return path


@pytest.fixture
def synthetic_hindi_text(tmp_path: Path) -> Path:
    """Devanagari content, to prove encoding and NFC normalisation survive."""
    path = tmp_path / "synthetic_hindi.txt"
    path.write_text(
        "यह एक परीक्षण दस्तावेज़ है। इसमें कोई वास्तविक ग्राहक डेटा नहीं है।\n"
        "काल्पनिक जमा योजना पर ब्याज दर 7.25 प्रतिशत है।\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def synthetic_csv(tmp_path: Path) -> Path:
    path = tmp_path / "synthetic_rates.csv"
    path.write_text(
        "product,tenure_months,rate_percent\n"
        "fictional_savings,0,3.00\n"
        "fictional_fd,12,7.25\n"
        "fictional_fd,24,7.50\n"
        "fictional_rd,36,7.75\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def synthetic_pdf(tmp_path: Path) -> Path:
    """A minimal valid single-page PDF with a real text layer.

    Handwritten rather than generated by a library, so the test suite needs no
    PDF writer dependency.
    """
    path = tmp_path / "synthetic_doc.pdf"
    content = (
        b"BT /F1 12 Tf 72 720 Td (AUra synthetic PDF page one.) Tj ET\n"
        b"BT /F1 12 Tf 72 700 Td (No real customer data appears here.) Tj ET\n"
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"

    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n" f"startxref\n{xref_at}\n%%EOF\n"
    ).encode()

    path.write_bytes(bytes(out))
    return path


def _build_pdf(path: Path, lines: list[str], *, info: bytes | None = None) -> Path:
    """Write a minimal single-page PDF whose text layer is `lines`.

    Handwritten for the same reason as `synthetic_pdf`: no PDF-writing
    dependency, and the byte layout stays inspectable when a test fails.
    """
    body = b""
    y = 740
    for line in lines:
        escaped = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        body += f"BT /F1 11 Tf 72 {y} Td ({escaped}) Tj ET\n".encode()
        y -= 18

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(body)).encode() + b" >>\nstream\n" + body + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    if info is not None:
        objects.append(info)

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"

    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        out += f"{offset:010d} 00000 n \n".encode()

    trailer = f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R"
    if info is not None:
        trailer += f" /Info {len(objects)} 0 R"
    trailer += f" >>\nstartxref\n{xref_at}\n%%EOF\n"
    out += trailer.encode()

    path.write_bytes(bytes(out))
    return path


@pytest.fixture
def structured_pdf(tmp_path: Path) -> Path:
    """A synthetic fee schedule: headings, a table and a footnote condition.

    Entirely fictional. The figures are invented and the product names are
    deliberately generic so nothing here can be mistaken for real bank data.
    """
    return _build_pdf(
        tmp_path / "structured_doc.pdf",
        [
            "SCHEDULE OF CHARGES",
            "Revised w.e.f. 01.04.2026",
            "1. Savings Account",
            "Service                 Charge        Waiver",
            "Duplicate statement     100           Senior citizens",
            "Cheque book (25 leaves) 150           First book free",
            "* All charges are exclusive of applicable taxes.",
            "2. Debit Cards",
            "The classic debit card carries an annual fee of 199.",
        ],
        info=b"<< /Title (Synthetic Schedule of Charges) /Author (AUra Test Fixture) >>",
    )


@pytest.fixture
def synthetic_png(tmp_path: Path) -> Path:
    from PIL import Image

    path = tmp_path / "synthetic_image.png"
    Image.new("RGB", (64, 32), color=(255, 255, 255)).save(path, "PNG")
    return path


@pytest.fixture
def synthetic_wav(tmp_path: Path) -> Path:
    """A valid, silent 0.1 s WAV. Real container, no speech."""
    import struct
    import wave

    path = tmp_path / "synthetic_audio.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(struct.pack("<1600h", *([0] * 1600)))
    return path


def _ffmpeg_available() -> bool:
    import shutil

    return shutil.which("ffmpeg") is not None


def _speech_wav(destination: Path) -> bool:
    """Synthesise an English speech clip using the OS text-to-speech voice.

    Real speech is needed to test transcription for real; silence proves
    nothing. Windows SAPI is used because it is already present, so the suite
    needs no audio asset committed to the repository and no download.

    Returns False when no TTS voice is available, so callers can skip rather
    than fail — a missing voice is an environment fact.
    """
    import subprocess

    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.SetOutputToWaveFile('{destination}'); "
        "$s.Rate = -1; "
        "$s.Speak('The annual debit card fee is one hundred and ninety nine rupees. "
        "Senior citizens are exempt from this charge.'); "
        "$s.Dispose()"
    )
    try:
        # Fixed argument list, no shell, no user input: the only variable
        # part is a path this process just created under tmp_path.
        subprocess.run(  # noqa: S603
            ["powershell", "-NoProfile", "-Command", script],  # noqa: S607
            check=True,
            capture_output=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return destination.is_file() and destination.stat().st_size > 1024


@pytest.fixture(scope="session")
def media_fixtures(tmp_path_factory) -> dict[str, Path]:
    """Real encoded media in several containers, built once per session.

    Transcoding is slow enough that per-test construction would dominate the
    suite, and these files are read-only.
    """
    import subprocess

    if not _ffmpeg_available():
        pytest.skip("ffmpeg is not installed; media fixtures cannot be built")

    root = tmp_path_factory.mktemp("media")
    wav = root / "speech.wav"
    if not _speech_wav(wav):
        pytest.skip("no system text-to-speech voice is available to build a speech fixture")

    def run(args: list[str]) -> None:
        # Test fixture only. Arguments are literals from this file plus
        # tmp_path filenames; nothing here comes from a request.
        subprocess.run(  # noqa: S603
            ["ffmpeg", "-y", "-loglevel", "error", *args],  # noqa: S607
            check=True,
            capture_output=True,
        )

    files = {
        "wav": wav,
        "mp3": root / "speech.mp3",
        "m4a": root / "speech.m4a",
        "flac": root / "speech.flac",
        "ogg": root / "speech.ogg",
        "webm": root / "speech_audio.webm",
        "mp4": root / "speech_video.mp4",
        "mov": root / "speech_video.mov",
        "mkv": root / "speech_video.mkv",
        "silent_mp4": root / "silent.mp4",
    }

    run(["-i", str(wav), "-c:a", "libmp3lame", str(files["mp3"])])
    run(["-i", str(wav), "-c:a", "aac", "-b:a", "64k", str(files["m4a"])])
    run(["-i", str(wav), "-c:a", "flac", str(files["flac"])])
    run(["-i", str(wav), "-c:a", "libvorbis", str(files["ogg"])])
    run(["-i", str(wav), "-c:a", "libopus", str(files["webm"])])
    run(
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x240:d=12",
            "-i",
            str(wav),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            "-shortest",
            str(files["mp4"]),
        ]
    )
    # MOV and MKV carry the same audio in different containers, so the demux
    # path is exercised per container rather than per codec.
    for key, audio_codec in (("mov", "aac"), ("mkv", "libvorbis")):
        run(
            [
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=320x240:d=12",
                "-i",
                str(wav),
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-c:a",
                audio_codec,
                "-shortest",
                str(files[key]),
            ]
        )
    run(
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x120:d=3",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(files["silent_mp4"]),
        ]
    )
    return files


@pytest.fixture
def owner_ids() -> tuple[uuid.UUID, uuid.UUID]:
    return uuid.uuid4(), uuid.uuid4()
