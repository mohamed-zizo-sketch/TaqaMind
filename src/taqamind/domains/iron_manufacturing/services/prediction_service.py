"""Strict train-once / predict-many prediction service for iron_manufacturing.

Architectural invariant:
    This module NEVER imports or calls any training service, AutoML trainer,
    or sklearn `fit` / `fit_transform` / `partial_fit` routine.
    If no compatible ACTIVE model exists for `(factory_id, domain, process, task_id)`,
    prediction returns a clear BLOCKED outcome and NEVER starts training.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pandas as pd

from taqamind.core.contracts import (
    DatasetContract,
    DatasetPurpose,
    IndustrialTaskContract,
    ValidationReport,
)
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.data_access import ActiveModelProvider
from taqamind.core.interfaces.dataset_registry import (
    DatasetRegistry,
    RecordLineageRegistry,
)
from taqamind.core.interfaces.ml import PredictionEngine
from taqamind.core.interfaces.model_registry import ModelScope
from taqamind.core.interfaces.prediction import PredictionBatchResult, PredictionStatus
from taqamind.core.interfaces.processing import (
    ColumnMapper,
    DataCleaner,
    DataIngestion,
    FeatureEngineer,
    SemanticValidator,
)
from taqamind.core.interfaces.storage import DatasetArtifactStorage
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.workflow import DatasetPreparationBlocked, _identity
from taqamind.domains.iron_manufacturing._core_compat import (
    calculate_authoritative_contract_sha256,
)
from taqamind.domains.iron_manufacturing.common.normalization import (
    read_bounded_csv_bytes,
    safe_export_csv,
)
from taqamind.domains.iron_manufacturing.services._shared import (
    build_mapping_approval,
    compose_iron_core,
    stage_raw_csv_artifact,
)
from taqamind.domains.iron_manufacturing.services.lineage_service import (
    build_record_scope,
)
from taqamind.domains.iron_manufacturing.services.lineage_service import (
    read_artifact_df as _read_artifact_df,
)


@dataclass(frozen=True)
class PredictionOutcome:
    """Structured prediction outcome including blocked reasons and record provenance."""

    status: str  # "succeeded" | "partial" | "blocked" | "rejected"
    execution_id: UUID | None
    model_version_id: UUID | None
    model_version_number: int | None
    model_artifact_sha256: str | None
    batch_result: PredictionBatchResult | None
    validation_report: ValidationReport | None
    previously_known_record_count: int
    new_record_count: int
    blocked_reason: str | None
    output_csv_path: Path | None
    warnings: tuple[str, ...] = ()

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "execution_id": str(self.execution_id) if self.execution_id else None,
            "model_version_id": str(self.model_version_id) if self.model_version_id else None,
            "model_version_number": self.model_version_number,
            "model_artifact_sha256": self.model_artifact_sha256,
            "previously_known_record_count": self.previously_known_record_count,
            "new_record_count": self.new_record_count,
            "successful_predictions": (
                self.batch_result.successful_count if self.batch_result else 0
            ),
            "rejected_predictions": (self.batch_result.rejected_count if self.batch_result else 0),
            "target_name": self.batch_result.target_name if self.batch_result else None,
            "target_unit": self.batch_result.target_unit if self.batch_result else None,
            "blocked_reason": self.blocked_reason,
            "output_csv_path": str(self.output_csv_path) if self.output_csv_path else None,
            "warnings": list(self.warnings),
        }


class IronPredictionService:
    """Executes inference against a persisted ACTIVE model via Shared Core workflow."""

    def __init__(
        self,
        *,
        core: CorePlatformServices | None = None,
        dataset_storage: DatasetArtifactStorage,
        dataset_registry: DatasetRegistry,
        lineage_registry: RecordLineageRegistry,
        active_model_provider: ActiveModelProvider,
        ingestion: DataIngestion,
        column_mapper: ColumnMapper,
        semantic_validator: SemanticValidator,
        data_cleaner: DataCleaner,
        feature_engineer: FeatureEngineer,
        prediction_engine: PredictionEngine,
        column_overrides: dict[str, str] | None = None,
        unit_overrides: dict[str, str] | None = None,
    ) -> None:
        self._core = core
        self._dataset_storage = dataset_storage
        self._dataset_registry = dataset_registry
        self._lineage_registry = lineage_registry
        self._active_model_provider = active_model_provider
        self._ingestion = ingestion
        self._column_mapper = column_mapper
        self._semantic_validator = semantic_validator
        self._data_cleaner = data_cleaner
        self._feature_engineer = feature_engineer
        self._prediction_engine = prediction_engine
        self._column_overrides = dict(column_overrides or {})
        self._unit_overrides = dict(unit_overrides or {})

    def predict_csv(
        self,
        *,
        factory_id: UUID,
        task: IndustrialTaskContract,
        csv_path: Path | str,
        approved_by: str = "factory_operator",
        confirm_all_proposed_mappings: bool = False,
        confirmed_source_columns: tuple[str, ...] = (),
        output_csv_path: Path | str | None = None,
    ) -> PredictionOutcome:
        """Predict waste quantities using the factory's existing ACTIVE model (zero fit)."""
        contract: DatasetContract = task.dataset_contract
        scope = ModelScope(
            factory_id=factory_id,
            domain=contract.domain,
            process=contract.process,
            task_id=task.task_id,
        )

        active_entry = self._active_model_provider.get_active(scope=scope)
        if active_entry is None:
            return PredictionOutcome(
                status="blocked",
                execution_id=None,
                model_version_id=None,
                model_version_number=None,
                model_artifact_sha256=None,
                batch_result=None,
                validation_report=None,
                previously_known_record_count=0,
                new_record_count=0,
                blocked_reason=(
                    f"No active model exists for factory '{factory_id}', "
                    f"process '{contract.process}', task '{task.task_id}'. "
                    "Prediction never triggers automatic training; run initial training first."
                ),
                output_csv_path=None,
            )

        current_contract_sha = calculate_authoritative_contract_sha256(contract)
        if active_entry.version.contract_sha256 != current_contract_sha:
            return PredictionOutcome(
                status="blocked",
                execution_id=None,
                model_version_id=active_entry.version.model_version_id,
                model_version_number=active_entry.version.version_number,
                model_artifact_sha256=active_entry.version.artifact.content_sha256,
                batch_result=None,
                validation_report=None,
                previously_known_record_count=0,
                new_record_count=0,
                blocked_reason=(
                    "Active model contract hash does not match current DatasetContract; "
                    "incompatible contract rejected."
                ),
                output_csv_path=None,
            )

        if self._core is None:
            raise RuntimeError("Shared CorePlatformServices is required for prediction.")

        composed = compose_iron_core(self._core, contract.process)
        workflow = composed.workflow()

        raw_bytes = read_bounded_csv_bytes(csv_path)
        context = PipelineContext.from_task(
            factory_id=factory_id,
            dataset_revision_id=uuid4(),
            task=task,
            purpose=DatasetPurpose.PREDICTION,
            model_version_id=active_entry.version.model_version_id,
        )
        raw_artifact, _ = stage_raw_csv_artifact(
            composed.dataset_storage,
            factory_id=factory_id,
            context=context,
            raw_bytes=raw_bytes,
        )
        approval = build_mapping_approval(
            raw_bytes=raw_bytes,
            contract=contract,
            purpose=DatasetPurpose.PREDICTION,
            approved_by=approved_by,
            confirm_all_proposed_mappings=confirm_all_proposed_mappings,
            confirmed_source_columns=confirmed_source_columns,
            column_overrides=self._column_overrides,
            unit_overrides=self._unit_overrides,
        )

        try:
            batch_result = workflow.predict(
                context=context,
                raw_artifact=raw_artifact,
                contract=contract,
                mapping=approval,
                model=active_entry.version.identity,
            )
        except DatasetPreparationBlocked as exc:
            msg = (
                exc.result.error.message
                if exc.result.error is not None
                else f"Prediction preparation stopped at {exc.result.stage.value}."
            )
            return PredictionOutcome(
                status="blocked",
                execution_id=context.execution_id,
                model_version_id=active_entry.version.model_version_id,
                model_version_number=active_entry.version.version_number,
                model_artifact_sha256=active_entry.version.artifact.content_sha256,
                batch_result=None,
                validation_report=exc.result.report,
                previously_known_record_count=0,
                new_record_count=0,
                blocked_reason=msg,
                output_csv_path=None,
            )
        except ValueError as exc:
            return PredictionOutcome(
                status="blocked",
                execution_id=context.execution_id,
                model_version_id=active_entry.version.model_version_id,
                model_version_number=active_entry.version.version_number,
                model_artifact_sha256=active_entry.version.artifact.content_sha256,
                batch_result=None,
                validation_report=None,
                previously_known_record_count=0,
                new_record_count=0,
                blocked_reason=f"Prediction preparation rejected: {exc}",
                output_csv_path=None,
            )

        eng_rev = _identity(context, "engineered")
        eng_artifact = composed.dataset_registry.get(
            factory_id=factory_id,
            dataset_revision_id=eng_rev,
        )
        eng_df = _read_artifact_df(composed.dataset_storage, factory_id, eng_artifact)
        obs_batch = composed.lineage_registry.get_prediction_observations(
            scope=build_record_scope(context),
            dataset_revision_id=eng_rev,
        )
        obs_by_pos = {obs.row_position: obs for obs in obs_batch.observations}
        ordered_obs = [obs_by_pos[idx] for idx in range(len(eng_df))]
        previously_known_count = sum(
            1 for obs in ordered_obs if obs.resolution_status.value == "known_historical"
        )
        new_record_count = sum(
            1 for obs in ordered_obs if obs.resolution_status.value == "new_observation_candidate"
        )
        row_history_statuses = tuple(obs.resolution_status.value for obs in ordered_obs)

        warnings: list[str] = []
        if previously_known_count > 0:
            warnings.append(
                f"{previously_known_count} record(s) matched previously registered "
                "identities; inference generated without retraining and must NOT be treated "
                "as unseen evaluation evidence."
            )

        exported_path: Path | None = None
        if output_csv_path is not None:
            out_rows: list[dict[str, Any]] = []
            bkey_col = contract.business_keys[0] if contract.business_keys else None
            for idx, rec_pred in enumerate(batch_result.predictions):
                out_rows.append(
                    {
                        "record_id": (
                            str(rec_pred.record_id) if rec_pred.record_id is not None else ""
                        ),
                        "business_key": str(eng_df.iloc[idx][bkey_col]) if bkey_col else None,
                        "record_history_status": row_history_statuses[idx],
                        "prediction_status": rec_pred.status.value,
                        f"predicted_{batch_result.target_name}": (
                            round(rec_pred.predicted_value, 6)
                            if rec_pred.status == PredictionStatus.SUCCEEDED
                            and rec_pred.predicted_value is not None
                            else None
                        ),
                        "target_unit": batch_result.target_unit,
                        "derived_rate_value": (
                            round(rec_pred.derived_rate.value, 6)
                            if rec_pred.derived_rate and rec_pred.derived_rate.value is not None
                            else None
                        ),
                        "derived_rate_unit": (
                            rec_pred.derived_rate.unit if rec_pred.derived_rate else None
                        ),
                        "derived_rate_undefined_reason": (
                            rec_pred.derived_rate.undefined_reason
                            if rec_pred.derived_rate
                            else None
                        ),
                        "model_version_id": str(active_entry.version.model_version_id),
                        "model_version_number": active_entry.version.version_number,
                        "execution_id": str(context.execution_id),
                        "warnings": "; ".join(rec_pred.warnings),
                        "rejection_reason": rec_pred.rejection_reason or "",
                    }
                )
            exported_path = safe_export_csv(pd.DataFrame(out_rows), Path(output_csv_path))

        return PredictionOutcome(
            status=batch_result.status.value,
            execution_id=context.execution_id,
            model_version_id=active_entry.version.model_version_id,
            model_version_number=active_entry.version.version_number,
            model_artifact_sha256=active_entry.version.artifact.content_sha256,
            batch_result=batch_result,
            validation_report=None,
            previously_known_record_count=previously_known_count,
            new_record_count=new_record_count,
            blocked_reason=None,
            output_csv_path=exported_path,
            warnings=tuple(warnings),
        )
