"""Fast unit tests for DB-WP02 cryptographic, catalog, redaction, and local storage contracts."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from taqamind.core.persistence import (
    Argon2PasswordHasher,
    AuthSessionRecord,
    AuthTokenRecord,
    IssuedAuthToken,
    IssuedSession,
    LocalIsolatedArtifactStore,
    PersistenceError,
    ScientificCatalogReconciler,
    SessionTokenService,
    redact_audit_metadata,
)


def test_argon2id_password_hashing_and_verification() -> None:
    hasher = Argon2PasswordHasher()
    encoded = hasher.hash_password("Industrial-Secret-Passphrase-98!")

    assert encoded.startswith("$argon2id$")
    assert hasher.verify_password(encoded, "Industrial-Secret-Passphrase-98!") is True
    assert hasher.verify_password(encoded, "wrong-password") is False
    assert hasher.needs_rehash(encoded) is False


def test_session_token_service_and_masked_dto_repr() -> None:
    raw = SessionTokenService.generate_token()
    assert isinstance(raw, str)
    assert len(raw) >= 32
    digest = SessionTokenService.hash_token(raw)
    assert isinstance(digest, bytes)
    assert len(digest) == 32
    assert digest == hashlib.sha256(raw.encode("utf-8")).digest()

    assert SessionTokenService.hash_optional_metadata(None) is None
    assert SessionTokenService.hash_optional_metadata("   ") is None
    ua_digest = SessionTokenService.hash_optional_metadata("TaqaMind-CLI/1.0")
    assert isinstance(ua_digest, bytes) and len(ua_digest) == 32

    now = datetime.now(UTC)
    sess = IssuedSession(
        session=AuthSessionRecord(
            session_id=uuid4(),
            user_id=uuid4(),
            active_organization_id=uuid4(),
            created_at=now,
            last_seen_at=now,
            expires_at=now,
            revoked_at=None,
        ),
        raw_token=raw,
    )
    tok = IssuedAuthToken(
        token=AuthTokenRecord(
            token_id=uuid4(),
            user_id=uuid4(),
            organization_id=None,
            token_purpose="email_verify",
            token_family_id=None,
            expires_at=now,
            consumed_at=None,
            created_at=now,
        ),
        raw_token=raw,
    )
    assert raw not in repr(sess)
    assert "raw_token='***'" in repr(sess)
    assert raw not in repr(tok)
    assert "raw_token='***'" in repr(tok)


def test_scientific_catalog_reconciler_collects_exact_three_sectors() -> None:
    processes, tasks = ScientificCatalogReconciler.collect_authoritative_catalog()

    sectors = {p.sector_code for p in processes}
    assert sectors == {"textile", "iron_manufacturing", "food_beverage"}
    assert len(processes) == 8
    assert len(tasks) == 16

    # Composite task key (sector_code, process_code, task_id) preserves both bakery & dairy tasks.
    shared_waste = [
        (t.sector_code, t.process_code, t.task_id)
        for t in tasks
        if t.task_id == "pre_production_waste_kg"
    ]
    assert sorted(shared_waste) == [
        ("food_beverage", "bakery", "pre_production_waste_kg"),
        ("food_beverage", "dairy", "pre_production_waste_kg"),
    ]


def test_local_isolated_artifact_store_admission_scan_delete_and_traversal_guards(
    tmp_path,
) -> None:
    store = LocalIsolatedArtifactStore(tmp_path)

    payload = b"column_a,column_b\n10.5,22.0\n"
    staged_path = store.write_staged_blob(
        storage_bucket="industrial-artifacts",
        storage_key="org1/fac1/dataset.csv",
        storage_generation=1,
        content=payload,
    )
    assert staged_path.is_file()
    assert staged_path.read_bytes() == payload

    clean_res = store.verify_and_scan_blob(
        storage_bucket="industrial-artifacts",
        storage_key="org1/fac1/dataset.csv",
        storage_generation=1,
    )
    assert clean_res.scan_status == "clean"
    assert clean_res.verified_byte_size == len(payload)
    assert clean_res.verified_sha256 == hashlib.sha256(payload).hexdigest()
    assert len(clean_res.scanner_attestation_sha256) == 64

    quarantine_res = store.verify_and_scan_blob(
        storage_bucket="industrial-artifacts",
        storage_key="org1/fac1/dataset.csv",
        storage_generation=1,
        quarantine_if_contains=b"column_a",
    )
    assert quarantine_res.scan_status == "quarantined"

    assert (
        store.delete_blob_generation(
            storage_bucket="industrial-artifacts",
            storage_key="org1/fac1/dataset.csv",
            storage_generation=1,
        )
        is True
    )
    assert (
        store.delete_blob_generation(
            storage_bucket="industrial-artifacts",
            storage_key="org1/fac1/dataset.csv",
            storage_generation=1,
        )
        is False
    )

    for bad_bucket, bad_key in (
        ("../escape", "a/b.csv"),
        ("good-bucket", "../escape.csv"),
        ("good-bucket", "/abs/path.csv"),
        ("good-bucket", r"win\back\slash.csv"),
        ("bad/bucket", "a/b.csv"),
    ):
        with pytest.raises(ValueError):
            store.resolve_generation_path(
                storage_bucket=bad_bucket,
                storage_key=bad_key,
                storage_generation=1,
            )


def test_local_isolated_artifact_store_refuses_overwrite_and_production_env(
    tmp_path, monkeypatch
) -> None:
    store = LocalIsolatedArtifactStore(tmp_path / "isolated")
    store.write_staged_blob(
        storage_bucket="industrial-artifacts",
        storage_key="org1/fac1/gen1.csv",
        storage_generation=1,
        content=b"row1\n",
    )
    with pytest.raises(PersistenceError, match="overwrite"):
        store.write_staged_blob(
            storage_bucket="industrial-artifacts",
            storage_key="org1/fac1/gen1.csv",
            storage_generation=1,
            content=b"overwrite\n",
        )

    monkeypatch.setenv("TAQAMIND_ENV", "production")
    with pytest.raises(PersistenceError, match="production"):
        LocalIsolatedArtifactStore(tmp_path / "prod-disallowed")


def test_audit_metadata_redaction_removes_secrets_recursively() -> None:
    raw = {
        "factory_code": "FAC-01",
        "password": "plain-secret-value",
        "nested": {
            "raw_token": "tok-12345",
            "authorization": "Bearer xyz",
            "hmac_secret": "deadbeef",
            "safe_count": 7,
        },
        "items": [
            {"api_key": "k-secret", "label": "weaving"},
            {"ctx_mac": "mac-value"},
        ],
    }
    redacted = redact_audit_metadata(raw)
    assert redacted["factory_code"] == "FAC-01"
    assert redacted["password"] == "[REDACTED]"
    assert redacted["nested"]["raw_token"] == "[REDACTED]"
    assert redacted["nested"]["authorization"] == "[REDACTED]"
    assert redacted["nested"]["hmac_secret"] == "[REDACTED]"
    assert redacted["nested"]["safe_count"] == 7
    assert redacted["items"][0]["api_key"] == "[REDACTED]"
    assert redacted["items"][0]["label"] == "weaving"
    assert redacted["items"][1]["ctx_mac"] == "[REDACTED]"
