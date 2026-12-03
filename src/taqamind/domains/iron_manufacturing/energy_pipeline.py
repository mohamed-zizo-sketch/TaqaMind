"""Iron Energy composition using the authoritative Shared Core service."""

from pathlib import Path

from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.registry import DomainRegistry
from taqamind.domains.energy import EnergyPipelineService
from taqamind.domains.iron_manufacturing.domain import register_iron_manufacturing
from taqamind.domains.iron_manufacturing.energy_contracts import (
    IRON_ENERGY_POST_PRODUCTION_EXCLUDED_COLUMNS,
    build_iron_energy_derived_specs,
    build_synthetic_iron_energy_confirmation,
)


class IronEnergyPipelineService(EnergyPipelineService):
    """Configure the three approved Iron Energy tasks."""

    def __init__(self, root_dir: Path, *, synthetic_verification: bool = False) -> None:
        super().__init__(
            core=CorePlatformServices.create_local(root_dir),
            domain=register_iron_manufacturing(DomainRegistry()),
            measurement_profile="iron",
            derived_specs=build_iron_energy_derived_specs,
            forbidden_prediction_columns=tuple(
                sorted(IRON_ENERGY_POST_PRODUCTION_EXCLUDED_COLUMNS)
            ),
            synthetic_confirmation=(
                build_synthetic_iron_energy_confirmation() if synthetic_verification else None
            ),
        )
