"""Explicit authorization for one isolated Bakery profile. Default deny."""
import os
from datetime import datetime
from uuid import UUID

from taqamind.core.contracts import ConfirmationStatus, TargetConfirmation
from taqamind.core.workflow import MappingApproval
from taqamind.domains.food_beverage.processes.bakery import TASK_ID

PROFILE = "bakery_science"
MARKER = "bakery_batch_waste_kg_v1"


def lab():
    return (os.environ.get("TAQAMIND_UPLOAD_PROFILE") == PROFILE and
            os.environ.get("TAQAMIND_BACKEND_ENVIRONMENT") == "local_database_verification")


def check_mode(synthetic: bool):
    if synthetic == lab():
        raise ValueError("Dataset classification does not match this process")


def unpack(spec: dict, synthetic: bool, *, training: bool):
    check_mode(synthetic)
    body = dict(spec)
    target = body.pop("target_confirmation", None)
    mapping = MappingApproval.model_validate(body)
    if not synthetic and training:
        if target != MARKER:
            raise ValueError("Explicit batch waste target approval required")
        UUID(mapping.approved_by)
    elif target is not None:
        raise ValueError("Unexpected target confirmation")
    return mapping


def customer_confirmation(mapping: MappingApproval, when: datetime):
    return TargetConfirmation(status=ConfirmationStatus.CONFIRMED,
        confirmed_by=str(UUID(mapping.approved_by)), confirmed_at=when,
        notes="Explicit local mapping approval for " + MARKER + ". Local evaluation only.")
