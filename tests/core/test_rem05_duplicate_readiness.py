"""REM-05 / WP04 regression tests for duplicate detection, leakage classification, and readiness."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from taqamind.core.contracts import (
    ConfirmationStatus,
    DatasetContract,
    DatasetPurpose,
    DataType,
    FeatureAvailability,
    FeatureContract,
    FeatureOrigin,
    FeatureRole,
    MissingValuePolicy,
    PipelineStage,
    PredictionContext,
    ReadinessStatus,
    TargetConfirmation,
    TargetContract,
    TargetDefinition,
    TargetKind,
    TaskType,
    ValidationSeverity,
)
from taqamind.core.feature_engineering import DeterministicFeatureEngineer
from taqamind.core.ingestion import CsvDataIngestion
from taqamind.core.interfaces import (
    ApprovedMapping,
    ArtifactFormat,
    ArtifactReference,
    DatasetArtifact,
    DatasetColumnSchema,
    DatasetMetadata,
    DatasetState,
    PipelineContext,
    RecordScope,
    SplitConfiguration,
    SplitStrategy,
    TransformationRecord,
)
from taqamind.core.lineage import LocalRecordLineageRegistry, RecordMembershipBuilder
from taqamind.core.mapping import DeterministicColumnMapper
from taqamind.core.preprocessing import ContractDataCleaner
from taqamind.core.readiness import CoreTrainingReadinessChecker
from taqamind.core.registry import LocalDatasetArtifactStorage, LocalDatasetRegistry
from taqamind.core.splitting import (
    CoreDatasetSplitter,
    CoreLeakageValidator,
    LocalRecordUsageRegistry,
    LocalSplitRegistry,
)


def _build_contract(*, include_derived: bool = False) -> DatasetContract:
    record_key = FeatureContract(
        name="record_key",
        display_name="Record Key",
        description="Unique record key",
        data_type=DataType.STRING,
        role=FeatureRole.IDENTIFIER,
        availability=FeatureAvailability.PRE_PRODUCTION,
        origin=FeatureOrigin.RECORDED,
        missing_policy=MissingValuePolicy.REJECT,
    )
    event_ts = FeatureContract(
        name="event_ts",
        display_name="Event Timestamp",
        description="Timestamp",
        data_type=DataType.DATETIME,
        role=FeatureRole.TIMESTAMP,
        availability=FeatureAvailability.PRE_PRODUCTION,
        origin=FeatureOrigin.RECORDED,
        missing_policy=MissingValuePolicy.REJECT,
    )
    batch_group = FeatureContract(
        name="batch_group",
        display_name="Batch Group",
        description="Group",
        data_type=DataType.STRING,
        role=FeatureRole.IDENTIFIER,
        availability=FeatureAvailability.PRE_PRODUCTION,
        origin=FeatureOrigin.RECORDED,
        missing_policy=MissingValuePolicy.REJECT,
    )
    speed = FeatureContract(
        name="speed",
        display_name="Speed",
        description="Machine speed",
        data_type=DataType.FLOAT,
        role=FeatureRole.PREDICTOR,
        availability=FeatureAvailability.PRE_PRODUCTION,
        origin=FeatureOrigin.RECORDED,
        nullable=True,
        missing_policy=MissingValuePolicy.IMPUTE,
    )
    tension = FeatureContract(
        name="tension",
        display_name="Tension",
        description="Line tension",
        data_type=DataType.FLOAT,
        role=FeatureRole.PREDICTOR,
        availability=FeatureAvailability.PRE_PRODUCTION,
        origin=FeatureOrigin.RECORDED,
        nullable=True,
        missing_policy=MissingValuePolicy.IMPUTE,
    )
    features: list[FeatureContract] = [record_key, event_ts, batch_group, speed, tension]
    if include_derived:
        features.append(
            FeatureContract(
                name="speed_tension_ratio",
                display_name="Speed Tension Ratio",
                description="Additional predictor",
                data_type=DataType.FLOAT,
                role=FeatureRole.PREDICTOR,
                availability=FeatureAvailability.PRE_PRODUCTION,
                origin=FeatureOrigin.RECORDED,
                nullable=True,
                missing_policy=MissingValuePolicy.IMPUTE,
            )
        )

    target_feature = FeatureContract(
        name="waste_qty",
        display_name="Waste Qty",
        description="Observed waste",
        data_type=DataType.FLOAT,
        unit="kg",
        role=FeatureRole.TARGET,
        availability=FeatureAvailability.POST_PRODUCTION,
        origin=FeatureOrigin.RECORDED,
        missing_policy=MissingValuePolicy.REJECT,
    )
    target = TargetContract(
        target_id="waste_qty",
        feature=target_feature,
        task_type=TaskType.REGRESSION,
        target_kind=TargetKind.QUANTITY,
        definition=TargetDefinition(definition="Waste quantity", granularity="batch"),
        confirmation=TargetConfirmation(
            status=ConfirmationStatus.CONFIRMED,
            confirmed_by="domain_lead",
            confirmed_at=datetime(2026, 1, 1, tzinfo=UTC),
        ),
    )
    return DatasetContract(
        dataset_id="rem05_test_contract",
        version="1.0.0",
        domain="generic_industrial",
        process="line_alpha",
        description="REM05 test contract",
        granularity="batch",
        features=tuple(features),
        business_keys=("record_key",),
        grouping_columns=("batch_group",),
        time_column="event_ts",
        target=target,
        prediction_context=PredictionContext(description="Pre-production"),
    )


def _make_context_and_raw(
    storage: LocalDatasetArtifactStorage,
    ds_reg: LocalDatasetRegistry,
    csv_bytes: bytes,
    contract: DatasetContract,
    *,
    state: DatasetState = DatasetState.RAW,
    register: bool = True,
) -> tuple[PipelineContext, DatasetArtifact]:
    factory_id = uuid4()
    rev_id = uuid4()
    ctx = PipelineContext(
        factory_id=factory_id,
        dataset_revision_id=rev_id,
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
        dataset_id=contract.dataset_id,
        contract_version=contract.version,
        task_version=contract.version,
        target_version=contract.target.version,
        purpose=DatasetPurpose.TRAINING,
    )
    ref = ArtifactReference(
        factory_id=factory_id,
        format=ArtifactFormat.CSV,
        content_sha256=sha256(csv_bytes).hexdigest(),
        size_bytes=len(csv_bytes),
    )
    storage.put(factory_id=factory_id, reference=ref, stream=BytesIO(csv_bytes))
    root_rev_id = rev_id if state == DatasetState.RAW else uuid4()
    transformation = (
        None
        if state == DatasetState.RAW
        else TransformationRecord(
            execution_id=uuid4(),
            parent_revision_id=root_rev_id,
            stage=PipelineStage.FEATURE_ENGINEERING,
            operation="synthetic_test_setup",
            implementation_version="1.0.0",
            description="Synthetic test artifact",
        )
    )
    cols_schema = (
        ()
        if state == DatasetState.RAW
        else tuple(
            DatasetColumnSchema(name=f.name, physical_dtype=str(f.data_type.value))
            for f in (*contract.features, contract.target.feature)
        )
    )
    row_count = (
        None if state == DatasetState.RAW else len(csv_bytes.decode("utf-8").splitlines()) - 1
    )
    art = DatasetArtifact(
        metadata=DatasetMetadata(
            revision_id=rev_id,
            root_revision_id=root_rev_id,
            factory_id=factory_id,
            domain=contract.domain,
            process=contract.process,
            dataset_id=contract.dataset_id,
            contract_version=contract.version,
            task_id=contract.target.target_id,
            task_version=contract.target.version,
            target_version=contract.target.version,
            source_file_sha256=ref.content_sha256,
            state=state,
            row_count=row_count,
            columns=cols_schema,
            transformation=transformation,
        ),
        reference=ref,
    )
    if register:
        ds_reg.register(factory_id=factory_id, artifact=art)
    return ctx, art


def _ingest_to_engineered(
    tmp_path: Path,
    csv_text: str,
    contract: DatasetContract,
) -> tuple[
    LocalDatasetArtifactStorage,
    LocalDatasetRegistry,
    LocalRecordLineageRegistry,
    PipelineContext,
    DatasetArtifact,
]:
    storage = LocalDatasetArtifactStorage(tmp_path / "artifacts")
    ds_reg = LocalDatasetRegistry(tmp_path / "reg", storage)
    lin_reg = LocalRecordLineageRegistry(tmp_path / "reg", dataset_registry=ds_reg)
    ctx, raw = _make_context_and_raw(
        storage, ds_reg, csv_text.encode("utf-8"), contract, state=DatasetState.RAW
    )
    factory_id = ctx.factory_id

    ing = (
        CsvDataIngestion(storage)
        .ingest(context=ctx, artifact=raw, contract=contract)
        .output_artifact
    )
    assert ing is not None
    ds_reg.register(factory_id=factory_id, artifact=ing)

    mapper = DeterministicColumnMapper(storage)
    prop = mapper.propose_mapping(context=ctx, artifact=ing, contract=contract)
    entries = tuple(
        e.model_copy(update={"source_unit": e.canonical_unit})
        if e.canonical_unit is not None and e.source_unit is None
        else e
        for e in prop.entries
    )
    mapped = mapper.apply_mapping(
        context=ctx,
        artifact=ing,
        contract=contract,
        mapping=ApprovedMapping(
            proposal=prop.model_copy(update={"entries": entries}),
            approved_by="rem05-test",
            confirmed_source_columns=tuple(e.source_column for e in entries),
        ),
    ).output_artifact
    assert mapped is not None
    ds_reg.register(factory_id=factory_id, artifact=mapped)

    cleaned = (
        ContractDataCleaner(storage)
        .clean(context=ctx, artifact=mapped, contract=contract)
        .output_artifact
    )
    assert cleaned is not None
    ds_reg.register(factory_id=factory_id, artifact=cleaned)

    engineered = (
        DeterministicFeatureEngineer(storage)
        .engineer(context=ctx, artifact=cleaned, contract=contract)
        .output_artifact
    )
    assert engineered is not None
    ds_reg.register(factory_id=factory_id, artifact=engineered)

    scope = RecordScope(
        factory_id=factory_id,
        domain=contract.domain,
        process=contract.process,
        dataset_id=contract.dataset_id,
        identity_namespace="production_record",
    )
    RecordMembershipBuilder(storage, lin_reg).build_and_register(
        scope=scope, artifact=engineered, contract=contract
    )
    return storage, ds_reg, lin_reg, ctx, engineered


def test_r02_mixed_invalid_and_missing_target_not_double_counted(tmp_path: Path) -> None:
    """Invalid and missing target values on separate rows must be unioned, not summed twice."""
    contract = _build_contract()
    storage = LocalDatasetArtifactStorage(tmp_path / "artifacts")
    ds_reg = LocalDatasetRegistry(tmp_path / "reg", storage)
    lin_reg = LocalRecordLineageRegistry(tmp_path / "reg", dataset_registry=ds_reg)

    rows = ["record_key,event_ts,batch_group,speed,tension,waste_qty"]
    base_ts = datetime(2026, 1, 1, tzinfo=UTC)
    for idx in range(12):
        ts = (base_ts + timedelta(hours=idx)).isoformat()
        if idx in {1, 7}:
            target_val = "bad_token"
        elif idx == 4:
            target_val = ""
        else:
            target_val = str(1.0 + idx)
        rows.append(f"r{idx},{ts},g{idx % 3},{100 + idx},{10 + idx},{target_val}")

    ctx, artifact = _make_context_and_raw(
        storage,
        ds_reg,
        ("\n".join(rows) + "\n").encode("utf-8"),
        contract,
        state=DatasetState.ENGINEERED,
        register=False,
    )
    checker = CoreTrainingReadinessChecker(storage, lin_reg)
    res = checker.assess(context=ctx, artifact=artifact, contract=contract)

    assert res.status == ReadinessStatus.BLOCKED
    assert res.result.report is not None
    issue = next(
        i for i in res.result.report.issues if i.code == "MISSING_OR_INVALID_TARGET_VALUES"
    )
    assert issue.affected_rows == 3
    assert issue.row_samples == (1, 4, 7)


def test_r03_task_policy_supports_all_zero_when_configured_and_blocks_val_only_positives(
    tmp_path: Path,
) -> None:
    """Task-level policy controls positive target requirements and train-partition readiness."""
    from taqamind.core.readiness import TrainingReadinessPolicy

    contract = _build_contract()
    base_ts = datetime(2026, 1, 1, tzinfo=UTC)

    # Part A: All-zero target dataset should be READY when policy.require_positive_targets=False
    zero_rows = ["record_key,event_ts,batch_group,speed,tension,waste_qty"]
    for idx in range(12):
        ts = (base_ts + timedelta(hours=idx)).isoformat()
        zero_rows.append(f"z{idx},{ts},g{idx},{100 + idx},{10 + idx},0.0")
    storage_a, ds_reg_a, lin_reg_a, ctx_a, art_a = _ingest_to_engineered(
        tmp_path / "all_zero", "\n".join(zero_rows) + "\n", contract
    )
    policy_no_pos = TrainingReadinessPolicy(require_positive_targets=False)
    checker_a = CoreTrainingReadinessChecker(storage_a, lin_reg_a, policy=policy_no_pos)
    res_a = checker_a.assess(context=ctx_a, artifact=art_a, contract=contract)
    assert res_a.eligible_for_split

    # Part B: Positive targets ONLY in test partition must NOT qualify training when required
    pos_test_rows = ["record_key,event_ts,batch_group,speed,tension,waste_qty"]
    for idx in range(15):
        ts = (base_ts + timedelta(hours=idx)).isoformat()
        y_val = 5.0 if idx >= 12 else 0.0
        pos_test_rows.append(f"p{idx},{ts},g{idx},{100 + idx},{10 + idx},{y_val}")
    storage_b, ds_reg_b, lin_reg_b, ctx_b, art_b = _ingest_to_engineered(
        tmp_path / "pos_in_test", "\n".join(pos_test_rows) + "\n", contract
    )
    checker_b = CoreTrainingReadinessChecker(
        storage_b,
        lin_reg_b,
        policy=TrainingReadinessPolicy(
            min_rows=12, min_positive_targets=2, require_positive_targets=True
        ),
    )
    res_b = checker_b.assess(context=ctx_b, artifact=art_b, contract=contract)
    assert res_b.eligible_for_split

    usage_reg_b = LocalRecordUsageRegistry(tmp_path / "pos_in_test" / "reg")
    splitter_b = CoreDatasetSplitter(storage_b, lin_reg_b)
    manifest_b = splitter_b.split(
        readiness=res_b,
        configuration=SplitConfiguration(
            strategy=SplitStrategy.TEMPORAL,
            train_ratio=0.6,
            validation_ratio=0.2,
            test_ratio=0.2,
            random_seed=42,
            justification="REM-05 temporal split test",
        ),
    )
    validator_b = CoreLeakageValidator(
        storage_b,
        lin_reg_b,
        usage_reg_b,
        readiness_policy=TrainingReadinessPolicy(
            min_rows=12,
            min_positive_targets=2,
            require_positive_targets=True,
        ),
    )
    leak_b = validator_b.validate(readiness=res_b, manifest=manifest_b)
    assert not leak_b.eligible_for_training


def test_r01_equal_predictors_classified_without_false_blocking(tmp_path: Path) -> None:
    """Distinct records with equal predictors X across train/val emit non-blocking signals."""
    contract = _build_contract(include_derived=True)
    base_ts = datetime(2026, 1, 1, tzinfo=UTC)
    rows = ["record_key,event_ts,batch_group,speed,tension,speed_tension_ratio,waste_qty"]
    for idx in range(15):
        ts = (base_ts + timedelta(hours=idx)).isoformat()
        # Rows 0 (train) and 9 (val): equal X, equal y
        # Rows 1 (train) and 10 (val): equal X, different y
        if idx in {0, 9}:
            spd, ten, rat, y = 120.0, 15.0, 8.0, 2.5
        elif idx == 1:
            spd, ten, rat, y = 130.0, 16.0, 8.125, 1.0
        elif idx == 10:
            spd, ten, rat, y = 130.0, 16.0, 8.125, 4.0
        else:
            spd, ten, rat, y = (
                100.0 + idx,
                10.0 + idx,
                (100.0 + idx) / (10.0 + idx),
                1.0 + idx * 0.2,
            )
        rows.append(f"k{idx},{ts},grp{idx},{spd},{ten},{rat},{y}")

    storage, ds_reg, lin_reg, ctx, art = _ingest_to_engineered(
        tmp_path / "eq_x", "\n".join(rows) + "\n", contract
    )
    checker = CoreTrainingReadinessChecker(storage, lin_reg)
    readiness = checker.assess(context=ctx, artifact=art, contract=contract)
    assert readiness.eligible_for_split

    usage_reg = LocalRecordUsageRegistry(tmp_path / "eq_x" / "reg")
    manifest = CoreDatasetSplitter(storage, lin_reg).split(
        readiness=readiness,
        configuration=SplitConfiguration(
            strategy=SplitStrategy.TEMPORAL,
            train_ratio=0.6,
            validation_ratio=0.2,
            test_ratio=0.2,
            random_seed=42,
            justification="REM-05 temporal split test",
        ),
    )
    validator = CoreLeakageValidator(storage, lin_reg, usage_reg)
    leak = validator.validate(readiness=readiness, manifest=manifest)

    assert leak.eligible_for_training
    codes = {issue.code for issue in leak.report.issues}
    assert "DUPLICATE_PREDICTORS_EQUAL_TARGET" in codes
    assert "EQUAL_PREDICTORS_DIFFERENT_TARGET" in codes
    for issue in leak.report.issues:
        if issue.code in {"DUPLICATE_PREDICTORS_EQUAL_TARGET", "EQUAL_PREDICTORS_DIFFERENT_TARGET"}:
            assert issue.severity == ValidationSeverity.WARNING


def test_r01_protected_test_target_isolation_and_within_partition_and_non_identical_floats(
    tmp_path: Path,
) -> None:
    """Test-partition target values must never be inspected; similar floats must not collide."""
    import pandas as pd

    from taqamind.core.splitting._duplicate_detection import (
        analyze_predictor_duplicates,
        build_predictor_duplicate_issues,
    )

    contract = _build_contract()
    # Two runs with identical X across train and test, differing ONLY in y_test:
    # analysis and issues must be identical (target-blind for test partition).
    df_a = pd.DataFrame(
        {
            "record_key": [f"k{i}" for i in range(6)],
            "event_ts": ["2026-01-01T00:00:00Z"] * 6,
            "batch_group": ["g0"] * 6,
            "speed": [100.0, 100.0, 100.0001, -0.0, +0.0, 200.0],
            "tension": [10.0, 10.0, 10.0, 5.0, 5.0, 20.0],
            "waste_qty": [3.0, 3.0, 4.0, 99.12345, 7.0, 8.0],
        }
    )
    df_b = df_a.copy()
    df_b.loc[df_b.index == 4, "waste_qty"] = 12345.6789

    row_partitions = {0: "train", 1: "train", 2: "val", 3: "train", 4: "test", 5: "test"}
    ana_a = analyze_predictor_duplicates(df_a, contract=contract, row_partitions=row_partitions)
    ana_b = analyze_predictor_duplicates(df_b, contract=contract, row_partitions=row_partitions)
    assert ana_a == ana_b
    # Rows 0,1 share equal X within train; rows 3 (-0.0) & 4 (+0.0) share equal X across train/test
    assert ana_a.within_partition_equal_x_rows == (0, 1)
    assert ana_a.cross_partition_test_equal_x_rows == (3, 4)
    # Row 2 (100.0001) must NOT match rows 0,1 (100.0)
    assert 2 not in ana_a.cross_partition_equal_x_equal_y_rows
    assert 2 not in ana_a.cross_partition_equal_x_diff_y_rows
    issues = build_predictor_duplicate_issues(ana_a)
    for issue in issues:
        assert "99.12345" not in issue.message
        assert "12345.6789" not in issue.message


def test_r01_column_order_invariance_and_bounded_row_samples() -> None:
    """Reordered CSV predictor columns produce same hash; >20 duplicates bound row_samples to 20."""
    import pandas as pd

    from taqamind.core.splitting._duplicate_detection import (
        analyze_predictor_duplicates,
        build_predictor_duplicate_issues,
    )

    contract = _build_contract()
    n = 30
    df1 = pd.DataFrame(
        {
            "record_key": [f"k{i}" for i in range(n)],
            "event_ts": ["2026-01-01T00:00:00Z"] * n,
            "batch_group": ["g0"] * n,
            "speed": [150.0] * n,
            "tension": [12.0] * n,
            "waste_qty": [2.0] * n,
        }
    )
    df2 = df1[["waste_qty", "tension", "speed", "batch_group", "event_ts", "record_key"]].copy()
    parts = {i: ("train" if i < 20 else "val") for i in range(n)}
    ana1 = analyze_predictor_duplicates(df1, contract=contract, row_partitions=parts)
    ana2 = analyze_predictor_duplicates(df2, contract=contract, row_partitions=parts)
    assert ana1 == ana2
    issues = build_predictor_duplicate_issues(ana1)
    eq_issue = next(i for i in issues if i.code == "DUPLICATE_PREDICTORS_EQUAL_TARGET")
    assert eq_issue.affected_rows == 30
    assert len(eq_issue.row_samples) == 20
    assert eq_issue.row_samples == tuple(range(20))


def test_r01_copied_content_and_shared_version_block_duplicate_content(tmp_path: Path) -> None:
    """Shared record_version_id or copied content across partitions must fail DUPLICATE_CONTENT."""
    from taqamind.core.interfaces import LeakageCheck, LeakageCheckStatus

    contract = _build_contract()
    base_ts = datetime(2026, 1, 1, tzinfo=UTC)
    rows = ["record_key,event_ts,batch_group,speed,tension,waste_qty"]
    for idx in range(15):
        ts = (base_ts + timedelta(hours=idx)).isoformat()
        rows.append(f"c{idx},{ts},grp{idx},{100 + idx},{10 + idx},{1.0 + idx}")

    storage, ds_reg, lin_reg, ctx, art = _ingest_to_engineered(
        tmp_path / "copied", "\n".join(rows) + "\n", contract
    )
    readiness = CoreTrainingReadinessChecker(storage, lin_reg).assess(
        context=ctx, artifact=art, contract=contract
    )
    assert readiness.eligible_for_split
    usage_reg = LocalRecordUsageRegistry(tmp_path / "copied" / "reg")
    manifest = CoreDatasetSplitter(storage, lin_reg).split(
        readiness=readiness,
        configuration=SplitConfiguration(
            strategy=SplitStrategy.TEMPORAL,
            train_ratio=0.6,
            validation_ratio=0.2,
            test_ratio=0.2,
            random_seed=42,
            justification="REM-05 copy test",
        ),
    )

    # Register a second membership with a distinct record_id pointing to the same
    # record_version_id as train[0], placed in validation -> DUPLICATE_CONTENT FAILED.
    scope = RecordScope(
        factory_id=ctx.factory_id,
        domain=contract.domain,
        process=contract.process,
        dataset_id=contract.dataset_id,
        identity_namespace="production_record",
    )
    orig_membership = lin_reg.get_membership(
        scope=scope, dataset_revision_id=art.metadata.revision_id
    )
    train_item = orig_membership.memberships[0]
    val_target_id = manifest.validation.record_ids[0]
    updated_items = tuple(
        item.model_copy(update={"record_version_id": train_item.record_version_id})
        if item.record_id == val_target_id
        else item
        for item in orig_membership.memberships
    )
    copied_membership = orig_membership.model_copy(update={"memberships": updated_items})

    class _CopiedLineageWrapper:
        def get_membership(self, **kwargs):
            return copied_membership

        def get_version(self, **kwargs):
            return lin_reg.get_version(**kwargs)

    leak = CoreLeakageValidator(storage, _CopiedLineageWrapper(), usage_reg).validate(
        readiness=readiness, manifest=manifest
    )
    assert not leak.eligible_for_training
    dup_chk = next(c for c in leak.checks if c.check == LeakageCheck.DUPLICATE_CONTENT)
    assert dup_chk.status == LeakageCheckStatus.FAILED


def test_r02_physical_positions_nonfinite_range_and_empty_dataset(tmp_path: Path) -> None:
    """Non-contiguous pandas index yields zero-based physical positions; empty dataset blocked."""
    import pandas as pd

    from taqamind.core.contracts import FeatureConstraints
    from taqamind.core.readiness import TrainingReadinessPolicy, evaluate_target_readiness

    contract = _build_contract()
    series = pd.Series([1.0, float("inf"), "bad", None, -5.0], index=[100, 200, 300, 400, 500])
    issues = evaluate_target_readiness(
        series,
        contract=contract,
        policy=TrainingReadinessPolicy(require_positive_targets=False),
    )
    assert len(issues) == 1
    assert issues[0].code == "MISSING_OR_INVALID_TARGET_VALUES"
    assert issues[0].affected_rows == 3
    assert issues[0].row_samples == (1, 2, 3)

    # Out-of-range check when negative disallowed
    series_neg = pd.Series([1.0, -2.0, 3.0, -4.0], index=[10, 20, 30, 40])
    issues_neg = evaluate_target_readiness(
        series_neg,
        contract=contract,
        policy=TrainingReadinessPolicy(
            require_positive_targets=False,
            allow_negative_targets=False,
        ),
    )
    assert issues_neg[0].code == "TARGET_OUT_OF_RANGE"
    assert issues_neg[0].affected_rows == 2
    assert issues_neg[0].row_samples == (1, 3)

    # Bounded > 20 bad rows
    many_bad = pd.Series(["bad"] * 25)
    issues_many = evaluate_target_readiness(
        many_bad,
        contract=contract,
        policy=TrainingReadinessPolicy(require_positive_targets=False),
    )
    assert issues_many[0].affected_rows == 25
    assert len(issues_many[0].row_samples) == 20

    # Empty dataset blocked by CoreTrainingReadinessChecker
    storage = LocalDatasetArtifactStorage(tmp_path / "empty_art")
    ds_reg = LocalDatasetRegistry(tmp_path / "empty_reg", storage)
    lin_reg = LocalRecordLineageRegistry(tmp_path / "empty_reg", dataset_registry=ds_reg)
    csv_bytes = b"record_key,event_ts,batch_group,speed,tension,waste_qty\n"
    ctx, empty_art = _make_context_and_raw(
        storage, ds_reg, csv_bytes, contract, state=DatasetState.ENGINEERED, register=False
    )
    res_empty = CoreTrainingReadinessChecker(storage, lin_reg).assess(
        context=ctx, artifact=empty_art, contract=contract
    )
    assert res_empty.status == ReadinessStatus.BLOCKED
    assert not res_empty.eligible_for_split
    _ = FeatureConstraints


def test_r03_zero_variance_diversity_and_policy_constructor_guard(tmp_path: Path) -> None:
    """Zero-variance & diversity checks respect policy; conflicting args raise ValueError."""
    import pandas as pd
    import pytest

    from taqamind.core.readiness import TrainingReadinessPolicy, evaluate_target_readiness

    contract = _build_contract()
    const_series = pd.Series([2.5] * 12)
    issues = evaluate_target_readiness(
        const_series,
        contract=contract,
        policy=TrainingReadinessPolicy(
            require_positive_targets=False,
            require_non_zero_variance=True,
            min_distinct_targets=2,
        ),
    )
    codes = {i.code for i in issues}
    assert "ZERO_TARGET_VARIANCE" in codes
    assert "INSUFFICIENT_TARGET_DIVERSITY" in codes

    storage = LocalDatasetArtifactStorage(tmp_path / "guard_art")
    ds_reg = LocalDatasetRegistry(tmp_path / "guard_reg", storage)
    lin_reg = LocalRecordLineageRegistry(tmp_path / "guard_reg", dataset_registry=ds_reg)
    with pytest.raises(ValueError, match="not both"):
        CoreTrainingReadinessChecker(
            storage,
            lin_reg,
            min_rows=5,
            policy=TrainingReadinessPolicy(),
        )


def test_e2e_pipeline_with_equal_predictors_trains_and_evaluates(tmp_path: Path) -> None:
    """End-to-end: verified artifact -> readiness -> split -> leakage -> auth -> train."""
    from taqamind.core.automl import (
        ControlledAutoMLTrainer,
        LocalDevelopmentDataProvider,
        LocalEvaluationRegistry,
        LocalProtectedTestDataProvider,
        LocalTrainingRegistry,
    )
    from taqamind.core.evaluation import ProtectedFinalEvaluator
    from taqamind.core.interfaces import (
        AcceptancePolicy,
        CandidateConfiguration,
        CandidateRole,
        CandidateStatus,
        FrozenModelSelection,
        ModelFamily,
        RegressionMetric,
        TrainingAuthorization,
        TrainingConfiguration,
    )
    from taqamind.core.interfaces.training_registry import (
        TrainingIntent,
        TrainingMode,
        TrainingReuseKey,
        calculate_contract_fingerprint,
        calculate_split_fingerprint,
    )
    from taqamind.core.registry import LocalModelArtifactStorage

    contract = _build_contract()
    base_ts = datetime(2026, 1, 1, tzinfo=UTC)
    rows = ["record_key,event_ts,batch_group,speed,tension,waste_qty"]
    for idx in range(18):
        ts = (base_ts + timedelta(hours=idx)).isoformat()
        # Include repeated X across train (idx 0) and val (idx 12)
        if idx in {0, 12}:
            spd, ten, y = 125.0, 14.0, 3.5
        else:
            spd, ten = 100.0 + idx * 2, 10.0 + idx
            y = 1.0 + 0.1 * (spd - 100.0)
        rows.append(f"e{idx},{ts},grp{idx},{spd},{ten},{y}")

    storage, ds_reg, lin_reg, ctx, art = _ingest_to_engineered(
        tmp_path / "e2e", "\n".join(rows) + "\n", contract
    )
    readiness = CoreTrainingReadinessChecker(storage, lin_reg).assess(
        context=ctx, artifact=art, contract=contract
    )
    assert readiness.eligible_for_split

    split_reg = LocalSplitRegistry(tmp_path / "e2e" / "reg")
    usage_reg = LocalRecordUsageRegistry(tmp_path / "e2e" / "reg")
    manifest = CoreDatasetSplitter(storage, lin_reg).split(
        readiness=readiness,
        configuration=SplitConfiguration(
            strategy=SplitStrategy.TEMPORAL,
            train_ratio=0.6,
            validation_ratio=0.2,
            test_ratio=0.2,
            random_seed=42,
            justification="REM-05 E2E test",
        ),
    )

    split_reg.register_split(factory_id=ctx.factory_id, manifest=manifest)

    leak = CoreLeakageValidator(storage, lin_reg, usage_reg).validate(
        readiness=readiness, manifest=manifest
    )
    assert leak.eligible_for_training
    split_reg.register_leakage_validation(factory_id=ctx.factory_id, validation=leak)
    auth = TrainingAuthorization.from_validation(leak)

    dev_provider = LocalDevelopmentDataProvider(
        partition_root=tmp_path / "e2e" / "partitions",
        storage=storage,
        dataset_registry=ds_reg,
        lineage_registry=lin_reg,
        split_registry=split_reg,
        usage_registry=usage_reg,
    )
    model_storage = LocalModelArtifactStorage(tmp_path / "e2e" / "models")
    trainer = ControlledAutoMLTrainer(
        development_data_provider=dev_provider,
        model_storage=model_storage,
    )
    train_cfg = TrainingConfiguration(
        primary_metric=RegressionMetric.MAE,
        candidates=(
            CandidateConfiguration(
                family=ModelFamily.DUMMY_REGRESSOR,
                role=CandidateRole.BASELINE,
            ),
            CandidateConfiguration(
                family=ModelFamily.RIDGE,
                role=CandidateRole.CHALLENGER,
            ),
        ),
        random_seed=42,
        justification="REM-05 E2E test",
    )
    policy = AcceptancePolicy(
        minimum_improvement_pct=1.0,
        justification="REM-05 E2E test",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    training_registry = LocalTrainingRegistry(
        tmp_path / "e2e" / "training",
        model_storage=model_storage,
        dataset_registry=ds_reg,
        lineage_registry=lin_reg,
        split_registry=split_reg,
    )
    intent = TrainingIntent(
        context=ctx,
        mode=TrainingMode.INITIAL,
        requested_by="rem05",
        reason="REM05 E2E",
    )
    training_registry.register_intent(
        factory_id=ctx.factory_id,
        intent=intent,
        contract=contract,
        policy=policy,
        implementation_sha256=trainer.implementation_sha256,
    )
    run_res = trainer.train(
        authorization=auth,
        contract=contract,
        configuration=train_cfg,
        policy=policy,
    )
    assert len(run_res.results) == 2
    assert all(r.status == CandidateStatus.SUCCEEDED for r in run_res.results)

    scope = RecordScope(
        factory_id=ctx.factory_id,
        domain=ctx.domain,
        process=ctx.process,
        dataset_id=ctx.dataset_id,
        identity_namespace="production_record",
    )
    membership = lin_reg.get_membership(
        scope=scope, dataset_revision_id=manifest.dataset_revision_id
    )
    key = TrainingReuseKey.from_intent(
        intent=intent,
        dataset_content_sha256=art.reference.content_sha256,
        contract_sha256=calculate_contract_fingerprint(contract),
        split_sha256=calculate_split_fingerprint(manifest, membership),
        training_configuration_sha256=trainer.configuration_fingerprint(train_cfg, policy),
        implementation_sha256=trainer.implementation_sha256,
    )
    training_registry.register_result(factory_id=ctx.factory_id, key=key, result=run_res)
    selection = FrozenModelSelection(
        training_run=run_res,
        selected_candidate_id=run_res.results[1].candidate_id,
        baseline_candidate_id=run_res.results[0].candidate_id,
        policy=policy,
    )
    eval_reg = LocalEvaluationRegistry(
        root_dir=tmp_path / "e2e" / "reg",
        split_registry=split_reg,
        usage_registry=usage_reg,
        lineage_registry=lin_reg,
        training_registry=training_registry,
        dataset_registry=ds_reg,
    )
    test_provider = LocalProtectedTestDataProvider(
        partition_root=tmp_path / "e2e" / "test_partitions",
        storage=storage,
        dataset_registry=ds_reg,
        lineage_registry=lin_reg,
        split_registry=split_reg,
        evaluation_registry=eval_reg,
    )
    evaluator = ProtectedFinalEvaluator(
        contract=contract,
        evaluation_registry=eval_reg,
        test_data_provider=test_provider,
        model_storage=model_storage,
    )
    eval_res = evaluator.evaluate(selection=selection, manifest=manifest)
    assert eval_res.selected_result.record_ids == manifest.test.record_ids
    assert eval_res.baseline_result.record_ids == manifest.test.record_ids


def test_f01_target_canonicalizer_never_receives_test_rows(monkeypatch) -> None:
    """F01: canonicalize_column on target must receive only development (train/val) rows."""
    import pandas as pd

    import taqamind.core.splitting._duplicate_detection as dup_mod

    contract = _build_contract()
    sentinel_test_target = 987654.321
    df = pd.DataFrame(
        {
            "record_key": [f"k{i}" for i in range(6)],
            "event_ts": ["2026-01-01T00:00:00Z"] * 6,
            "batch_group": ["g0"] * 6,
            "speed": [100.0, 100.0, 110.0, 120.0, 100.0, 130.0],
            "tension": [10.0, 10.0, 11.0, 12.0, 10.0, 13.0],
            "waste_qty": [1.0, 2.0, 3.0, sentinel_test_target, sentinel_test_target + 1.0, 5.0],
        }
    )
    row_partitions = {0: "train", 1: "val", 2: "train", 3: "test", 4: "test", 5: "val"}

    seen_target_calls: list[list[object]] = []
    orig_canon = dup_mod.canonicalize_column

    def _spy_canonicalize(series: pd.Series, feature: FeatureContract):
        if feature.name == contract.target.feature.name:
            seen_target_calls.append(series.tolist())
        return orig_canon(series, feature)

    monkeypatch.setattr(dup_mod, "canonicalize_column", _spy_canonicalize)

    analysis = dup_mod.analyze_predictor_duplicates(
        df, contract=contract, row_partitions=row_partitions
    )
    assert len(seen_target_calls) == 1
    assert len(seen_target_calls[0]) == 4
    assert sentinel_test_target not in seen_target_calls[0]
    assert (sentinel_test_target + 1.0) not in seen_target_calls[0]
    assert analysis.cross_partition_test_equal_x_rows == (0, 1, 4)


def test_f02_exact_row_level_target_signature_classification() -> None:
    """F02: Classify each row by target-signature membership in the opposite dev partition."""
    import pandas as pd

    from taqamind.core.splitting._duplicate_detection import (
        analyze_predictor_duplicates,
        build_predictor_duplicate_issues,
    )

    contract = _build_contract()
    # Group A (speed=100, tension=10):
    #   train: row 0 (y=1.0), row 1 (y=2.0)
    #   val:   row 2 (y=1.0)
    #   -> row 0: in eq_x_eq_y ONLY; row 1: in eq_x_diff_y ONLY; row 2: in BOTH!
    # Group B (speed=200, tension=20):
    #   train: row 3 (y=1.0), row 4 (y=2.0)
    #   val:   row 5 (y=1.0), row 6 (y=2.0)
    #   -> rows 3,4,5,6: all in BOTH!
    df = pd.DataFrame(
        {
            "record_key": [f"k{i}" for i in range(7)],
            "event_ts": ["2026-01-01T00:00:00Z"] * 7,
            "batch_group": ["g0"] * 7,
            "speed": [100.0, 100.0, 100.0, 200.0, 200.0, 200.0, 200.0],
            "tension": [10.0, 10.0, 10.0, 20.0, 20.0, 20.0, 20.0],
            "waste_qty": [1.0, 2.0, 1.0, 1.0, 2.0, 1.0, 2.0],
        }
    )
    parts = {0: "train", 1: "train", 2: "val", 3: "train", 4: "train", 5: "val", 6: "val"}
    analysis = analyze_predictor_duplicates(df, contract=contract, row_partitions=parts)
    issues = {i.code: i for i in build_predictor_duplicate_issues(analysis)}

    assert issues["DUPLICATE_PREDICTORS_EQUAL_TARGET"].affected_rows == 6
    assert issues["DUPLICATE_PREDICTORS_EQUAL_TARGET"].row_samples == (0, 2, 3, 4, 5, 6)
    assert issues["EQUAL_PREDICTORS_DIFFERENT_TARGET"].affected_rows == 6
    assert issues["EQUAL_PREDICTORS_DIFFERENT_TARGET"].row_samples == (1, 2, 3, 4, 5, 6)


def test_f03_exact_integer_precision_above_2_pow_53_and_large_float_constant() -> None:
    """F03: Preserve int64+ precision > 2**53 and avoid variance overflow on huge constants."""
    import pandas as pd

    from taqamind.core.contracts import FeatureConstraints
    from taqamind.core.readiness import TrainingReadinessPolicy, evaluate_target_readiness

    int_target = FeatureContract(
        name="waste_qty",
        display_name="Waste Count",
        description="Exact integer target",
        data_type=DataType.INTEGER,
        role=FeatureRole.TARGET,
        availability=FeatureAvailability.POST_PRODUCTION,
        origin=FeatureOrigin.RECORDED,
        constraints=FeatureConstraints(minimum=float(2**53), minimum_inclusive=True),
        missing_policy=MissingValuePolicy.REJECT,
    )
    base = _build_contract()
    int_contract = base.model_copy(
        update={
            "target": TargetContract(
                target_id="waste_qty",
                feature=int_target,
                task_type=TaskType.REGRESSION,
                target_kind=TargetKind.COUNT,
                definition=TargetDefinition(definition="Count", granularity="batch"),
                confirmation=base.target.confirmation,
            )
        }
    )

    # 2**53 + 1 and 2**53 + 2 collapse to the same float64, but are distinct ints!
    s_distinct = pd.Series([2**53 + 1, 2**53 + 2], dtype="int64")
    issues_distinct = evaluate_target_readiness(
        s_distinct,
        contract=int_contract,
        policy=TrainingReadinessPolicy(
            min_rows=2,
            min_positive_targets=1,
            require_positive_targets=True,
            require_non_zero_variance=True,
            min_distinct_targets=2,
        ),
    )
    assert issues_distinct == []

    # Huge finite constant [1e308, 1e308] must still be detected as constant (ZERO_TARGET_VARIANCE)
    s_huge_const = pd.Series([1e308, 1e308], dtype="float64")
    issues_huge = evaluate_target_readiness(
        s_huge_const,
        contract=base,
        policy=TrainingReadinessPolicy(
            min_rows=2,
            require_positive_targets=False,
            require_non_zero_variance=True,
        ),
    )
    assert [i.code for i in issues_huge] == ["ZERO_TARGET_VARIANCE"]


def test_f04_f05_policy_authority_and_physical_row_alignment(tmp_path: Path) -> None:
    """F04/F05: Legacy readiness enforces default policy; conflicting policies raise."""
    import pytest

    from taqamind.core.readiness import TrainingReadinessPolicy

    contract = _build_contract()
    base_ts = datetime(2026, 1, 1, tzinfo=UTC)
    rows = ["record_key,event_ts,batch_group,speed,tension,waste_qty"]
    for idx in range(15):
        ts = (base_ts + timedelta(hours=idx)).isoformat()
        # Only test rows (idx >= 12) have positive targets; train has all zeros!
        y_val = 5.0 if idx >= 12 else 0.0
        rows.append(f"f4_{idx},{ts},grp{idx},{100 + idx},{10 + idx},{y_val}")

    storage, ds_reg, lin_reg, ctx, art = _ingest_to_engineered(
        tmp_path / "f04", "\n".join(rows) + "\n", contract
    )
    res = CoreTrainingReadinessChecker(storage, lin_reg).assess(
        context=ctx, artifact=art, contract=contract
    )
    manifest = CoreDatasetSplitter(storage, lin_reg).split(
        readiness=res,
        configuration=SplitConfiguration(
            strategy=SplitStrategy.TEMPORAL,
            train_ratio=0.6,
            validation_ratio=0.2,
            test_ratio=0.2,
            random_seed=42,
            justification="F04 test",
        ),
    )
    usage_reg = LocalRecordUsageRegistry(tmp_path / "f04" / "reg")

    # Legacy TrainingReadinessResult with policy=None and validator readiness_policy=None
    # MUST NOT silently skip mandatory train-partition checks!
    legacy_res = res.model_copy(update={"policy": None})
    leak_legacy = CoreLeakageValidator(storage, lin_reg, usage_reg).validate(
        readiness=legacy_res, manifest=manifest
    )
    assert not leak_legacy.eligible_for_training

    # Incompatible explicit policies must raise ValueError rather than silently overriding
    with pytest.raises(ValueError, match="Incompatible"):
        CoreLeakageValidator(
            storage,
            lin_reg,
            usage_reg,
            readiness_policy=TrainingReadinessPolicy(require_positive_targets=False),
        ).validate(readiness=res, manifest=manifest)

    # Contradictory policy configuration must raise ValueError
    with pytest.raises(ValueError):
        TrainingReadinessPolicy(min_rows=5, min_train_rows=10)
    with pytest.raises(ValueError):
        TrainingReadinessPolicy(require_positive_targets=True, min_positive_targets=0)


def test_f05_partition_row_samples_preserve_original_physical_positions() -> None:
    """F05: Sliced/reordered train positions must emit original physical dataset row positions."""
    import pandas as pd

    from taqamind.core.readiness import TrainingReadinessPolicy, evaluate_target_readiness

    contract = _build_contract()
    # Physical positions [2, 7, 11] in non-contiguous/reordered order [11, 2, 7]
    # where physical rows 2 and 11 are negative (disallowed).
    full_series = pd.Series([0.0] * 15, index=list(range(100, 115)))
    full_series.iloc[2] = -1.0
    full_series.iloc[11] = -3.0
    train_positions = [11, 2, 7]
    sliced = full_series.iloc[train_positions]

    issues = evaluate_target_readiness(
        sliced,
        contract=contract,
        policy=TrainingReadinessPolicy(
            require_positive_targets=False,
            allow_negative_targets=False,
        ),
        physical_positions=train_positions,
    )
    assert len(issues) == 1
    assert issues[0].code == "TARGET_OUT_OF_RANGE"
    assert issues[0].row_samples == (2, 11)


def test_f06_missing_or_invalid_predictors_reported_not_silently_skipped() -> None:
    """F06: Missing or invalid required predictor columns must produce structured diagnostics."""
    import pandas as pd

    from taqamind.core.splitting._duplicate_detection import (
        analyze_predictor_duplicates,
        build_predictor_duplicate_issues,
    )

    contract = _build_contract()
    df_missing = pd.DataFrame(
        {
            "record_key": ["k0", "k1"],
            "event_ts": ["2026-01-01T00:00:00Z", "2026-01-01T01:00:00Z"],
            "batch_group": ["g0", "g1"],
            "speed": [100.0, 100.0],
            # "tension" missing!
            "waste_qty": [1.0, 1.0],
        }
    )
    analysis = analyze_predictor_duplicates(
        df_missing, contract=contract, row_partitions={0: "train", 1: "val"}
    )
    assert analysis.missing_predictor_columns == ("tension",)
    issues = build_predictor_duplicate_issues(analysis)
    assert any(i.code == "MISSING_PREDICTOR_COLUMNS" for i in issues)


def test_adversarial_policy_weakening_through_readiness_result(tmp_path: Path) -> None:
    """Closure Gate 1: Caller cannot weaken policy inside TrainingReadinessResult to gain auth."""
    import pytest

    from taqamind.core.interfaces import TrainingAuthorization
    from taqamind.core.pipeline import CorePlatformServices
    from taqamind.core.readiness import TrainingReadinessPolicy

    contract = _build_contract()
    base_ts = datetime(2026, 1, 1, tzinfo=UTC)
    rows = ["record_key,event_ts,batch_group,speed,tension,waste_qty"]
    for idx in range(15):
        ts = (base_ts + timedelta(hours=idx)).isoformat()
        # Only test rows (idx >= 12) have positive targets; train has all zeros.
        y_val = 5.0 if idx >= 12 else 0.0
        rows.append(f"adv_{idx},{ts},grp{idx},{100 + idx},{10 + idx},{y_val}")

    storage, ds_reg, lin_reg, ctx, art = _ingest_to_engineered(
        tmp_path / "adv", "\n".join(rows) + "\n", contract
    )
    readiness = CoreTrainingReadinessChecker(storage, lin_reg).assess(
        context=ctx, artifact=art, contract=contract
    )
    assert readiness.eligible_for_split
    manifest = CoreDatasetSplitter(storage, lin_reg).split(
        readiness=readiness,
        configuration=SplitConfiguration(
            strategy=SplitStrategy.TEMPORAL,
            train_ratio=0.6,
            validation_ratio=0.2,
            test_ratio=0.2,
            random_seed=42,
            justification="Adversarial policy test",
        ),
    )
    usage_reg = LocalRecordUsageRegistry(tmp_path / "adv" / "reg")

    # Baseline: default validator blocks training because train has 0 positive targets
    baseline_leak = CoreLeakageValidator(storage, lin_reg, usage_reg).validate(
        readiness=readiness, manifest=manifest
    )
    assert not baseline_leak.eligible_for_training
    with pytest.raises(ValueError):
        TrainingAuthorization.from_validation(baseline_leak)

    # Adversarial attempt: swap a weaker policy into a valid TrainingReadinessResult
    weakened = readiness.model_copy(
        update={"policy": TrainingReadinessPolicy(require_positive_targets=False)}
    )
    with pytest.raises(ValueError, match="Incompatible readiness_policy"):
        CoreLeakageValidator(storage, lin_reg, usage_reg).validate(
            readiness=weakened, manifest=manifest
        )

    # Composition root with legitimate task-specific policy owns both stages consistently
    task_policy = TrainingReadinessPolicy(require_positive_targets=False)
    services = CorePlatformServices.create_local(
        tmp_path / "services", readiness_policy=task_policy
    )
    assert services.readiness_checker._policy == task_policy
    assert services.leakage_validator._readiness_policy == task_policy


def test_legacy_min_positive_targets_zero_backward_compat(tmp_path: Path) -> None:
    """Closure Gate 2: min_positive_targets=0 remains supported on legacy constructor."""
    import pytest

    from taqamind.core.readiness import TrainingReadinessPolicy

    contract = _build_contract()
    base_ts = datetime(2026, 1, 1, tzinfo=UTC)
    rows = ["record_key,event_ts,batch_group,speed,tension,waste_qty"]
    for idx in range(15):
        ts = (base_ts + timedelta(hours=idx)).isoformat()
        rows.append(f"leg_{idx},{ts},grp{idx},{100 + idx},{10 + idx},0.0")

    storage, ds_reg, lin_reg, ctx, art = _ingest_to_engineered(
        tmp_path / "leg0", "\n".join(rows) + "\n", contract
    )
    checker = CoreTrainingReadinessChecker(storage, lin_reg, min_positive_targets=0)
    assert checker._policy.min_positive_targets == 0
    assert checker._policy.require_positive_targets is False
    res = checker.assess(context=ctx, artifact=art, contract=contract)
    assert res.eligible_for_split

    # Direct contradictory policy construction still fails
    with pytest.raises(ValueError, match="require_positive_targets=True"):
        TrainingReadinessPolicy(require_positive_targets=True, min_positive_targets=0)


def test_integer_target_range_boundaries_above_2_pow_53() -> None:
    """Closure Gate 3: Integer target constraints above 2**53 preserve exact int bounds."""
    import pandas as pd

    from taqamind.core.contracts.feature import FeatureConstraints
    from taqamind.core.readiness import TrainingReadinessPolicy, evaluate_target_readiness

    base = 2**53
    base_contract = _build_contract()
    int_target_feature = base_contract.target.feature.model_copy(
        update={
            "name": "count_target",
            "data_type": DataType.INTEGER,
            "constraints": FeatureConstraints(
                minimum=base + 1,
                minimum_inclusive=True,
                maximum=base + 3,
                maximum_inclusive=False,
            ),
        }
    )
    contract = base_contract.model_copy(
        update={"target": base_contract.target.model_copy(update={"feature": int_target_feature})}
    )
    # Verify FeatureConstraints preserved exact int bounds rather than float64
    assert isinstance(contract.target.feature.constraints.minimum, int)
    assert isinstance(contract.target.feature.constraints.maximum, int)

    series = pd.Series([base, base + 1, base + 2, base + 3], dtype="object")
    issues = evaluate_target_readiness(
        series,
        contract=contract,
        policy=TrainingReadinessPolicy(min_rows=4, min_positive_targets=1),
    )
    assert len(issues) == 1
    assert issues[0].code == "TARGET_OUT_OF_RANGE"
    assert issues[0].affected_rows == 2
    assert issues[0].row_samples == (0, 3)


def test_invalid_development_target_during_duplicate_canonicalization() -> None:
    """Closure Gate 3: Invalid dev targets emit structured physical-row diagnostics."""
    import pandas as pd

    from taqamind.core.splitting._duplicate_detection import (
        analyze_predictor_duplicates,
        build_predictor_duplicate_issues,
    )

    contract = _build_contract()
    # Physical row 0 is test (invalid target 'bad_test' must NOT be canonicalized or fail);
    # Physical row 2 is train with invalid target 'not_a_number' -> must map to physical pos 2.
    df = pd.DataFrame(
        {
            "record_key": ["k0", "k1", "k2", "k3"],
            "event_ts": [
                "2026-01-01T00:00:00Z",
                "2026-01-01T01:00:00Z",
                "2026-01-01T02:00:00Z",
                "2026-01-01T03:00:00Z",
            ],
            "batch_group": ["g0", "g1", "g2", "g3"],
            "speed": [100.0, 100.0, 100.0, 100.0],
            "tension": [10.0, 10.0, 10.0, 10.0],
            "waste_qty": ["bad_test", "1.0", "not_a_number", "2.0"],
        }
    )
    analysis = analyze_predictor_duplicates(
        df,
        contract=contract,
        row_partitions={0: "test", 1: "train", 2: "train", 3: "val"},
    )
    assert analysis.invalid_target_column == "waste_qty"
    assert analysis.invalid_target_positions == (2,)
    issues = build_predictor_duplicate_issues(analysis)
    assert len(issues) == 1
    assert issues[0].code == "INVALID_TARGET_VALUES"
    assert issues[0].row_samples == (2,)
    assert issues[0].affected_rows == 1
