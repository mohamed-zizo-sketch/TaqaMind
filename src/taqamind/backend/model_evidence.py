"""Versioned custody projection of an actual evaluated local scientific model."""

from __future__ import annotations

import base64
import hashlib
import zlib
from typing import Literal

from pydantic import model_validator

from taqamind.backend.contracts import Contract, Digest
from taqamind.core.contracts import DatasetContract
from taqamind.core.interfaces import DatasetArtifact
from taqamind.core.interfaces.evaluation import FinalEvaluationResult
from taqamind.core.interfaces.model_registry import ModelRegistryEntry, ModelStatus
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint

EVIDENCE_FIELD = "local_bakery_evaluation_v1"
MAX_PACKED_EVALUATION = 40_000
MAX_EVALUATION_BYTES = 200_000


class ModelEvidence(Contract):
    profile: Literal["synthetic_bakery_initial","confirmed_bakery_local_v1"] = "synthetic_bakery_initial"
    contract: DatasetContract
    entry: ModelRegistryEntry
    evaluation: FinalEvaluationResult
    sha256: Digest
    training_artifact: DatasetArtifact
    training_lineage: str

    @staticmethod
    def evaluation_bytes(evaluation: FinalEvaluationResult) -> bytes:
        return evaluation.model_dump_json(warnings="error").encode("utf-8")

    @model_validator(mode="after")
    def verify(self) -> ModelEvidence:
        if (
            self.entry.status != ModelStatus.VALIDATED
            or self.training_artifact.metadata.factory_id != self.entry.version.scope.factory_id
            or self.entry.version.contract_sha256 != calculate_contract_fingerprint(self.contract)
            or self.sha256 != hashlib.sha256(self.evaluation_bytes(self.evaluation)).hexdigest()
        ):
            raise ValueError("Model evidence does not match its evaluated candidate")
        self.entry.validate_evaluation(self.evaluation)
        return self

    def encode(self) -> str:
        raw = self.model_dump_json().encode()
        if len(raw) > MAX_EVALUATION_BYTES:
            raise ValueError("Evaluation evidence exceeded its bounded projection")
        encoded = base64.b64encode(zlib.compress(raw)).decode("ascii")
        if len(encoded) > MAX_PACKED_EVALUATION:
            raise ValueError("Evaluation evidence exceeded the storage bound")
        return encoded

    @classmethod
    def decode(cls, value: object) -> ModelEvidence:
        if not isinstance(value, str) or len(value) > MAX_PACKED_EVALUATION:
            raise ValueError("No supported verified evaluation evidence")
        try:
            stream = zlib.decompressobj()
            raw = stream.decompress(
                base64.b64decode(value, validate=True), MAX_EVALUATION_BYTES + 1
            )
        except (ValueError, zlib.error) as exc:
            raise ValueError("Invalid evaluation evidence") from exc
        if not stream.eof or stream.unused_data or len(raw) > MAX_EVALUATION_BYTES:
            raise ValueError("Invalid evaluation evidence extent")
        return cls.model_validate_json(raw)
