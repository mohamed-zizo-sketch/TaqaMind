"""Immutable snapshots captured by a host-controlled ML issuance boundary."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime

from taqamind.analytics.prediction_consumer import IssuedPrediction
from taqamind.core.interfaces.prediction import PredictionBatchResult
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint

from .contracts import IssuanceEvidence, IssuedRowReference, fingerprint, utc


@dataclass(frozen=True, slots=True)
class PredictionIssuance:
    """Capture the complete producer batch and host issue evidence as immutable bytes.

    Capture is for the trusted producer integration. A constructed snapshot and a digest
    cannot authenticate an issuer. Only the configured host resolver supplies this object.
    """

    issuer_id: str
    issued_at: datetime
    synthetic_reference: bool
    execution_scope: str
    receipt_sha256: str
    _payload: bytes

    @staticmethod
    def _check_origin(execution_scope: str, synthetic_reference: bool) -> None:
        if execution_scope == "synthetic_engineering" and not synthetic_reference:
            raise ValueError("SYNTHETIC_EXECUTION_REQUIRES_SYNTHETIC_ORIGIN")

    @staticmethod
    def _digest(
        issuer_id: str,
        issued_at: datetime,
        synthetic_reference: bool,
        execution_scope: str,
        payload_sha256: str,
    ) -> str:
        return fingerprint(
            "prediction_issuance",
            {
                "issuer_id": issuer_id,
                "issued_at": issued_at,
                "synthetic_reference": synthetic_reference,
                "execution_scope": execution_scope,
                "payload_sha256": payload_sha256,
            },
        )

    @classmethod
    def capture(
        cls,
        source: IssuedPrediction,
        *,
        issuer_id: str,
        issued_at: datetime,
        synthetic_reference: bool,
    ) -> PredictionIssuance:
        """Called by the host when it receives the original ML producer result."""
        if not isinstance(source, IssuedPrediction) or not isinstance(
            source.result, PredictionBatchResult
        ):
            raise ValueError("INVALID_PRODUCER_RESULT")
        if source.execution_scope not in {"authorized_waste", "synthetic_engineering"}:
            raise ValueError("INVALID_PRODUCER_EXECUTION_SCOPE")
        if (
            type(synthetic_reference) is not bool
            or not isinstance(issuer_id, str)
            or not issuer_id.strip()
        ):
            raise ValueError("INVALID_ISSUER_EVIDENCE")
        cls._check_origin(source.execution_scope, synthetic_reference)
        instant = utc(issued_at)
        payload = source.result.model_dump_json(warnings="error").encode("utf-8")
        batch = PredictionBatchResult.model_validate_json(payload)
        if instant < batch.timing.finished_at:
            raise ValueError("ISSUANCE_PRECEDES_PRODUCER_COMPLETION")
        payload_sha = hashlib.sha256(payload).hexdigest()
        digest = cls._digest(
            issuer_id, instant, synthetic_reference, source.execution_scope, payload_sha
        )
        return cls(issuer_id, instant, synthetic_reference, source.execution_scope, digest, payload)

    def resolve(self) -> tuple[IssuedPrediction, IssuanceEvidence]:
        """Verify the immutable snapshot and derive row IDs directly from its ML result."""
        if (
            type(self.synthetic_reference) is not bool
            or not isinstance(self.issuer_id, str)
            or not self.issuer_id.strip()
            or self.execution_scope not in {"authorized_waste", "synthetic_engineering"}
            or not isinstance(self._payload, bytes)
        ):
            raise ValueError("INVALID_ISSUER_EVIDENCE")
        self._check_origin(self.execution_scope, self.synthetic_reference)
        instant = utc(self.issued_at)
        payload_sha = hashlib.sha256(self._payload).hexdigest()
        if self.receipt_sha256 != self._digest(
            self.issuer_id, instant, self.synthetic_reference, self.execution_scope, payload_sha
        ):
            raise ValueError("ISSUANCE_SNAPSHOT_MISMATCH")
        batch = PredictionBatchResult.model_validate_json(self._payload)
        if instant < batch.timing.finished_at:
            raise ValueError("ISSUANCE_PRECEDES_PRODUCER_COMPLETION")
        if self.execution_scope == "authorized_waste":
            issued = IssuedPrediction(batch, "authorized_waste")
        else:
            issued = IssuedPrediction(batch, "synthetic_engineering")
        return issued, IssuanceEvidence(
            issuer_id=self.issuer_id,
            issued_at=instant,
            producer_finished_at=utc(batch.timing.finished_at),
            synthetic_reference=self.synthetic_reference,
            receipt_sha256=self.receipt_sha256,
            payload_sha256=payload_sha,
            prediction_id=batch.prediction_id,
            prediction_execution_id=batch.context.execution_id,
            model=batch.model,
            contract_sha256=calculate_contract_fingerprint(batch.contract),
            request_revision_id=batch.context.dataset_revision_id,
            engineered_revision_id=batch.input_artifact.metadata.revision_id,
            cutoff=batch.contract.prediction_context.prediction_stage.value,
            rows=tuple(
                IssuedRowReference(row.row_position, row.observation_id, row.record_id, row.status)
                for row in batch.predictions
            ),
        )
