"""Prepare Bakery synthetic input and assess it with the qualified ML workflow."""

from __future__ import annotations

from taqamind.backend import bakery_profile as bp

import json
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import Field

from taqamind.backend.contracts import Contract, Digest
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.core.persistence.tenancy_repository import ScientificCatalogReconciler
from taqamind.core.workflow import DatasetPreparationBlocked, MappingApproval
from taqamind.domains.food_beverage import FoodBeveragePipeline, FoodBeverageStorageConfig
from taqamind.domains.food_beverage.domain import make_synthetic_target_confirmation
from taqamind.domains.food_beverage.processes.bakery import TASK_ID


from taqamind.backend.contracts import UTCDateTime

class ReadinessInput(Contract):
    synthetic: bool
    confirmed_at: UTCDateTime | None = None
    reference: UUID
    factory_id: UUID
    revision_id: UUID
    contract_sha256: Digest
    mapping: MappingApproval


class ReadinessOutput(Contract):
    reference: UUID
    revision_id: UUID
    readiness_status: Literal["ready", "ready_with_warnings", "blocked"]
    blocking_issue_count: int = Field(ge=0)
    warning_count: int = Field(ge=0)
    engineered_sha256: Digest | None


def compute(directory: Path) -> None:
    request = ReadinessInput.model_validate_json((directory / "input.json").read_bytes())
    pipeline = FoodBeveragePipeline(
        storage_config=FoodBeverageStorageConfig(root_dir=directory / "platform")
    )
    contracts = (
        pipeline.get_contract("bakery"),
        *((pipeline.get_contract("bakery", make_synthetic_target_confirmation()),) if request.synthetic else ()),
    )
    contract = next(
        (
            item
            for item in contracts
            if calculate_contract_fingerprint(item) == request.contract_sha256
        ),
        None,
    )
    if contract is None:
        _, tasks = ScientificCatalogReconciler.collect_authoritative_catalog()
        catalog = next(
            item
            for item in tasks
            if (item.sector_code, item.process_code, item.task_id)
            == ("food_beverage", "bakery", TASK_ID)
        )
        if catalog.contract_sha256 != request.contract_sha256:
            raise ValueError("The declared Bakery contract is unavailable")
        # Older raw intake rows store the exact task-catalog identity. It identifies the
        # default unconfirmed dataset contract, never the synthetic-confirmed variant.
        contract = contracts[0]
    if not request.synthetic:
        if request.confirmed_at is None:
            raise ValueError("Missing target confirmation")
        contract = pipeline.get_contract("bakery",bp.customer_confirmation(request.mapping,request.confirmed_at))
    context, raw, _ = pipeline._raw_request(
        csv_path=directory / "dataset.csv",
        factory_id=request.factory_id,
        contract=contract,
        purpose=DatasetPurpose.TRAINING,
        explicit_source_units=request.mapping.source_units,
    )
    try:
        engineered, _ = pipeline._services.workflow().prepare_dataset(
            context=context,
            raw_artifact=raw,
            contract=contract,
            mapping=request.mapping,
            register_lineage=True,
        )
    except DatasetPreparationBlocked as exc:
        result = exc.result
        status = "blocked"
        engineered_sha256 = None
    else:
        assessed = pipeline._services.readiness_checker.assess(
            context=context, artifact=engineered, contract=contract
        )
        result = assessed.result
        status = assessed.status.value
        engineered_sha256 = engineered.reference.content_sha256
    report = result.report
    summary = ReadinessOutput(
        reference=request.reference,
        revision_id=request.revision_id,
        readiness_status=status,
        blocking_issue_count=report.summary.blocking_count if report is not None else 0,
        warning_count=report.summary.warning_count if report is not None else 0,
        engineered_sha256=engineered_sha256,
    )
    # Keep the core report intact in private custody. Publish its scoped summary separately.
    (directory / "evidence.json").write_text(
        json.dumps(
            {
                "task_id": TASK_ID,
                "synthetic_reference": request.synthetic,
                "admitted_contract_sha256": request.contract_sha256,
                "dataset_contract_sha256": calculate_contract_fingerprint(contract),
                "revision_id": str(request.revision_id),
                "summary": summary.model_dump(mode="json", exclude={"reference"}),
                "science": result.model_dump(mode="json"),
            },
            allow_nan=False,
        ),
        encoding="utf-8",
    )
    (directory / "outcome.json").write_text(summary.model_dump_json(), encoding="utf-8")
    (directory / "staged-reference.json").write_text(
        json.dumps({"reference": str(request.reference)}), encoding="utf-8"
    )


def main() -> None:
    compute(Path.cwd())
