"""Explicit dual-baseline Core compatibility profile for Food & Beverage.

Distinguishes the approved `origin/develop` (5455cc8) baseline from the
published `WP05` (27cce63) compatibility target without silent fallbacks.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from taqamind.core.contracts import DatasetContract, DatasetPurpose
from taqamind.core.interfaces import (
    PipelineContext,
    RecordScope,
    calculate_bytes_sha256,
)
from taqamind.core.lineage import RecordMembershipBuilder


class CoreBaselineProfile(StrEnum):
    """Supported Shared Core compatibility baselines."""

    DEVELOP_5455CC8 = "develop_5455cc8"
    WP05_27CCE63 = "wp05_27cce63"


def detect_core_baseline_profile() -> CoreBaselineProfile:
    """Detect whether runtime Core matches develop (5455cc8) or WP05 (27cce63).

    Fails closed if Core exhibits a partial or inconsistent capability set.
    """
    import taqamind.core.feature_engineering as fe_mod
    import taqamind.core.interfaces.training_registry as tr_mod

    has_row_local = hasattr(fe_mod, "BinaryExpr")
    has_pred_obs = hasattr(RecordMembershipBuilder, "resolve_prediction_observations")
    has_contract_fp = hasattr(tr_mod, "calculate_contract_fingerprint")

    flags = (has_row_local, has_pred_obs, has_contract_fp)
    if all(flags):
        return CoreBaselineProfile.WP05_27CCE63
    if not any(flags):
        return CoreBaselineProfile.DEVELOP_5455CC8
    raise RuntimeError(
        "UNSUPPORTED_CORE_BASELINE: Inconsistent Core capability set "
        f"(row_local={has_row_local}, prediction_observations={has_pred_obs}, "
        f"contract_fingerprint={has_contract_fp})."
    )


def compute_contract_sha256(
    contract: DatasetContract,
    *,
    profile: CoreBaselineProfile,
) -> str:
    """Compute canonical contract digest using the active baseline protocol."""
    if profile == CoreBaselineProfile.WP05_27CCE63:
        from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint

        return calculate_contract_fingerprint(contract)
    return calculate_bytes_sha256(contract.model_dump_json().encode("utf-8"))


def resolve_trainer_implementation_sha256(
    trainer: Any,
    *,
    legacy_version_bytes: bytes,
    profile: CoreBaselineProfile,
) -> str:
    """Return authoritative trainer implementation digest; fail closed on WP05 if malformed."""
    if profile == CoreBaselineProfile.WP05_27CCE63:
        impl_sha = getattr(trainer, "implementation_sha256", None)
        if (
            not isinstance(impl_sha, str)
            or len(impl_sha) != 64
            or any(c not in "0123456789abcdef" for c in impl_sha.lower())
        ):
            raise ValueError(
                "MALFORMED_IMPLEMENTATION_IDENTITY: WP05 trainer must expose a valid "
                "64-hex-character implementation_sha256."
            )
        return impl_sha
    return calculate_bytes_sha256(legacy_version_bytes)


def register_or_resolve_lineage(
    *,
    membership_builder: RecordMembershipBuilder,
    scope: RecordScope,
    artifact: Any,
    contract: DatasetContract,
    context: PipelineContext,
    purpose: DatasetPurpose,
    profile: CoreBaselineProfile,
    confirm_updates_by: str | None = None,
) -> Any:
    """Dispatch lineage registration or prediction observation resolution by purpose & profile."""
    if profile == CoreBaselineProfile.WP05_27CCE63:
        if purpose == DatasetPurpose.PREDICTION:
            return membership_builder.resolve_prediction_observations(
                scope=scope,
                artifact=artifact,
                contract=contract,
                context=context,
            )
        if purpose == DatasetPurpose.RESEARCH:
            return None
        kwargs: dict[str, Any] = {
            "scope": scope,
            "artifact": artifact,
            "contract": contract,
            "context": context,
            "purpose": purpose,
        }
        if confirm_updates_by is not None:
            kwargs["confirm_updates_by"] = confirm_updates_by
        return membership_builder.build_and_register(**kwargs)

    kwargs = {
        "scope": scope,
        "artifact": artifact,
        "contract": contract,
    }
    if confirm_updates_by is not None:
        kwargs["confirm_updates_by"] = confirm_updates_by
    return membership_builder.build_and_register(**kwargs)
