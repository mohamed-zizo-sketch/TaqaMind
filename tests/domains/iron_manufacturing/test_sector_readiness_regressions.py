"""Regression tests for Iron Manufacturing Checkpoint B (IR-R01 through IR-R11).

Covers:
- IR-R01: Independent hand-calculated formula verification for all 11 V1 derived features,
  declarative RowLocalExpr usage on WP05+, Int64 semantics, row alignment, immutability,
  and deprecated legacy helper parity.
- IR-R02: Optional derived feature dependencies (absent optional column, present optional
  column with nulls, required dependency absent, training/prediction parity, CIR-IRON-001).
- IR-R04: Preservation of existing Energy V2 100% utilization fallback semantics.
- IR-R05: UTC timestamp semantics (UTC, +/- offsets, naive, invalid, nullable Int64).
- IR-R06: Hardened strict unit conversion (booleans, mixed object bools, non-numeric strings,
  +/-inf, overflow, numeric strings, missing values, EN/AR headers, row alignment).
- IR-R07: Candidate model parameter compatibility against WP05/WP06 allowlist.
- IR-R08: Authoritative Core contract & trainer implementation provenance.
- IR-R09: REM-02 prediction observation separation & zero-retraining verification.
- IR-R10: Protected evaluation boundary — direct eng_df slicing permanently blocked.
- IR-R11: Pre-read CSV byte bounds and SafeCsvReader verification.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib
import importlib.util
import io
import math
import tracemalloc
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import Pipeline as SklearnPipeline

from taqamind.core.automl.trainer import (
    ControlledAutoMLTrainer,
)
from taqamind.core.automl.trainer import (
    TabularPreprocessor as CoreAutoMLPreprocessor,
)
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.feature_engineering import DeterministicFeatureEngineer
from taqamind.core.ingestion.safe_csv import SafeCsvError
from taqamind.core.interfaces import (
    ArtifactFormat,
    ArtifactReference,
    DataAccessDeniedError,
    DatasetArtifact,
    DatasetColumnSchema,
    DatasetMetadata,
    DatasetState,
    ExecutionStatus,
    ModelFamily,
    ModelScope,
    ModelStatus,
    PipelineContext,
    PromotionComparison,
    RecordScope,
    RegressionMetric,
    calculate_bytes_sha256,
)
from taqamind.core.preprocessing import TabularPreprocessor
from taqamind.core.registry import LocalDatasetArtifactStorage
from taqamind.domains.iron_manufacturing import (
    DOMAIN_ID,
    IronEnergyPipelineService,
    IronManufacturingPipeline,
    build_synthetic_iron_energy_confirmation,
    generate_synthetic_iron_energy_dataset,
    get_iron_energy_dataset_contract,
    get_iron_task,
    make_synthetic_confirmation,
)
from taqamind.domains.iron_manufacturing._core_compat import (
    CoreBaselineProfile,
    CoreCapabilityError,
    calculate_authoritative_contract_sha256,
    core_requires_declarative_transforms,
    core_supports_verified_csv_policy,
    core_uses_rem02_prediction_observations,
    read_verified_artifact_dataframe,
    resolve_core_capability_contract,
    resolve_trainer_implementation_sha256,
    validate_sha256_digest,
)
from taqamind.domains.iron_manufacturing.common.energy_formulas import (
    compute_theoretical_nameplate_energy_kwh,
)
from taqamind.domains.iron_manufacturing.common.normalization import read_bounded_csv_bytes
from taqamind.domains.iron_manufacturing.common.synthetic import (
    generate_synthetic_eaf_dataset,
    generate_synthetic_rebar_dataset,
    generate_synthetic_scrap_yard_dataset,
)
from taqamind.domains.iron_manufacturing.common.units import (
    UnitConversionError,
    convert_series_unit,
)
from taqamind.domains.iron_manufacturing.processes.eaf_meltshop import (
    EAF_PROCESS_ID,
    build_eaf_derived_feature_specs,
    engineer_eaf_features,
)
from taqamind.domains.iron_manufacturing.processes.rebar_hot_rolling import (
    build_rebar_derived_feature_specs,
    engineer_rebar_features,
)
from taqamind.domains.iron_manufacturing.processes.scrap_yard_reception import (
    build_scrap_yard_derived_feature_specs,
    engineer_scrap_yard_features,
)
from taqamind.domains.iron_manufacturing.services.training_service import (
    IronTrainingService,
    build_default_training_configuration,
)
from tests.domains.iron_manufacturing.conftest import FACTORY_A_ID, FACTORY_B_ID


def _run_fe_on_frame(
    storage_dir: Path,
    process_id: str,
    df: pd.DataFrame,
    *,
    purpose: DatasetPurpose = DatasetPurpose.TRAINING,
) -> tuple[object, pd.DataFrame | None]:
    """Run Core DeterministicFeatureEngineer on a CLEANED artifact and return result + output df."""
    conf = make_synthetic_confirmation()
    task = get_iron_task(process_id, confirmation=conf)
    contract = task.dataset_contract
    storage = LocalDatasetArtifactStorage(storage_dir)
    fid = FACTORY_A_ID
    ctx = PipelineContext.from_task(
        factory_id=fid,
        dataset_revision_id=uuid4(),
        task=task,
        purpose=purpose,
        model_version_id=uuid4() if purpose == DatasetPurpose.PREDICTION else None,
    )
    raw_bytes = df.to_csv(index=False).encode("utf-8")
    ref = ArtifactReference(
        factory_id=fid,
        format=ArtifactFormat.CSV,
        content_sha256=calculate_bytes_sha256(raw_bytes),
        size_bytes=len(raw_bytes),
    )
    storage.put(factory_id=fid, reference=ref, stream=io.BytesIO(raw_bytes))
    cols = tuple(DatasetColumnSchema(name=str(c), physical_dtype="string") for c in df.columns)
    m = DatasetMetadata.create_raw(context=ctx, source_file_sha256=ref.content_sha256)
    m = m.derive(
        context=ctx,
        state=DatasetState.INGESTED,
        row_count=len(df),
        columns=cols,
        operation="ingest",
        implementation_version="0.1.0",
        description="test ingest",
    )
    m = m.derive(
        context=ctx,
        state=DatasetState.MAPPED,
        row_count=len(df),
        columns=cols,
        operation="map",
        implementation_version="0.1.0",
        description="test map",
    )
    m = m.derive(
        context=ctx,
        state=DatasetState.CLEANED,
        row_count=len(df),
        columns=cols,
        operation="clean",
        implementation_version="0.1.0",
        description="test clean",
    )
    cleaned_art = DatasetArtifact(metadata=m, reference=ref)

    specs_map = {
        "eaf_meltshop": build_eaf_derived_feature_specs(),
        "rebar_hot_rolling": build_rebar_derived_feature_specs(),
        "scrap_yard_reception": build_scrap_yard_derived_feature_specs(),
    }
    fe = DeterministicFeatureEngineer(storage, derived_specs=specs_map[process_id])
    res = fe.engineer(context=ctx, artifact=cleaned_art, contract=contract)
    if res.output_artifact is None:
        return res, None
    out_df = read_verified_artifact_dataframe(storage, fid, res.output_artifact)
    return res, out_df


# ---------------------------------------------------------------------------
# IR-R01: Hand-calculated V1 declarative formulas, dtypes, alignment, immutability
# ---------------------------------------------------------------------------


def test_ir_r01_v1_specs_use_declarative_transforms_on_wp05() -> None:
    all_specs = (
        build_eaf_derived_feature_specs()
        + build_rebar_derived_feature_specs()
        + build_scrap_yard_derived_feature_specs()
    )
    assert len(all_specs) == 11
    if core_requires_declarative_transforms():
        for spec in all_specs:
            assert getattr(spec, "transform", None) is not None
            assert getattr(spec, "compute", None) is None
    else:
        for spec in all_specs:
            assert spec.compute is not None


def test_ir_r01_eaf_hand_calculated_formulas_and_edge_cases(storage_root: Path) -> None:
    df = generate_synthetic_eaf_dataset(n_rows=3, seed=10, include_target=True)
    # Overwrite numeric inputs with exact hand-calculated values (including edge cases)
    df.loc[0, "planned_scrap_mass_t"] = 30.0
    df.loc[0, "planned_dri_mass_t"] = 70.0
    df.loc[0, "planned_tap_mass_t"] = 92.0
    df.loc[0, "planned_lime_flux_kg"] = 4500.0
    df.loc[0, "planned_oxygen_nm3"] = 3500.0
    df.loc[0, "expected_scrap_contaminant_pct"] = 4.0

    # Row 1: 100% scrap (dri=0), missing optional lime/oxygen
    df.loc[1, "planned_scrap_mass_t"] = 100.0
    df.loc[1, "planned_dri_mass_t"] = 0.0
    df.loc[1, "planned_tap_mass_t"] = 90.0
    df.loc[1, "planned_lime_flux_kg"] = np.nan
    df.loc[1, "planned_oxygen_nm3"] = np.nan
    df.loc[1, "expected_scrap_contaminant_pct"] = 0.0

    # Row 2: 50/50 split with missing contaminant pct
    df.loc[2, "planned_scrap_mass_t"] = 40.0
    df.loc[2, "planned_dri_mass_t"] = 40.0
    df.loc[2, "planned_tap_mass_t"] = 72.0
    df.loc[2, "planned_lime_flux_kg"] = 3200.0
    df.loc[2, "planned_oxygen_nm3"] = 2400.0
    df.loc[2, "expected_scrap_contaminant_pct"] = np.nan

    before = df.copy(deep=True)
    res, out_df = _run_fe_on_frame(storage_root / "eaf_fe", "eaf_meltshop", df)
    assert res.status == ExecutionStatus.SUCCEEDED  # type: ignore[attr-defined]
    assert out_df is not None
    pd.testing.assert_frame_equal(df, before)
    assert len(out_df) == 3

    # Row 0 independent hand calculations
    assert math.isclose(
        float(out_df.loc[0, "planned_total_metallic_charge_t"]), 100.0, rel_tol=1e-9
    )
    assert math.isclose(float(out_df.loc[0, "planned_dri_share_pct"]), 70.0, rel_tol=1e-9)
    assert math.isclose(
        float(out_df.loc[0, "planned_charge_to_tap_ratio"]), 100.0 / 92.0, rel_tol=1e-9
    )
    assert math.isclose(float(out_df.loc[0, "planned_flux_kg_per_t_charge"]), 45.0, rel_tol=1e-9)
    assert math.isclose(float(out_df.loc[0, "planned_oxygen_nm3_per_t_charge"]), 35.0, rel_tol=1e-9)
    assert math.isclose(float(out_df.loc[0, "planned_expected_dirt_mass_t"]), 1.2, rel_tol=1e-9)

    # Row 1 missing optional inputs propagate missingness cleanly
    assert math.isclose(
        float(out_df.loc[1, "planned_total_metallic_charge_t"]), 100.0, rel_tol=1e-9
    )
    assert math.isclose(float(out_df.loc[1, "planned_dri_share_pct"]), 0.0, abs_tol=1e-12)
    assert pd.isna(out_df.loc[1, "planned_flux_kg_per_t_charge"])
    assert pd.isna(out_df.loc[1, "planned_oxygen_nm3_per_t_charge"])
    assert math.isclose(float(out_df.loc[1, "planned_expected_dirt_mass_t"]), 0.0, abs_tol=1e-12)

    # Row 2 missing contaminant pct -> missing expected dirt
    assert math.isclose(float(out_df.loc[2, "planned_dri_share_pct"]), 50.0, rel_tol=1e-9)
    assert pd.isna(out_df.loc[2, "planned_expected_dirt_mass_t"])

    # Deprecated legacy helper parity check
    leg = engineer_eaf_features(df)
    assert math.isclose(float(leg.loc[0, "planned_expected_dirt_mass_t"]), 1.2, rel_tol=1e-9)


def test_ir_r01_rebar_hand_calculated_formulas_and_int64_flag(storage_root: Path) -> None:
    df = generate_synthetic_rebar_dataset(n_rows=3, seed=11, include_target=True)
    df.loc[0, "planned_input_billet_mass_t"] = 120.0
    df.loc[0, "planned_billet_count"] = 75
    df.loc[0, "slitting_strands_count"] = 3

    df.loc[1, "planned_input_billet_mass_t"] = 80.0
    df.loc[1, "planned_billet_count"] = 50
    df.loc[1, "slitting_strands_count"] = 1

    df.loc[2, "planned_input_billet_mass_t"] = 50.0
    df["planned_billet_count"] = df["planned_billet_count"].astype("Int64")
    df["slitting_strands_count"] = df["slitting_strands_count"].astype("Int64")
    df.loc[2, "planned_billet_count"] = pd.NA
    df.loc[2, "slitting_strands_count"] = pd.NA

    res, out_df = _run_fe_on_frame(storage_root / "rebar_fe", "rebar_hot_rolling", df)
    assert res.status == ExecutionStatus.SUCCEEDED  # type: ignore[attr-defined]
    assert out_df is not None

    assert math.isclose(
        float(out_df.loc[0, "planned_input_billet_mass_kg"]), 120_000.0, rel_tol=1e-9
    )
    assert math.isclose(float(out_df.loc[0, "planned_single_billet_mass_t"]), 1.6, rel_tol=1e-9)
    if core_requires_declarative_transforms():
        assert out_df.loc[0, "is_multi_slit_flag"] == "1"
        assert out_df.loc[1, "is_multi_slit_flag"] == "0"
    else:
        # Pre-WP05 develop Core writes float-serialized numeric columns; verify exact integer values
        # and verify the spec itself emits nullable Int64.
        assert float(out_df.loc[0, "is_multi_slit_flag"]) == 1.0
        assert float(out_df.loc[1, "is_multi_slit_flag"]) == 0.0
        multi_spec = next(
            s for s in build_rebar_derived_feature_specs() if s.feature_name == "is_multi_slit_flag"
        )
        direct_out = multi_spec.compute(df)
        assert str(direct_out.dtype) == "Int64"
        assert int(direct_out.iloc[0]) == 1
        assert int(direct_out.iloc[1]) == 0
        assert pd.isna(direct_out.iloc[2])
    assert pd.isna(out_df.loc[2, "planned_single_billet_mass_t"])
    assert pd.isna(out_df.loc[2, "is_multi_slit_flag"])

    leg = engineer_rebar_features(df)
    assert str(leg["is_multi_slit_flag"].dtype) == "Int64"
    assert int(leg.loc[0, "is_multi_slit_flag"]) == 1
    assert int(leg.loc[1, "is_multi_slit_flag"]) == 0
    assert pd.isna(leg.loc[2, "is_multi_slit_flag"])


# ---------------------------------------------------------------------------
# IR-R05: UTC timestamp semantics for scrap_yard_reception entry_hour_of_day
# ---------------------------------------------------------------------------


def test_ir_r05_scrap_yard_utc_timestamp_semantics(storage_root: Path) -> None:
    df = generate_synthetic_scrap_yard_dataset(n_rows=4, seed=12, include_target=True)
    df.loc[0, "gross_delivery_mass_kg"] = 25_000.0
    df.loc[0, "entry_ts"] = "2026-01-15T14:30:00Z"  # UTC 14
    df.loc[1, "gross_delivery_mass_kg"] = 18_500.0
    df.loc[1, "entry_ts"] = "2026-01-15T14:30:00+02:00"  # Cairo +02 -> UTC 12
    df.loc[2, "gross_delivery_mass_kg"] = 20_000.0
    df.loc[2, "entry_ts"] = "2026-01-15T22:15:00-05:00"  # -05 -> next day UTC 03
    df.loc[3, "gross_delivery_mass_kg"] = 15_000.0
    df.loc[3, "entry_ts"] = "2026-01-15T08:45:00"  # naive -> UTC 08

    res, out_df = _run_fe_on_frame(storage_root / "scrap_fe", "scrap_yard_reception", df)
    assert res.status == ExecutionStatus.SUCCEEDED  # type: ignore[attr-defined]
    assert out_df is not None

    assert math.isclose(float(out_df.loc[0, "delivery_mass_metric_ton"]), 25.0, rel_tol=1e-9)
    assert math.isclose(float(out_df.loc[1, "delivery_mass_metric_ton"]), 18.5, rel_tol=1e-9)
    if core_requires_declarative_transforms():
        assert [out_df.loc[i, "entry_hour_of_day"] for i in range(4)] == ["14", "12", "3", "8"]
    else:
        assert [int(float(out_df.loc[i, "entry_hour_of_day"])) for i in range(4)] == [14, 12, 3, 8]
        hr_spec = next(
            s
            for s in build_scrap_yard_derived_feature_specs()
            if s.feature_name == "entry_hour_of_day"
        )
        direct_hr = hr_spec.compute(df)
        assert str(direct_hr.dtype) == "Int64"
        assert direct_hr.tolist() == [14, 12, 3, 8]

    # Deprecated helper preserves UTC + Int64 and rejects invalid timestamps strictly
    leg = engineer_scrap_yard_features(df)
    assert str(leg["entry_hour_of_day"].dtype) == "Int64"
    assert leg["entry_hour_of_day"].tolist() == [14, 12, 3, 8]

    bad_df = df.copy()
    bad_df.loc[0, "entry_ts"] = "not-a-timestamp"
    with pytest.raises(ValueError, match="Invalid datetime"):
        engineer_scrap_yard_features(bad_df)

    # Core FE strictly rejects invalid timestamps (WP05 returns BLOCKED; develop raises ValueError)
    if core_requires_declarative_transforms():
        bad_res, _ = _run_fe_on_frame(storage_root / "scrap_bad", "scrap_yard_reception", bad_df)
        assert bad_res.status != ExecutionStatus.SUCCEEDED  # type: ignore[attr-defined]
    else:
        with pytest.raises(ValueError, match="Invalid datetime"):
            _run_fe_on_frame(storage_root / "scrap_bad", "scrap_yard_reception", bad_df)


# ---------------------------------------------------------------------------
# IR-R02: Optional derived feature dependencies & CIR-IRON-001 behavior
# ---------------------------------------------------------------------------


def test_ir_r02_optional_dependencies_and_training_prediction_parity(storage_root: Path) -> None:
    # 1) Optional input columns present with nulls -> succeeds on both training & prediction
    df_nulls = generate_synthetic_eaf_dataset(n_rows=4, seed=20, include_target=True)
    df_nulls.loc[:, "planned_lime_flux_kg"] = np.nan
    df_nulls.loc[:, "planned_oxygen_nm3"] = np.nan
    df_nulls.loc[:, "expected_scrap_contaminant_pct"] = np.nan

    res_tr, out_tr = _run_fe_on_frame(
        storage_root / "opt_null_tr", "eaf_meltshop", df_nulls, purpose=DatasetPurpose.TRAINING
    )
    assert res_tr.status == ExecutionStatus.SUCCEEDED  # type: ignore[attr-defined]
    assert out_tr is not None
    assert out_tr["planned_flux_kg_per_t_charge"].isna().all()
    assert out_tr["planned_oxygen_nm3_per_t_charge"].isna().all()
    assert out_tr["planned_expected_dirt_mass_t"].isna().all()

    df_pred_nulls = df_nulls.drop(columns=["metallic_waste_loss_t"])
    res_pr, out_pr = _run_fe_on_frame(
        storage_root / "opt_null_pr",
        "eaf_meltshop",
        df_pred_nulls,
        purpose=DatasetPurpose.PREDICTION,
    )
    assert res_pr.status == ExecutionStatus.SUCCEEDED  # type: ignore[attr-defined]
    assert out_pr is not None
    assert out_pr["planned_flux_kg_per_t_charge"].isna().all()

    # 2) Required dependency absent -> MUST block on both baselines
    df_no_req = df_nulls.drop(columns=["planned_dri_mass_t"])
    res_req, _ = _run_fe_on_frame(storage_root / "opt_no_req", "eaf_meltshop", df_no_req)
    assert res_req.status == ExecutionStatus.BLOCKED  # type: ignore[attr-defined]

    # 3) Optional input columns omitted entirely -> documents CIR-IRON-001 blockage on Core
    df_absent = generate_synthetic_eaf_dataset(n_rows=4, seed=21, include_target=True).drop(
        columns=["planned_lime_flux_kg", "planned_oxygen_nm3", "expected_scrap_contaminant_pct"]
    )
    res_abs, _ = _run_fe_on_frame(storage_root / "opt_absent", "eaf_meltshop", df_absent)
    assert res_abs.status == ExecutionStatus.BLOCKED  # type: ignore[attr-defined]
    codes = {i.code for i in res_abs.report.issues}  # type: ignore[attr-defined]
    assert "MISSING_DERIVED_DEPENDENCIES" in codes

    # 4) Verify no required V1 derived feature depends on optional inputs
    for proc in ("eaf_meltshop", "rebar_hot_rolling", "scrap_yard_reception"):
        contract = get_iron_task(proc).dataset_contract
        for feat in contract.features:
            if feat.origin.value == "derived" and feat.required:
                for dep_name in feat.derived_from:
                    assert contract.get_feature(dep_name).required


# ---------------------------------------------------------------------------
# IR-R04: Energy V2 fallback semantics strictly preserved
# ---------------------------------------------------------------------------


def test_ir_r04_energy_v2_utilization_fallback_preserved() -> None:
    kw = pd.Series([85_000.0, 85_000.0])
    dur = pd.Series([1.0, 1.0])
    util = pd.Series([65.0, np.nan])
    out = compute_theoretical_nameplate_energy_kwh(kw, dur, util)
    assert math.isclose(float(out.iloc[0]), 55_250.0, rel_tol=1e-9)
    # Existing 100% fallback MUST NOT be silently changed without scientific approval
    assert math.isclose(float(out.iloc[1]), 85_000.0, rel_tol=1e-9)


# ---------------------------------------------------------------------------
# IR-R06: Strict unit conversion hardening
# ---------------------------------------------------------------------------


def test_ir_r06_strict_unit_conversion_rejects_booleans_strings_inf_and_overflow() -> None:
    # Legitimate numeric strings & missing values preserved with original index and immutability
    valid = pd.Series(["1000.0", "2500.5", None, np.nan], index=[10, 20, 30, 40], name="mass")
    snap = valid.copy(deep=True)
    res = convert_series_unit(valid, "kg", "metric_ton")
    pd.testing.assert_series_equal(valid, snap)
    assert list(res.index) == [10, 20, 30, 40]
    assert math.isclose(float(res.loc[10]), 1.0, rel_tol=1e-9)
    assert math.isclose(float(res.loc[20]), 2.5005, rel_tol=1e-9)
    assert pd.isna(res.loc[30])
    assert pd.isna(res.loc[40])

    # Malformed numeric values, booleans, mixed bools, inf, and overflow MUST fail explicitly
    bad_series = [
        pd.Series([True, False]),
        pd.Series([np.bool_(True), np.bool_(False)]),
        pd.Series([1000.0, True, "2000"], dtype=object),
        pd.Series(["1000", "bad_text", None]),
        pd.Series([np.inf, 10.0]),
        pd.Series([-np.inf, 10.0]),
        pd.Series([1e308]),  # overflows float64 when multiplied by 1000.0
    ]
    for s in bad_series:
        with pytest.raises(UnitConversionError):
            convert_series_unit(s, "metric_ton", "kg")

    # Identity conversion also enforces strict validation
    with pytest.raises(UnitConversionError):
        convert_series_unit(pd.Series(["10", "corrupt"]), "kg", "kg")


def test_ir_r06_unit_mapper_blocks_malformed_numeric_csv_during_conversion(
    tmp_path: Path, storage_root: Path
) -> None:
    df = generate_synthetic_eaf_dataset(n_rows=8, seed=31, include_target=True)
    df["planned_scrap_mass_t"] = df["planned_scrap_mass_t"].astype(object)
    df.loc[0, "planned_scrap_mass_t"] = "not_a_number"
    csv_path = tmp_path / "bad_numeric_unit.csv"
    df.to_csv(csv_path, index=False)

    pipe = IronManufacturingPipeline(
        storage_root=storage_root,
        unit_overrides={"planned_scrap_mass_t": "kg"},
    )
    res = pipe.validate_dataset(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=csv_path,
        purpose=DatasetPurpose.TRAINING,
        confirm_all_proposed_mappings=True,
    )
    assert res["status"] == "blocked"
    assert res["stage"] == "column_mapping"
    assert any(i["code"] == "INVALID_UNIT_CONVERSION" for i in res["issues"])


# ---------------------------------------------------------------------------
# IR-R07 & IR-R08: Candidate parameter allowlist & canonical provenance
# ---------------------------------------------------------------------------


def test_ir_r07_candidate_parameters_strictly_supported() -> None:
    allowed_params_by_family: dict[ModelFamily, set[str]] = {
        ModelFamily.DUMMY_REGRESSOR: {"strategy"},
        ModelFamily.HISTORICAL_RATE: set(),
        ModelFamily.RIDGE: {"alpha"},
        ModelFamily.ELASTIC_NET: {"alpha", "l1_ratio", "max_iter"},
        ModelFamily.RANDOM_FOREST: {"n_estimators", "max_depth"},
        ModelFamily.HIST_GRADIENT_BOOSTING: {"max_iter", "learning_rate", "max_depth"},
        ModelFamily.XGBOOST: {"n_estimators", "max_depth", "learning_rate"},
        ModelFamily.HURDLE_REGRESSION: {"max_iter"},
    }
    for proc in ("eaf_meltshop", "rebar_hot_rolling", "scrap_yard_reception"):
        contract = get_iron_task(proc).dataset_contract
        cfg = build_default_training_configuration(
            contract=contract, zero_target_fraction=0.25, include_xgboost=True
        )
        families = {c.family for c in cfg.candidates}
        assert ModelFamily.DUMMY_REGRESSOR in families
        assert ModelFamily.HISTORICAL_RATE in families
        assert ModelFamily.HURDLE_REGRESSION in families
        for cand in cfg.candidates:
            param_names = set(cand.parameter_map.keys())
            assert param_names.issubset(allowed_params_by_family[cand.family]), (
                f"Unsupported parameter(s) for {cand.family}: "
                f"{param_names - allowed_params_by_family[cand.family]}"
            )


def test_ir_r08_authoritative_provenance_no_silent_fallback(
    pipeline: IronManufacturingPipeline,
) -> None:
    contract = get_iron_task("eaf_meltshop").dataset_contract
    digest = calculate_authoritative_contract_sha256(contract)
    assert len(digest) == 64

    # If a trainer claims an authoritative implementation_sha256 property with invalid value,
    # resolver MUST raise rather than silently falling back.
    class _BrokenAuthoritativeTrainer:
        @property
        def implementation_sha256(self) -> str:
            return "bad"

    with pytest.raises(ValueError, match="64-char"):
        resolve_trainer_implementation_sha256(
            _BrokenAuthoritativeTrainer(),  # type: ignore[arg-type]
            legacy_fallback_fn=lambda: "0" * 64,
        )

    resolved = resolve_trainer_implementation_sha256(
        pipeline.model_trainer,
        legacy_fallback_fn=lambda: "0" * 64,
    )
    assert len(resolved) == 64


# ---------------------------------------------------------------------------
# IR-R09 & IR-R10: REM-02 observation isolation & protected evaluation boundary
# ---------------------------------------------------------------------------


def _snapshot_tree_hashes(root: Path, pattern: str) -> dict[str, str]:
    """Deterministically hash all matching files under a registry subtree."""
    if not root.exists():
        return {}
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob(pattern))
        if p.is_file()
    }


def _enter_zero_retraining_spies(stack: ExitStack) -> list[object]:
    """Install strict fit/train spies including CandidatePreprocessor when present."""
    spies: list[object] = [
        stack.enter_context(
            patch.object(
                IronTrainingService,
                "run_training",
                side_effect=AssertionError("Training service must NOT run during prediction!"),
            )
        ),
        stack.enter_context(
            patch.object(
                ControlledAutoMLTrainer,
                "train",
                side_effect=AssertionError("Trainer must NOT run during prediction!"),
            )
        ),
        stack.enter_context(
            patch.object(
                CoreAutoMLPreprocessor,
                "fit",
                side_effect=AssertionError("CoreAutoMLPreprocessor.fit called!"),
            )
        ),
        stack.enter_context(
            patch.object(
                SklearnPipeline,
                "fit",
                side_effect=AssertionError("SklearnPipeline.fit called!"),
            )
        ),
        stack.enter_context(
            patch.object(
                SklearnPipeline,
                "fit_transform",
                side_effect=AssertionError("SklearnPipeline.fit_transform called!"),
            )
        ),
        stack.enter_context(
            patch.object(
                TabularPreprocessor,
                "fit",
                side_effect=AssertionError("TabularPreprocessor.fit called!"),
            )
        ),
        stack.enter_context(
            patch.object(
                TabularPreprocessor,
                "fit_transform",
                side_effect=AssertionError("TabularPreprocessor.fit_transform called!"),
            )
        ),
        stack.enter_context(
            patch.object(
                Ridge,
                "fit",
                side_effect=AssertionError("Ridge.fit called during prediction!"),
            )
        ),
        stack.enter_context(
            patch.object(
                HistGradientBoostingRegressor,
                "fit",
                side_effect=AssertionError("HistGradientBoostingRegressor.fit called!"),
            )
        ),
    ]
    if importlib.util.find_spec("taqamind.core.automl.candidate_preprocessing") is not None:
        cp_mod = importlib.import_module("taqamind.core.automl.candidate_preprocessing")
        spies.append(
            stack.enter_context(
                patch.object(
                    cp_mod.CandidatePreprocessor,
                    "fit",
                    side_effect=AssertionError("CandidatePreprocessor.fit called!"),
                )
            )
        )
        spies.append(
            stack.enter_context(
                patch.object(
                    cp_mod.CandidatePreprocessor,
                    "_fit_validated",
                    side_effect=AssertionError("CandidatePreprocessor._fit_validated called!"),
                )
            )
        )
    return spies


def test_ir_r09_and_r10_retrain_blocks_direct_test_access_and_prediction_preserves_memberships(
    storage_root: Path,
    tmp_path: Path,
    synthetic_confirmation,
) -> None:
    pipe = IronManufacturingPipeline(storage_root=storage_root)
    c1 = tmp_path / "eaf_t1.csv"
    c2 = tmp_path / "eaf_t2.csv"
    cp = tmp_path / "eaf_p.csv"
    df_t1 = generate_synthetic_eaf_dataset(
        n_rows=60, seed=1, start_index=1, start_date="2026-01-01T06:00:00"
    )
    df_t1.to_csv(c1, index=False)
    generate_synthetic_eaf_dataset(
        n_rows=60, seed=2, start_index=201, start_date="2026-05-01T06:00:00"
    ).to_csv(c2, index=False)

    # Mix 2 historical rows + 4 unseen prediction rows in explicit order
    known_rows = df_t1.drop(columns=["metallic_waste_loss_t"]).head(2)
    unseen_rows = generate_synthetic_eaf_dataset(
        n_rows=4, seed=3, include_target=False, start_index=901, start_date="2026-08-01T06:00:00"
    )
    mixed_pred_df = pd.concat([known_rows, unseen_rows], ignore_index=True)
    mixed_pred_df.to_csv(cp, index=False)
    expected_heat_ids = mixed_pred_df["heat_id"].astype(str).tolist()

    o1 = pipe.train_initial(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=c1,
        confirmation=synthetic_confirmation,
    )
    assert o1.status == "succeeded"

    # IR-R10: Retraining MUST NOT call _compare_active_vs_challenger_on_test
    with patch.object(
        IronTrainingService,
        "_compare_active_vs_challenger_on_test",
        side_effect=AssertionError("Direct protected-test helper must not be called!"),
    ) as spy_cmp:
        o2 = pipe.retrain(
            factory_id=FACTORY_A_ID,
            process_id="eaf_meltshop",
            csv_path=c2,
            confirmation=synthetic_confirmation,
        )
    assert o2.status == "succeeded"
    assert spy_cmp.call_count == 0
    assert o2.promotion_comparison is None

    # Direct invocation of the blocked helper must raise DataAccessDeniedError
    contract = get_iron_task("eaf_meltshop", confirmation=synthetic_confirmation).dataset_contract
    with pytest.raises(DataAccessDeniedError, match="DIRECT_PROTECTED_TEST_ACCESS_BLOCKED"):
        pipe.training_service._compare_active_vs_challenger_on_test(
            scope=o1.active_model_entry.version.scope,  # type: ignore[union-attr]
            active_entry=o1.active_model_entry,  # type: ignore[union-attr]
            challenger_entry=o2.model_entry,  # type: ignore[union-attr]
            manifest=o2.split_manifest,  # type: ignore[union-attr]
            eng_df=pd.DataFrame(),
            lineage_summary=o2.lineage_summary,  # type: ignore[union-attr]
            contract=contract,
            minimum_improvement_pct=5.0,
        )

    # IR-C03: Capture authoritative before-state (API + deterministic content hashes)
    rec_scope = RecordScope(
        factory_id=FACTORY_A_ID,
        domain=DOMAIN_ID,
        process="eaf_meltshop",
        dataset_id=contract.dataset_id,
        identity_namespace="production_record",
    )
    assert o1.split_manifest is not None
    assert o2.split_manifest is not None
    membership_o1_before = pipe.lineage_registry.get_membership(
        scope=rec_scope, dataset_revision_id=o1.split_manifest.dataset_revision_id
    )
    membership_o2_before = pipe.lineage_registry.get_membership(
        scope=rec_scope, dataset_revision_id=o2.split_manifest.dataset_revision_id
    )
    memberships_hash_before = _snapshot_tree_hashes(
        storage_root / "lineage_registry", "memberships/*.json"
    )
    identities_hash_before = _snapshot_tree_hashes(
        storage_root / "lineage_registry", "identities/*.json"
    )
    versions_hash_before = _snapshot_tree_hashes(
        storage_root / "lineage_registry", "versions/*.json"
    )
    usage_hash_before = _snapshot_tree_hashes(storage_root / "usage_registry", "*.json")
    assert len(memberships_hash_before) >= 2
    assert len(identities_hash_before) >= 60
    assert len(versions_hash_before) >= 60
    assert len(usage_hash_before) >= 1

    # Run repeated predictions and a cross-factory check under zero-retraining spies
    out_csv_1 = tmp_path / "pred_1.csv"
    out_csv_2 = tmp_path / "pred_2.csv"
    with ExitStack() as stack:
        spies = _enter_zero_retraining_spies(stack)
        pred_1 = pipe.predict(
            factory_id=FACTORY_A_ID,
            process_id="eaf_meltshop",
            csv_path=cp,
            confirmation=synthetic_confirmation,
            output_csv_path=out_csv_1,
        )
        pred_2 = pipe.predict(
            factory_id=FACTORY_A_ID,
            process_id="eaf_meltshop",
            csv_path=cp,
            confirmation=synthetic_confirmation,
            output_csv_path=out_csv_2,
        )
        blocked_b = pipe.predict(
            factory_id=FACTORY_B_ID,
            process_id="eaf_meltshop",
            csv_path=cp,
            confirmation=synthetic_confirmation,
        )
        for spy in spies:
            assert spy.call_count == 0  # type: ignore[attr-defined]

    uses_rem02 = core_uses_rem02_prediction_observations(pipe.lineage_registry)
    assert pred_1.status == "succeeded"
    assert pred_2.status == "succeeded"
    assert blocked_b.status == "blocked"
    assert pred_1.previously_known_record_count == 2
    assert pred_1.new_record_count == 4

    # Repeated predictions preserve exact row order and predicted values across runs
    df_p1 = pd.read_csv(out_csv_1)
    df_p2 = pd.read_csv(out_csv_2)
    assert df_p1["business_key"].astype(str).tolist() == expected_heat_ids
    assert df_p2["business_key"].astype(str).tolist() == expected_heat_ids
    assert (
        df_p1["predicted_metallic_waste_loss_t"].tolist()
        == df_p2["predicted_metallic_waste_loss_t"].tolist()
    )
    if uses_rem02:
        # Under WP05 REM-02, prediction observations never pollute historical identities
        assert pred_2.previously_known_record_count == 2
        assert pred_2.new_record_count == 4
        assert df_p1["record_history_status"].tolist() == df_p2["record_history_status"].tolist()
    else:
        # On pre-REM02 develop, pred_1 persisted records so pred_2 recognizes all 6
        assert pred_2.previously_known_record_count == 6
        assert pred_2.new_record_count == 0

    # Authoritative registry APIs confirm historical memberships & training usage are unchanged
    assert (
        pipe.lineage_registry.get_membership(
            scope=rec_scope, dataset_revision_id=o1.split_manifest.dataset_revision_id
        )
        == membership_o1_before
    )
    assert (
        pipe.lineage_registry.get_membership(
            scope=rec_scope, dataset_revision_id=o2.split_manifest.dataset_revision_id
        )
        == membership_o2_before
    )
    assert _snapshot_tree_hashes(storage_root / "usage_registry", "*.json") == usage_hash_before

    if core_uses_rem02_prediction_observations(pipe.lineage_registry):
        import json as _json

        assert (
            _snapshot_tree_hashes(storage_root / "lineage_registry", "memberships/*.json")
            == memberships_hash_before
        )
        assert (
            _snapshot_tree_hashes(storage_root / "lineage_registry", "identities/*.json")
            == identities_hash_before
        )
        assert (
            _snapshot_tree_hashes(storage_root / "lineage_registry", "versions/*.json")
            == versions_hash_before
        )

        def _engineered_rev_for_execution(execution_id: object) -> object:
            ds_dir = storage_root / "dataset_registry" / "datasets" / str(FACTORY_A_ID)
            for p in ds_dir.rglob("*.json"):
                meta = _json.loads(p.read_text(encoding="utf-8")).get("metadata", {})
                trans = meta.get("transformation") or {}
                if (
                    trans.get("execution_id") == str(execution_id)
                    and meta.get("state") == "engineered"
                ):
                    rev = uuid4().__class__(meta["revision_id"])
                    art = pipe.dataset_registry.get(
                        factory_id=FACTORY_A_ID,
                        dataset_revision_id=rev,  # type: ignore[arg-type]
                    )
                    assert art.metadata.transformation is not None
                    assert art.metadata.transformation.execution_id == execution_id
                    return art.metadata.revision_id
            raise AssertionError(f"Engineered revision not found for execution {execution_id}")

        rev1 = _engineered_rev_for_execution(pred_1.execution_id)
        rev2 = _engineered_rev_for_execution(pred_2.execution_id)
        assert rev1 != rev2
        obs_1 = pipe.lineage_registry.get_prediction_observations(  # type: ignore[attr-defined]
            scope=rec_scope, dataset_revision_id=rev1
        )
        obs_2 = pipe.lineage_registry.get_prediction_observations(  # type: ignore[attr-defined]
            scope=rec_scope, dataset_revision_id=rev2
        )
        assert obs_1.prediction_dataset_revision_id == rev1
        assert obs_2.prediction_dataset_revision_id == rev2
        assert obs_1.scope == rec_scope
        assert len(obs_1.ordered_observations) == 6
        assert [o.row_position for o in obs_1.ordered_observations] == list(range(6))
        assert all(o.prediction_dataset_revision_id == rev1 for o in obs_1.ordered_observations)
        assert [o.resolution_status.value for o in obs_1.ordered_observations] == (
            ["known_historical"] * 2 + ["new_observation_candidate"] * 4
        )
        assert [o.resolution_status.value for o in obs_2.ordered_observations] == (
            ["known_historical"] * 2 + ["new_observation_candidate"] * 4
        )
        assert all(o.known_record_id is not None for o in obs_1.ordered_observations[:2])
        assert all(o.known_record_id is None for o in obs_1.ordered_observations[2:])
        assert [o.prediction_input_sha256 for o in obs_1.ordered_observations] == [
            o.prediction_input_sha256 for o in obs_2.ordered_observations
        ]
    else:
        # On pre-REM02 develop, prior membership/identity/version hashes stay immutable
        memberships_after = _snapshot_tree_hashes(
            storage_root / "lineage_registry", "memberships/*.json"
        )
        identities_after = _snapshot_tree_hashes(
            storage_root / "lineage_registry", "identities/*.json"
        )
        versions_after = _snapshot_tree_hashes(storage_root / "lineage_registry", "versions/*.json")
        for key, digest in memberships_hash_before.items():
            assert memberships_after[key] == digest
        for key, digest in identities_hash_before.items():
            assert identities_after[key] == digest
        for key, digest in versions_hash_before.items():
            assert versions_after[key] == digest


# ---------------------------------------------------------------------------
# IR-R11: Pre-read CSV byte bounds
# ---------------------------------------------------------------------------


def test_ir_r11_bounded_csv_read_rejects_oversized_before_reading(tmp_path: Path) -> None:
    sample = tmp_path / "small.csv"
    sample.write_text("a,b\n1,2\n3,4\n", encoding="utf-8")

    # Within bound -> succeeds
    data = read_bounded_csv_bytes(sample, max_bytes=1024)
    assert b"a,b" in data

    # Exceeds bound -> rejected by pre-read stat() check without reading content
    with pytest.raises(ValueError, match="exceeds limit"):
        read_bounded_csv_bytes(sample, max_bytes=5)


# ---------------------------------------------------------------------------
# IR-C01: Manual & automated replacement promotion authority gates
# ---------------------------------------------------------------------------


def test_ir_c01_manual_promotion_blocks_unverified_and_mismatched_comparisons(
    storage_root: Path,
    tmp_path: Path,
    synthetic_confirmation,
) -> None:
    pipe = IronManufacturingPipeline(storage_root=storage_root)
    c1 = tmp_path / "eaf_c01_v1.csv"
    c2 = tmp_path / "eaf_c01_v2.csv"
    generate_synthetic_eaf_dataset(
        n_rows=60, seed=101, start_index=1, start_date="2026-01-01T06:00:00"
    ).to_csv(c1, index=False)
    generate_synthetic_eaf_dataset(
        n_rows=70, seed=202, start_index=501, start_date="2026-04-01T06:00:00"
    ).to_csv(c2, index=False)

    # First activation succeeds
    v1_out = pipe.train_initial(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=c1,
        confirmation=synthetic_confirmation,
    )
    assert v1_out.active_model_entry is not None
    v1_id = v1_out.active_model_entry.version.model_version_id
    scope = v1_out.active_model_entry.version.scope

    # Retrain produces VALIDATED v2 while preserving v1 as ACTIVE
    v2_out = pipe.retrain(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=c2,
        confirmation=synthetic_confirmation,
    )
    assert v2_out.model_entry is not None
    assert v2_out.model_entry.status == ModelStatus.VALIDATED
    assert v2_out.split_manifest is not None
    v2_id = v2_out.model_entry.version.model_version_id

    # Missing comparison
    with pytest.raises(ValueError, match="PromotionComparison"):
        pipe.promote_model(
            factory_id=FACTORY_A_ID,
            process_id="eaf_meltshop",
            target_model_version_id=v2_id,
            comparison=None,
            requested_by="reviewer",
            reason="Missing comparison check.",
        )

    # Mismatched scope / active id / challenger id / failing metric
    wrong_scope = ModelScope(
        factory_id=FACTORY_B_ID,
        domain=scope.domain,
        process=scope.process,
        task_id=scope.task_id,
    )
    for bad_kwargs in (
        {"scope": wrong_scope},
        {"active_model_version_id": uuid4()},
        {"challenger_model_version_id": uuid4()},
        {"active_mae": 1.0, "challenger_mae": 0.99, "minimum_improvement_pct": 5.0},
    ):
        comp_kwargs = {
            "scope": scope,
            "active_model_version_id": v1_id,
            "challenger_model_version_id": v2_id,
            "evaluation_dataset_revision_id": v2_out.split_manifest.dataset_revision_id,
            "evaluation_record_ids": v2_out.split_manifest.test.record_ids,
            "metric": RegressionMetric.MAE,
            "active_mae": 2.0,
            "challenger_mae": 1.0,
            "minimum_improvement_pct": 5.0,
        }
        comp_kwargs.update(bad_kwargs)
        with pytest.raises(ValueError):
            pipe.promote_model(
                factory_id=FACTORY_A_ID,
                process_id="eaf_meltshop",
                target_model_version_id=v2_id,
                comparison=PromotionComparison(**comp_kwargs),  # type: ignore[arg-type]
                requested_by="reviewer",
                reason="Invalid comparison check.",
            )

    # Structurally valid caller-fabricated comparison MUST still be blocked (CIR-IRON-005)
    fabricated = PromotionComparison(
        scope=scope,
        active_model_version_id=v1_id,
        challenger_model_version_id=v2_id,
        evaluation_dataset_revision_id=v2_out.split_manifest.dataset_revision_id,
        evaluation_record_ids=v2_out.split_manifest.test.record_ids,
        active_mae=2.0,
        challenger_mae=1.0,
        minimum_improvement_pct=5.0,
    )
    with pytest.raises(DataAccessDeniedError, match="PROMOTION_AUTHORITY_UNAVAILABLE"):
        pipe.promote_model(
            factory_id=FACTORY_A_ID,
            process_id="eaf_meltshop",
            target_model_version_id=v2_id,
            comparison=fabricated,
            requested_by="reviewer",
            reason="Arbitrary caller comparison must be blocked.",
        )

    assert pipe.model_registry.get_active(scope=scope).version.model_version_id == v1_id  # type: ignore[union-attr]
    assert (
        pipe.model_registry.get(scope=scope, model_version_id=v2_id).status == ModelStatus.VALIDATED
    )


# ---------------------------------------------------------------------------
# IR-C02: Capability contract anti-downgrade & SHA-256 hex validation
# ---------------------------------------------------------------------------


def test_ir_c02_capability_contract_rejects_partial_and_malformed_core(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = resolve_core_capability_contract()
    flags = (
        profile.requires_declarative_transforms,
        profile.has_canonical_contract_fingerprint,
        profile.has_authoritative_trainer_impl_sha256,
        profile.has_rem02_prediction_observations,
        profile.has_verified_csv_policy,
    )
    if core_requires_declarative_transforms():
        assert profile.profile == CoreBaselineProfile.CURRENT_WP05_PLUS
        assert all(flags)
    else:
        assert profile.profile == CoreBaselineProfile.HISTORICAL_DEVELOP
        assert not any(flags)

    # Partial or malformed REM-02 registry MUST raise CoreCapabilityError (never return False)
    class _PartialRem02:
        def get_prediction_observations(self, **kw: object) -> None:
            return None

    class _MalformedRem02:
        def register_prediction_observations(self, scope: object) -> None:
            return None

        def get_prediction_observations(self, scope: object) -> None:
            return None

    with pytest.raises(CoreCapabilityError, match="Partial REM-02"):
        core_uses_rem02_prediction_observations(_PartialRem02())  # type: ignore[arg-type]
    with pytest.raises(CoreCapabilityError, match="Malformed REM-02"):
        core_uses_rem02_prediction_observations(_MalformedRem02())  # type: ignore[arg-type]

    # Mixed Core capability flags (e.g. broken half-upgraded Core) MUST raise CoreCapabilityError
    is_wp05 = profile.profile == CoreBaselineProfile.CURRENT_WP05_PLUS
    orig_find_spec = importlib.util.find_spec

    def _broken_csv_spec(name: str, *args: object, **kwargs: object) -> object:
        if name == "taqamind.core.ingestion.artifact_csv":
            return object() if not is_wp05 else None
        return orig_find_spec(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(importlib.util, "find_spec", _broken_csv_spec)
    with pytest.raises(CoreCapabilityError):
        resolve_core_capability_contract()
    with pytest.raises(CoreCapabilityError):
        core_supports_verified_csv_policy()
    monkeypatch.undo()

    # SHA-256 hex validation via Core SHA256Digest rejects uppercase/non-hex/wrong-length
    assert validate_sha256_digest("a" * 64, label="test") == "a" * 64
    for bad_digest in ("A" * 64, "g" * 64, "a" * 63, 123):
        with pytest.raises(ValueError, match="64-character lowercase SHA-256"):
            validate_sha256_digest(bad_digest, label="test")

    # On WP05+, trainer missing authoritative implementation_sha256 MUST fail without fallback
    if core_requires_declarative_transforms():

        class _NoImplTrainer:
            pass

        with pytest.raises(CoreCapabilityError, match="implementation_sha256"):
            resolve_trainer_implementation_sha256(
                _NoImplTrainer(),  # type: ignore[arg-type]
                legacy_fallback_fn=lambda: "0" * 64,
            )

        # Internal fingerprint failure MUST propagate (never swallowed as compatibility fallback)
        import taqamind.core.interfaces.training_registry as tr_iface

        def _boom(_c: object) -> str:
            raise RuntimeError("internal canonical error")

        monkeypatch.setattr(tr_iface, "calculate_contract_fingerprint", _boom)
        with pytest.raises(RuntimeError, match="internal canonical error"):
            calculate_authoritative_contract_sha256(get_iron_task("eaf_meltshop").dataset_contract)


# ---------------------------------------------------------------------------
# IR-C03: Reachable Energy V2 REM-02 & zero-retraining verification
# ---------------------------------------------------------------------------


def test_ir_c03_energy_v2_prediction_registry_state_and_zero_retraining(
    storage_root: Path,
    tmp_path: Path,
) -> None:
    if core_requires_declarative_transforms():
        pytest.skip(
            "Energy V2 runtime blocked on WP05 by UNVERIFIED_CALLBACK_BLOCKED "
            "(IR-R04 / CIR-IRON-002)."
        )

    service = IronEnergyPipelineService(storage_root)
    confirmation = build_synthetic_iron_energy_confirmation()
    contract = get_iron_energy_dataset_contract(EAF_PROCESS_ID, confirmation=confirmation)
    train_csv = tmp_path / "energy_train.csv"
    df_train = generate_synthetic_iron_energy_dataset(EAF_PROCESS_ID, n_rows=80, seed=42)
    df_train.to_csv(train_csv, index=False)

    prepared = service.ingest_and_prepare(
        factory_id=FACTORY_A_ID,
        process_id=EAF_PROCESS_ID,
        csv_path=train_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    service.train_and_evaluate(
        factory_id=FACTORY_A_ID,
        process_id=EAF_PROCESS_ID,
        prepared=prepared,
        contract=contract,
    )

    new_pred = generate_synthetic_iron_energy_dataset(
        EAF_PROCESS_ID, n_rows=6, seed=99, include_target=False, start_index=700
    )
    pred_csv = tmp_path / "energy_pred.csv"
    new_pred.to_csv(pred_csv, index=False)

    memberships_before = _snapshot_tree_hashes(
        storage_root / "lineage_registry", "memberships/*.json"
    )
    identities_before = _snapshot_tree_hashes(
        storage_root / "lineage_registry", "identities/*.json"
    )
    versions_before = _snapshot_tree_hashes(storage_root / "lineage_registry", "versions/*.json")
    usage_before = _snapshot_tree_hashes(storage_root / "usage_registry", "*.json")

    with ExitStack() as stack:
        spies = _enter_zero_retraining_spies(stack)
        p1 = service.predict(
            factory_id=FACTORY_A_ID,
            process_id=EAF_PROCESS_ID,
            csv_path=pred_csv,
            contract=contract,
        )
        p2 = service.predict(
            factory_id=FACTORY_A_ID,
            process_id=EAF_PROCESS_ID,
            csv_path=pred_csv,
            contract=contract,
        )
        with pytest.raises(ValueError, match="No active energy model"):
            service.predict(
                factory_id=FACTORY_B_ID,
                process_id=EAF_PROCESS_ID,
                csv_path=pred_csv,
                contract=contract,
            )
        for spy in spies:
            assert spy.call_count == 0  # type: ignore[attr-defined]

    assert [x.predicted_value for x in p1.predictions] == [
        x.predicted_value for x in p2.predictions
    ]
    assert _snapshot_tree_hashes(storage_root / "usage_registry", "*.json") == usage_before
    memberships_after = _snapshot_tree_hashes(
        storage_root / "lineage_registry", "memberships/*.json"
    )
    identities_after = _snapshot_tree_hashes(storage_root / "lineage_registry", "identities/*.json")
    versions_after = _snapshot_tree_hashes(storage_root / "lineage_registry", "versions/*.json")
    for k, digest in memberships_before.items():
        assert memberships_after[k] == digest
    for k, digest in identities_before.items():
        assert identities_after[k] == digest
    for k, digest in versions_before.items():
        assert versions_after[k] == digest


# ---------------------------------------------------------------------------
# IR-C05: Comprehensive numerical edge cases + adapter integration
# ---------------------------------------------------------------------------


def test_ir_c05_numerical_edge_cases_and_unit_mapper_integration(
    tmp_path: Path, storage_root: Path
) -> None:
    # Supported edge types preserve values, nullable nulls, duplicate indexes & immutability
    int64_s = pd.Series([1000, pd.NA, 2500], dtype="Int64", index=[10, 10, 20])
    out_i64 = convert_series_unit(int64_s, "kg", "metric_ton")
    assert list(out_i64.index) == [10, 10, 20]
    assert math.isclose(float(out_i64.iloc[0]), 1.0, rel_tol=1e-9)
    assert pd.isna(out_i64.iloc[1])
    assert math.isclose(float(out_i64.iloc[2]), 2.5, rel_tol=1e-9)

    float64_s = pd.Series([np.float64(0.0), np.int64(500), pd.NA], dtype="Float64")
    out_f64 = convert_series_unit(float64_s, "kg", "metric_ton")
    assert float(out_f64.iloc[0]) == 0.0
    assert math.isclose(float(out_f64.iloc[1]), 0.5, rel_tol=1e-9)
    assert pd.isna(out_f64.iloc[2])

    obj_scalars = pd.Series([np.int32(2000), np.float32(500.0), None, np.nan, pd.NA], dtype=object)
    out_obj = convert_series_unit(obj_scalars, "kg", "metric_ton")
    assert math.isclose(float(out_obj.iloc[0]), 2.0, rel_tol=1e-9)
    assert math.isclose(float(out_obj.iloc[1]), 0.5, rel_tol=1e-9)
    assert out_obj.iloc[2:].isna().all()

    # Unsupported / unsafe measurements MUST raise UnitConversionError
    bad_inputs = [
        ("huge_int", pd.Series([10**400], dtype=object), "kg", "metric_ton"),
        ("overflow", pd.Series([1e308]), "metric_ton", "kg"),
        ("underflow", pd.Series([1e-320]), "g", "metric_ton"),
        ("complex_dtype", pd.Series([1 + 2j, 3 + 0j]), "kg", "metric_ton"),
        ("complex_obj", pd.Series([1 + 0j, 2.0], dtype=object), "kg", "metric_ton"),
        ("datetime64", pd.Series(pd.to_datetime(["2026-01-01"])), "kg", "metric_ton"),
        ("datetime64_utc", pd.Series(pd.to_datetime(["2026-01-01"], utc=True)), "kg", "metric_ton"),
        ("timedelta64", pd.Series(pd.to_timedelta(["1 days"])), "kg", "metric_ton"),
        (
            "py_datetime_obj",
            pd.Series([dt.datetime(2026, 1, 1, tzinfo=dt.UTC)], dtype=object),
            "kg",
            "metric_ton",
        ),
        ("py_timedelta_obj", pd.Series([dt.timedelta(hours=1)], dtype=object), "kg", "metric_ton"),
        ("bool_nullable", pd.Series([True, pd.NA], dtype="boolean"), "kg", "metric_ton"),
        ("dup_idx_bad", pd.Series(["1000", "bad"], index=[0, 0]), "kg", "metric_ton"),
        ("unapproved_na", pd.Series(["1000", "NA"]), "kg", "metric_ton"),
        ("unapproved_null", pd.Series(["1000", "null"]), "kg", "metric_ton"),
        ("blank_string", pd.Series(["1000", ""]), "kg", "metric_ton"),
        ("container", pd.Series([[1000], 2000], dtype=object), "kg", "metric_ton"),
    ]
    for _label, s, src, dst in bad_inputs:
        snap = s.copy(deep=True)
        with pytest.raises(UnitConversionError, match=r".+"):
            convert_series_unit(s, src, dst)
        pd.testing.assert_series_equal(s, snap)

    # Full adapter integration: empty optional CSV cells (pd.NA) succeed, while "NA" text is blocked
    df_csv = generate_synthetic_eaf_dataset(n_rows=6, seed=71, include_target=True)
    df_csv["planned_lime_flux_kg"] = (df_csv["planned_lime_flux_kg"].astype(float) / 1000.0).astype(
        object
    )
    df_csv.loc[1, "planned_lime_flux_kg"] = np.nan  # empty CSV cell "" -> SafeCsvReader pd.NA
    empty_ok_csv = tmp_path / "empty_optional_unit.csv"
    df_csv.to_csv(empty_ok_csv, index=False)

    conf = make_synthetic_confirmation()
    pipe_ok = IronManufacturingPipeline(
        storage_root=storage_root / "mapper_ok",
        unit_overrides={"planned_lime_flux_kg": "metric_ton"},
    )
    res_ok = pipe_ok.validate_dataset(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=empty_ok_csv,
        purpose=DatasetPurpose.TRAINING,
        confirmation=conf,
        confirm_all_proposed_mappings=True,
    )
    assert res_ok["status"] in {"ready", "limited"}

    df_bad_tok = df_csv.copy()
    df_bad_tok.loc[1, "planned_lime_flux_kg"] = "N/A"
    bad_tok_csv = tmp_path / "bad_na_token.csv"
    df_bad_tok.to_csv(bad_tok_csv, index=False)
    pipe_bad = IronManufacturingPipeline(
        storage_root=storage_root / "mapper_bad",
        unit_overrides={"planned_lime_flux_kg": "metric_ton"},
    )
    res_bad = pipe_bad.validate_dataset(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=bad_tok_csv,
        purpose=DatasetPurpose.TRAINING,
        confirmation=conf,
        confirm_all_proposed_mappings=True,
    )
    assert res_bad["status"] == "blocked"
    assert res_bad["stage"] == "column_mapping"
    assert any(i["code"] == "INVALID_UNIT_CONVERSION" for i in res_bad["issues"])


def test_ir_c05_residual_pre_conversion_underflow_decimal_categorical_and_adapter(
    tmp_path: Path, storage_root: Path
) -> None:
    """Verify pre-conversion underflow detection while preserving genuine zero & subnormals."""
    from decimal import Decimal
    from fractions import Fraction

    # 1. Genuine positive/negative zeros, valid scientific notation, subnormals, missing values,
    #    object/categorical dtypes, and duplicate indexes MUST succeed cleanly.
    zeros_and_sci = pd.Series(
        [
            0,
            0.0,
            -0.0,
            "0",
            "0.0",
            "-0.0",
            "+0.0",
            "0e-400",
            Decimal("0"),
            Decimal("-0.000"),
            "1.5e3",
            "-2.5e2",
            Decimal("1.25e3"),
            None,
            np.nan,
            pd.NA,
        ],
        dtype=object,
        index=[5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12],
    )
    snap_ok = zeros_and_sci.copy(deep=True)
    out_ok = convert_series_unit(zeros_and_sci, "kg", "metric_ton")
    pd.testing.assert_series_equal(zeros_and_sci, snap_ok)
    assert list(out_ok.index) == list(zeros_and_sci.index)
    assert all(float(out_ok.iloc[i]) == 0.0 for i in range(10))
    assert math.isclose(float(out_ok.iloc[10]), 1.5, rel_tol=1e-9)
    assert math.isclose(float(out_ok.iloc[11]), -0.25, rel_tol=1e-9)
    assert math.isclose(float(out_ok.iloc[12]), 1.25, rel_tol=1e-9)
    assert out_ok.iloc[13:].isna().all()

    # Representable subnormal stays nonzero when factor >= 1.0, and fails when scaling underflows
    sub_ok = convert_series_unit(pd.Series(["1e-320", "1000.0"], dtype="string"), "kg", "kg")
    assert float(sub_ok.iloc[0]) > 0.0
    assert float(sub_ok.iloc[1]) == 1000.0
    with pytest.raises(UnitConversionError, match="underflow"):
        convert_series_unit(pd.Series(["1e-320"], dtype="string"), "g", "metric_ton")

    # Valid Categorical series preserves values, nulls, and duplicate index
    cat_ok = pd.Series(
        pd.Categorical(["0.0", "1.5e3", None, "-0.0"]),
        index=[1, 1, 2, 2],
    )
    out_cat = convert_series_unit(cat_ok, "kg", "metric_ton")
    assert list(out_cat.index) == [1, 1, 2, 2]
    assert float(out_cat.iloc[0]) == 0.0
    assert math.isclose(float(out_cat.iloc[1]), 1.5, rel_tol=1e-9)
    assert pd.isna(out_cat.iloc[2])
    assert float(out_cat.iloc[3]) == 0.0

    # 2. Pre-conversion lexical/Decimal/Fraction/Categorical underflow & invalid Categorical dtypes
    #    MUST fail with controlled UnitConversionError (preserving input immutability).
    bad_underflow_and_cat = [
        ("pos_lex_str", pd.Series(["1e-400", "1000.0"], dtype="string")),
        ("neg_lex_str", pd.Series(["-1e-400", "1000.0"], dtype="string")),
        ("pos_lex_obj", pd.Series(["+1e-400", "0." + "0" * 400 + "1"], dtype=object)),
        ("pos_dec", pd.Series([Decimal("1e-400"), Decimal("1000.0")], dtype=object)),
        ("neg_dec", pd.Series([Decimal("-1e-400"), Decimal("1000.0")], dtype=object)),
        ("dec_snan", pd.Series([Decimal("sNaN")], dtype=object)),
        ("frac_underflow", pd.Series([Fraction(1, 10**400)], dtype=object)),
        ("cat_pos_underflow", pd.Series(pd.Categorical(["1e-400", "1000.0"]), index=[0, 0])),
        ("cat_neg_underflow", pd.Series(pd.Categorical(["-1e-400", "0.0"]), index=[0, 0])),
        ("cat_dec_underflow", pd.Series(pd.Categorical([Decimal("1e-400"), Decimal("1.0")]))),
        ("cat_bool", pd.Series(pd.Categorical([True, False]))),
        ("cat_complex", pd.Series(pd.Categorical([1 + 2j, 3 + 0j]))),
        ("cat_datetime", pd.Series(pd.Categorical(pd.to_datetime(["2026-01-01"])))),
        ("cat_invalid_str", pd.Series(pd.Categorical(["1000.0", "bad_tok"]))),
    ]
    for label, bad_s in bad_underflow_and_cat:
        snap = bad_s.copy(deep=True)
        with pytest.raises(UnitConversionError):
            convert_series_unit(bad_s, "kg", "metric_ton")
        if label == "dec_snan":
            assert repr(bad_s.tolist()) == repr(snap.tolist())
        else:
            pd.testing.assert_series_equal(bad_s, snap)

    # 3. Actual IronUnitAwareColumnMapper CSV integration: "1e-400" and "-1e-400" MUST block
    #    at column_mapping with INVALID_UNIT_CONVERSION, while genuine "0.0" succeeds.
    conf = make_synthetic_confirmation()
    for token_idx, bad_token in enumerate(("1e-400", "-1e-400")):
        df_uf = generate_synthetic_eaf_dataset(n_rows=6, seed=72, include_target=True)
        df_uf["planned_lime_flux_kg"] = (
            df_uf["planned_lime_flux_kg"].astype(float) / 1000.0
        ).astype(object)
        df_uf.loc[0, "planned_lime_flux_kg"] = bad_token
        uf_csv = tmp_path / f"underflow_{token_idx}.csv"
        df_uf.to_csv(uf_csv, index=False)

        pipe_uf = IronManufacturingPipeline(
            storage_root=storage_root / f"mapper_uf_{token_idx}",
            unit_overrides={"planned_lime_flux_kg": "metric_ton"},
        )
        res_uf = pipe_uf.validate_dataset(
            factory_id=FACTORY_A_ID,
            process_id="eaf_meltshop",
            csv_path=uf_csv,
            purpose=DatasetPurpose.TRAINING,
            confirmation=conf,
            confirm_all_proposed_mappings=True,
        )
        assert res_uf["status"] == "blocked"
        assert res_uf["stage"] == "column_mapping"
        assert any(i["code"] == "INVALID_UNIT_CONVERSION" for i in res_uf["issues"])

    # Genuine zero "0.0" in CSV passes unit conversion cleanly
    df_z = generate_synthetic_eaf_dataset(n_rows=6, seed=72, include_target=True)
    df_z["planned_lime_flux_kg"] = (df_z["planned_lime_flux_kg"].astype(float) / 1000.0).astype(
        object
    )
    df_z.loc[0, "planned_lime_flux_kg"] = "0.0"
    z_csv = tmp_path / "genuine_zero.csv"
    df_z.to_csv(z_csv, index=False)
    pipe_z = IronManufacturingPipeline(
        storage_root=storage_root / "mapper_zero_ok",
        unit_overrides={"planned_lime_flux_kg": "metric_ton"},
    )
    res_z = pipe_z.validate_dataset(
        factory_id=FACTORY_A_ID,
        process_id="eaf_meltshop",
        csv_path=z_csv,
        purpose=DatasetPurpose.TRAINING,
        confirmation=conf,
        confirm_all_proposed_mappings=True,
    )
    assert res_z["status"] in {"ready", "limited"}


# ---------------------------------------------------------------------------
# IR-C06: Bounded chunked verified artifact reads & memory reduction
# ---------------------------------------------------------------------------


def test_ir_c06_bounded_chunked_verified_reads_and_memory_profile(
    storage_root: Path,
) -> None:
    st = LocalDatasetArtifactStorage(storage_root / "c06_store")
    task = get_iron_task("eaf_meltshop", confirmation=make_synthetic_confirmation())

    def _store_csv(raw_bytes: bytes) -> tuple[DatasetArtifact, object]:
        fid = FACTORY_A_ID
        ctx = PipelineContext.from_task(
            factory_id=fid,
            dataset_revision_id=uuid4(),
            task=task,
            purpose=DatasetPurpose.TRAINING,
        )
        ref = ArtifactReference(
            factory_id=fid,
            format=ArtifactFormat.CSV,
            content_sha256=calculate_bytes_sha256(raw_bytes),
            size_bytes=len(raw_bytes),
        )
        st.put(factory_id=fid, reference=ref, stream=io.BytesIO(raw_bytes))
        art = DatasetArtifact(
            metadata=DatasetMetadata.create_raw(context=ctx, source_file_sha256=ref.content_sha256),
            reference=ref,
        )
        return art, fid

    # 1. Short stream succeeds with low traced allocation (< 2 MiB instead of pre-fix ~50 MiB)
    small_bytes = b"code,val\n0012,42\n0013,\n" + (b"0014,10\n" * 200)
    small_art, fid = _store_csv(small_bytes)
    tracemalloc.start()
    df_small = read_verified_artifact_dataframe(st, fid, small_art)  # type: ignore[arg-type]
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert peak < 2 * 1024 * 1024
    assert df_small.loc[0, "code"] == "0012"
    assert pd.isna(df_small.loc[1, "val"])

    # 2. Exact byte limit succeeds; 1 byte over limit fails with CSV_BYTE_LIMIT_EXCEEDED
    df_exact = read_verified_artifact_dataframe(
        st,
        fid,  # type: ignore[arg-type]
        small_art,
        max_bytes=len(small_bytes),
    )
    assert len(df_exact) == len(df_small)

    with pytest.raises(SafeCsvError, match="byte|limit|exceed"):
        read_verified_artifact_dataframe(
            st,
            fid,  # type: ignore[arg-type]
            small_art,
            max_bytes=len(small_bytes) - 1,
        )

    # 3. Multi-chunk stream (> 64 KiB chunk size) succeeds cleanly
    multi_bytes = b"code,val\n" + (b"0099,12345\n" * 8000)  # ~88 KiB
    multi_art, fid2 = _store_csv(multi_bytes)
    df_multi = read_verified_artifact_dataframe(st, fid2, multi_art)  # type: ignore[arg-type]
    assert len(df_multi) == 8000
    assert df_multi.loc[0, "code"] == "0099"

    # 4. Cross-factory access remains blocked
    with pytest.raises(Exception):  # noqa: B017
        read_verified_artifact_dataframe(st, FACTORY_B_ID, small_art)  # type: ignore[arg-type]
