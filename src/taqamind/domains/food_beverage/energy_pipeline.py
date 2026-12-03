"""Food Energy composition using the authoritative Shared Core service."""

from pathlib import Path

from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.registry import DomainRegistry
from taqamind.domains.energy import EnergyPipelineService
from taqamind.domains.food_beverage.domain import register_food_beverage
from taqamind.domains.food_beverage.energy_contracts import (
    FOOD_BEVERAGE_ENERGY_POST_PRODUCTION_EXCLUDED_COLUMNS,
    build_energy_derived_specs,
    build_synthetic_energy_confirmation,
)


class FoodBeverageEnergyPipelineService(EnergyPipelineService):
    """Configure the three approved Food batch Energy tasks."""

    def __init__(self, root_dir: Path, *, synthetic_verification: bool = False) -> None:
        super().__init__(
            core=CorePlatformServices.create_local(root_dir),
            domain=register_food_beverage(DomainRegistry()),
            measurement_profile="food",
            derived_specs=lambda _: build_energy_derived_specs(),
            forbidden_prediction_columns=FOOD_BEVERAGE_ENERGY_POST_PRODUCTION_EXCLUDED_COLUMNS,
            synthetic_confirmation=(
                build_synthetic_energy_confirmation() if synthetic_verification else None
            ),
        )
