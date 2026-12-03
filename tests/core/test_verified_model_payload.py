"""Verify the bounded model-read contract using inert data and ordinary streams."""

from io import BytesIO
from uuid import uuid4

import pytest

from taqamind.core.automl.candidate_bundle import read_verified_model_payload
from taqamind.core.interfaces.artifacts import calculate_bytes_sha256
from taqamind.core.interfaces.candidates import CandidateModelReference
from taqamind.core.interfaces.storage import ArtifactIntegrityError


class ObservedStream(BytesIO):
    def __init__(self, payload: bytes, chunk_size: int | None = None) -> None:
        super().__init__(payload)
        self.chunk_size = chunk_size
        self.requests: list[int] = []

    def read(self, size: int = -1) -> bytes:
        assert size > 0
        self.requests.append(size)
        return super().read(min(size, self.chunk_size) if self.chunk_size else size)


def reference_for(payload: bytes) -> CandidateModelReference:
    return CandidateModelReference(
        factory_id=uuid4(),
        execution_id=uuid4(),
        candidate_id=uuid4(),
        content_sha256=calculate_bytes_sha256(payload),
        size_bytes=len(payload),
    )


@pytest.mark.parametrize("chunk_size", [None, 4], ids=["regular-read", "short-reads"])
def test_verified_model_payload_returns_the_matching_snapshot(chunk_size: int | None) -> None:
    payload = b"known benign bytes"
    reference = reference_for(payload)
    stream = ObservedStream(payload, chunk_size)
    snapshot = read_verified_model_payload(stream, reference=reference)
    assert type(snapshot) is bytes
    assert snapshot == payload
    assert stream.requests[0] == reference.size_bytes + 1
    assert stream.tell() == reference.size_bytes
    assert not stream.closed


@pytest.mark.parametrize(
    ("observed", "error"),
    [
        (b"benign", "size"),
        (b"expected benign bytes plus trailing data", "size"),
        (b"different benign bytes", "SHA-256"),
    ],
    ids=["short", "excess", "same-length-digest-mismatch"],
)
def test_verified_model_payload_rejects_mismatched_integrity(observed: bytes, error: str) -> None:
    reference = reference_for(b"expected benign bytes!")
    stream = ObservedStream(observed)
    with pytest.raises(ArtifactIntegrityError, match=error):
        read_verified_model_payload(stream, reference=reference)
    assert stream.requests[0] == reference.size_bytes + 1
    assert stream.tell() <= reference.size_bytes + 1
