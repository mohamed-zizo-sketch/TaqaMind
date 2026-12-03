"""Collection-only shared Energy composition for Textile."""

from pathlib import Path

from taqamind.core.feature_engineering import DerivedFeatureSpec
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.registry import DomainRegistry
from taqamind.domains.energy import EnergyPipelineService
from taqamind.domains.textile.domain import register_textile
from taqamind.domains.textile.knitting.energy_contracts import (
    KNITTING_ENERGY_POST_PRODUCTION_EXCLUDED_COLUMNS,
    build_knitting_energy_derived_specs,
)
from taqamind.domains.textile.weaving.energy_contracts import (
    WEAVING_ENERGY_POST_PRODUCTION_EXCLUDED_COLUMNS,
    build_weaving_energy_derived_specs,
)


def _derived_specs(process_id: str) -> tuple[DerivedFeatureSpec, ...]:
    return {
        "weaving": build_weaving_energy_derived_specs,
        "knitting": build_knitting_energy_derived_specs,
    }[process_id]()


class TextileEnergyPipelineService(EnergyPipelineService):
    """Keep both Textile Energy tasks inside their accepted collection scope."""

    def __init__(self, root_dir: Path) -> None:
        super().__init__(
            core=CorePlatformServices.create_local(root_dir),
            domain=register_textile(DomainRegistry()),
            measurement_profile="textile",
            derived_specs=_derived_specs,
            forbidden_prediction_columns=(
                *WEAVING_ENERGY_POST_PRODUCTION_EXCLUDED_COLUMNS,
                *KNITTING_ENERGY_POST_PRODUCTION_EXCLUDED_COLUMNS,
            ),
        )
