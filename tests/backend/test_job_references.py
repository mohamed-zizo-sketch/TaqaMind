import base64
import json
from uuid import UUID, uuid4

import pytest

from taqamind.backend.postgres_jobs import JobReference
from taqamind.backend.services import BackendError

LEGACY = b"L" * 32
FIRST = b"A" * 32
SECOND = b"B" * 32


def keyring(path, active, keys, *, legacy=True):
    path.write_text(
        json.dumps(
            {
                "active": active,
                "keys": {name: base64.b64encode(key).decode() for name, key in keys.items()},
                "accept_legacy_request_key": legacy,
            }
        ),
        encoding="utf-8",
    )
    return JobReference.from_keyring_file(str(path), request_key=LEGACY)


def test_reference_rotation_preserves_legacy_and_replicas(tmp_path):
    path = tmp_path / "synthetic-keyring.json"
    scope = (uuid4(), uuid4())
    legacy_ref = JobReference(LEGACY).encode(42, *scope)
    prepared = keyring(path, "legacy_request", {"first": FIRST})
    assert prepared.encode(42, *scope) == legacy_ref
    activated = keyring(path, "first", {"first": FIRST})
    first_ref = activated.encode(42, *scope)
    assert first_ref != legacy_ref
    assert prepared.decode(first_ref, *scope) == 42
    prepared_second = keyring(path, "first", {"first": FIRST, "second": SECOND})
    rotated = keyring(path, "second", {"first": FIRST, "second": SECOND})
    restarted = JobReference.from_keyring_file(str(path), request_key=LEGACY)
    second_ref = rotated.encode(42, *scope)
    assert restarted.encode(42, *scope) == second_ref
    assert prepared_second.decode(second_ref, *scope) == 42
    assert [rotated.decode(ref, *scope) for ref in (legacy_ref, first_ref, second_ref)] == [42] * 3
    retired = keyring(path, "second", {"second": SECOND}, legacy=False)
    assert retired.decode(second_ref, *scope) == 42
    for ref in (legacy_ref, first_ref):
        with pytest.raises(BackendError) as rejected:
            retired.decode(ref, *scope)
        assert rejected.value.status == 404


def test_reference_scope_substitution_and_corruption_fail_closed():
    references = JobReference(FIRST, previous_keys=(SECOND,))
    org, factory = uuid4(), uuid4()
    reference = references.encode(2**63 - 1, org, factory)
    assert references.decode(reference, org, factory) == 2**63 - 1
    for candidate, organization, location in (
        (reference, uuid4(), factory),
        (reference, org, uuid4()),
        (UUID(int=reference.int ^ 1), org, factory),
    ):
        with pytest.raises(BackendError) as rejected:
            references.decode(candidate, organization, location)
        assert rejected.value.status == 404


@pytest.mark.parametrize(
    "source",
    ["null", '{"active":"secret","active":"second"}', '{"active":"secret","keys":[]}'],
)
def test_keyring_error_never_echoes_configuration(tmp_path, source):
    path = tmp_path / "synthetic-keyring.json"
    path.write_text(source, encoding="utf-8")
    with pytest.raises(ValueError, match="^Invalid job reference keyring configuration$"):
        JobReference.from_keyring_file(str(path), request_key=LEGACY)
