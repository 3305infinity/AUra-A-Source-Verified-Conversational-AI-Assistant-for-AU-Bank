"""Identity collision regression tests — the direct inverse of Phase 0 SEC-02.

Cook_GPT derived its tenant key with `sanitize_index_name`, which lower-cased
the identity and replaced punctuation. That collapsed four distinct Clerk
subjects onto one Pinecone index:

    'user_abc' -> 'user-abc-index'
    'user.abc' -> 'user-abc-index'
    'user-abc' -> 'user-abc-index'
    'USER_ABC' -> 'user-abc-index'

Colliding tenants shared a document store and could read, query and delete each
other's data.

The Phase 0 audit locked that behaviour into three passing characterization
tests (`audit/tests/test_utils_characterization.py::TestSanitizeIndexNameKnownDefects`)
and recorded that Phase 1 must make them fail. These tests are their inverse:
the four subjects must produce four distinct users, and must stay isolated.
"""

from __future__ import annotations

import pytest

from app.repositories.users import UserRepository
from tests.conftest import TEST_ISSUER, requires_db

pytestmark = [requires_db]

# The exact four cases named in the Phase 1 brief and in SECURITY_AUDIT.md.
COLLISION_CASES = ["user_abc", "user.abc", "user-abc", "USER_ABC"]


class TestIdentityKeysRemainDistinct:
    async def test_four_collision_cases_create_four_distinct_users(self, db_session):
        repo = UserRepository(db_session)

        users = []
        for subject in COLLISION_CASES:
            users.append(await repo.get_or_create(TEST_ISSUER, subject))
        await db_session.flush()

        ids = {user.id for user in users}
        assert len(ids) == 4, (
            "the four Phase 0 collision cases must map to four distinct users; "
            f"got {len(ids)} unique ids"
        )

        subjects = [user.auth_subject for user in users]
        assert subjects == COLLISION_CASES, (
            "subjects must be stored byte-for-byte as issued, with no case "
            f"folding or punctuation substitution; got {subjects}"
        )

    @pytest.mark.parametrize("subject", COLLISION_CASES)
    async def test_subject_is_stored_verbatim(self, db_session, subject):
        repo = UserRepository(db_session)
        user = await repo.get_or_create(TEST_ISSUER, subject)
        await db_session.flush()

        assert user.auth_subject == subject
        assert user.auth_subject != subject.lower() or subject == subject.lower()

    async def test_lookup_is_case_sensitive(self, db_session):
        """`USER_ABC` must not resolve to the row created for `user_abc`."""
        repo = UserRepository(db_session)
        lower = await repo.get_or_create(TEST_ISSUER, "user_abc")
        await db_session.flush()

        found = await repo.get_by_identity(TEST_ISSUER, "USER_ABC")
        assert found is None or found.id != lower.id

    async def test_same_subject_different_issuer_is_a_different_user(self, db_session):
        """The identity key is (issuer, subject), not subject alone.

        Two Clerk instances can legitimately issue the same subject string.
        """
        repo = UserRepository(db_session)
        first = await repo.get_or_create("https://issuer-one.example", "user_abc")
        second = await repo.get_or_create("https://issuer-two.example", "user_abc")
        await db_session.flush()

        assert first.id != second.id

    async def test_repeat_lookup_returns_same_user(self, db_session):
        """get_or_create must be idempotent, not create duplicates."""
        repo = UserRepository(db_session)
        first = await repo.get_or_create(TEST_ISSUER, "user_idempotent")
        await db_session.flush()
        second = await repo.get_or_create(TEST_ISSUER, "user_idempotent")
        await db_session.flush()

        assert first.id == second.id


class TestNoNormalisationInAuthLayer:
    """Guards the code path, not just the database."""

    @pytest.mark.parametrize("subject", COLLISION_CASES)
    def test_authenticated_identity_preserves_subject(self, subject):
        from app.core.auth import AuthenticatedIdentity

        identity = AuthenticatedIdentity(issuer=TEST_ISSUER, subject=subject)
        assert identity.subject == subject
        assert identity.identity_key == (TEST_ISSUER, subject)

    def test_identity_keys_differ_for_all_four_cases(self):
        from app.core.auth import AuthenticatedIdentity

        keys = {
            AuthenticatedIdentity(issuer=TEST_ISSUER, subject=s).identity_key
            for s in COLLISION_CASES
        }
        assert len(keys) == 4

    def test_log_id_is_hashed_not_raw(self):
        """SEC-10: the subject must not appear in logs."""
        from app.core.auth import AuthenticatedIdentity

        identity = AuthenticatedIdentity(issuer=TEST_ISSUER, subject="user_secret_id")
        assert "user_secret_id" not in identity.log_id
        assert identity.log_id.startswith("sha256:")
        # repr() is overridden so an accidental log of the object is safe too.
        assert "user_secret_id" not in repr(identity)

    def test_distinct_subjects_hash_distinctly(self):
        from app.core.auth import AuthenticatedIdentity

        log_ids = {
            AuthenticatedIdentity(issuer=TEST_ISSUER, subject=s).log_id for s in COLLISION_CASES
        }
        assert len(log_ids) == 4


class TestNoSanitiseHelperWasCarriedForward:
    """Phase 0 MIGRATION_MAP.md: `sanitize_index_name` must not be ported."""

    def test_no_sanitize_index_name_anywhere_in_app(self):
        from pathlib import Path

        app_root = Path(__file__).resolve().parents[2] / "apps" / "api" / "app"
        offenders = [
            path.relative_to(app_root)
            for path in app_root.rglob("*.py")
            if "sanitize_index_name" in path.read_text(encoding="utf-8")
        ]
        assert not offenders, (
            "sanitize_index_name is the Phase 0 SEC-02 defect and must not exist "
            f"in AUra; found in: {offenders}"
        )
