"""Process-applicability registry and prerequisite fail-closed gates for eight processes."""

from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ..contracts import SectorId

EIGHT_PROCESSES_BY_SECTOR: dict[SectorId, tuple[str, ...]] = {
    SectorId.IRON_MANUFACTURING: ("eaf_meltshop", "rebar_hot_rolling", "scrap_yard_reception"),
    SectorId.FOOD_BEVERAGE: ("bakery", "dairy", "beverage"),
    SectorId.TEXTILE: ("weaving", "knitting"),
}

ALL_EIGHT_PROCESSES: frozenset[str] = frozenset(
    proc for procs in EIGHT_PROCESSES_BY_SECTOR.values() for proc in procs
)


class SectorMetricSpec(BaseModel):
    """Governance specification binding each sector extension metric to exact processes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    metric_id: str = Field(min_length=1)
    sector: SectorId
    allowed_processes: frozenset[str] = Field(min_length=1)
    required_grain: str = Field(min_length=1)
    expected_unit: str = Field(min_length=1)
    requires_chemical_fe_assay: bool = False
    requires_density_gate: bool = False
    requires_confirmed_fabric_spec: bool = False
    proxy_only: bool = False
    allows_waste_financial_valuation: bool = True
    description: str = Field(min_length=1)


def _spec(
    metric_id: str,
    sector: SectorId,
    allowed_processes: Iterable[str],
    required_grain: str,
    expected_unit: str,
    description: str,
    *,
    requires_chemical_fe_assay: bool = False,
    requires_density_gate: bool = False,
    requires_confirmed_fabric_spec: bool = False,
    proxy_only: bool = False,
    allows_waste_financial_valuation: bool = True,
) -> tuple[str, SectorMetricSpec]:
    return (
        metric_id,
        SectorMetricSpec(
            metric_id=metric_id,
            sector=sector,
            allowed_processes=frozenset(allowed_processes),
            required_grain=required_grain,
            expected_unit=expected_unit,
            requires_chemical_fe_assay=requires_chemical_fe_assay,
            requires_density_gate=requires_density_gate,
            requires_confirmed_fabric_spec=requires_confirmed_fabric_spec,
            proxy_only=proxy_only,
            allows_waste_financial_valuation=allows_waste_financial_valuation,
            description=description,
        ),
    )


PROCESS_APPLICABILITY_REGISTRY: dict[str, SectorMetricSpec] = dict(
    [
        # Iron Manufacturing (3 processes)
        *(
            _spec(
                name,
                SectorId.IRON_MANUFACTURING,
                ("scrap_yard_reception",),
                "source_row",
                unit,
                description,
                proxy_only=True,
                allows_waste_financial_valuation=False,
            )
            for name, unit, description in (
                ("S03.FINITE", "%", "Finite recorded component source-row coverage"),
                ("S03.ZERO", "%", "Recorded zero share in the finite source-row cohort"),
                ("S04.MEDIAN", "kg", "Plant-local recorded component-sum median"),
                ("S04.MAD", "kg", "Plant-local recorded component-sum median absolute deviation"),
            )
        ),
        _spec(
            "S07.MASS",
            SectorId.IRON_MANUFACTURING,
            ("scrap_yard_reception",),
            "inventory_period",
            "turns/period",
            "Recognized physical issues over owned stock",
        ),
        _spec(
            "S07.VALUE",
            SectorId.IRON_MANUFACTURING,
            ("scrap_yard_reception",),
            "inventory_period",
            "turns/period",
            "Recognized cost of goods sold over owned stock value",
        ),
        _spec(
            "W03",
            SectorId.IRON_MANUFACTURING,
            ("eaf_meltshop",),
            "heat",
            "%",
            "Elemental Fe yield in EAF steelmaking (strict chemical assay gate)",
            requires_chemical_fe_assay=True,
        ),
        _spec(
            "E02.TAP",
            SectorId.IRON_MANUFACTURING,
            ("eaf_meltshop",),
            "heat",
            "kWh/t",
            "EAF electricity consumption per tapped liquid steel tonne",
        ),
        _spec(
            "W04",
            SectorId.IRON_MANUFACTURING,
            ("rebar_hot_rolling",),
            "rolling_lot",
            "%",
            "Saleable rebar rolling yield per billet mass",
        ),
        _spec(
            "W07.CROP",
            SectorId.IRON_MANUFACTURING,
            ("rebar_hot_rolling",),
            "rolling_lot",
            "kg",
            "Rebar rolling crop loss mass",
        ),
        _spec(
            "W07.COBBLE",
            SectorId.IRON_MANUFACTURING,
            ("rebar_hot_rolling",),
            "rolling_lot",
            "kg",
            "Rebar rolling cobble loss mass",
        ),
        _spec(
            "W07.SCALE",
            SectorId.IRON_MANUFACTURING,
            ("rebar_hot_rolling",),
            "rolling_lot",
            "kg",
            "Rebar rolling mill oxide scale mass",
        ),
        _spec(
            "E02.ROLLED",
            SectorId.IRON_MANUFACTURING,
            ("rebar_hot_rolling",),
            "rolling_lot",
            "kWh/t",
            "Rolling electricity consumption per saleable rebar tonne",
        ),
        _spec(
            "S01.RECEIVED",
            SectorId.IRON_MANUFACTURING,
            ("scrap_yard_reception",),
            "receipt_lot",
            "kg",
            "Scrap yard verified net received payload",
        ),
        _spec(
            "S01.ACCEPTED",
            SectorId.IRON_MANUFACTURING,
            ("scrap_yard_reception",),
            "receipt_lot",
            "kg",
            "Scrap yard QA-accepted payload (excluding rejected receipts)",
        ),
        _spec(
            "S01.ACCEPT_RATE",
            SectorId.IRON_MANUFACTURING,
            ("scrap_yard_reception",),
            "receipt_lot",
            "%",
            "Scrap yard independent receipt acceptance rate",
        ),
        _spec(
            "S02",
            SectorId.IRON_MANUFACTURING,
            ("scrap_yard_reception",),
            "receipt_lot",
            "%",
            "Scrap yard physical contaminant rate",
        ),
        _spec(
            "C07",
            SectorId.IRON_MANUFACTURING,
            ("scrap_yard_reception",),
            "receipt_lot",
            "CUR/t",
            "Quality-adjusted scrap procurement cost per accepted usable tonne",
        ),
        # Food & Beverage (3 processes)
        *(
            _spec(
                name,
                SectorId.FOOD_BEVERAGE,
                ("dairy", "beverage"),
                "batch_or_interval",
                unit,
                description,
            )
            for name, unit, description in (
                ("MET-CIP-00A", "count", "Qualified completed CIP cycle count"),
                ("MET-CIP-00B", "cycles/day", "Qualified CIP cycles per approved operating day"),
                ("MET-CIP-01A", "L", "Total measured CIP fresh water"),
                ("MET-CIP-01C", "kg", "Total measured CIP dosing chemicals"),
                ("MET-CIP-02A", "min/cycle", "Mean completed CIP cycle duration"),
            )
        ),
        _spec(
            "MET-CIP-02B",
            SectorId.FOOD_BEVERAGE,
            ("bakery", "dairy", "beverage"),
            "batch_or_interval",
            "min/event",
            "Mean completed line changeover duration",
        ),
        _spec(
            "MET-BAK-01",
            SectorId.FOOD_BEVERAGE,
            ("bakery",),
            "batch",
            "%",
            "Bakery dry-solids baking yield",
        ),
        _spec(
            "MET-BAK-01A",
            SectorId.FOOD_BEVERAGE,
            ("bakery",),
            "batch",
            "%",
            "Bakery ingredient-to-dough yield",
        ),
        _spec(
            "MET-BAK-02B",
            SectorId.FOOD_BEVERAGE,
            ("bakery",),
            "batch",
            "%",
            "Bakery wet baked yield",
        ),
        _spec(
            "MET-BAK-02C",
            SectorId.FOOD_BEVERAGE,
            ("bakery",),
            "batch",
            "kg",
            "Bakery intended moisture evaporation (not valued as financial waste loss)",
            allows_waste_financial_valuation=False,
        ),
        _spec(
            "MET-BAK-03A",
            SectorId.FOOD_BEVERAGE,
            ("bakery",),
            "batch",
            "%",
            "Bakery trimming & reject net loss rate after recoverable dough",
        ),
        _spec(
            "MET-BAK-04",
            SectorId.FOOD_BEVERAGE,
            ("bakery",),
            "batch",
            "%",
            "Baked product unit weight coefficient of variation",
        ),
        _spec(
            "MET-DAI-01A",
            SectorId.FOOD_BEVERAGE,
            ("dairy",),
            "batch",
            "%",
            "Dairy dry-solids recovery (primary + coproducts)",
            requires_density_gate=True,
        ),
        _spec(
            "MET-DAI-01B",
            SectorId.FOOD_BEVERAGE,
            ("dairy",),
            "batch",
            "%",
            "Dairy fat component recovery",
            requires_density_gate=True,
        ),
        _spec(
            "MET-DAI-01C",
            SectorId.FOOD_BEVERAGE,
            ("dairy",),
            "batch",
            "%",
            "Dairy protein component recovery",
            requires_density_gate=True,
        ),
        _spec(
            "MET-DAI-02",
            SectorId.FOOD_BEVERAGE,
            ("dairy",),
            "batch",
            "%",
            "Dairy wet-mass yield",
            requires_density_gate=True,
        ),
        _spec(
            "MET-DAI-03A",
            SectorId.FOOD_BEVERAGE,
            ("dairy",),
            "batch",
            "%",
            "Dairy transfer loss rate",
            requires_density_gate=True,
        ),
        _spec(
            "MET-DAI-03B",
            SectorId.FOOD_BEVERAGE,
            ("dairy",),
            "batch",
            "%",
            "Dairy filling loss rate",
            requires_density_gate=True,
        ),
        _spec(
            "MET-DAI-03C",
            SectorId.FOOD_BEVERAGE,
            ("dairy",),
            "batch",
            "%",
            "Dairy spoilage loss rate",
            requires_density_gate=True,
        ),
        _spec(
            "MET-DAI-04",
            SectorId.FOOD_BEVERAGE,
            ("dairy",),
            "batch",
            "%",
            "Dairy CIP product entrainment solids loss rate",
            requires_density_gate=True,
        ),
        _spec(
            "MET-BEV-01",
            SectorId.FOOD_BEVERAGE,
            ("beverage",),
            "filling_run",
            "%",
            "Beverage positive container overfill giveaway rate",
        ),
        _spec(
            "MET-BEV-01B",
            SectorId.FOOD_BEVERAGE,
            ("beverage",),
            "filling_run",
            "%",
            "Beverage signed net filling difference rate",
        ),
        _spec(
            "MET-BEV-01C",
            SectorId.FOOD_BEVERAGE,
            ("beverage",),
            "filling_run",
            "%",
            "Beverage underfill rejection rate",
        ),
        _spec(
            "MET-BEV-02",
            SectorId.FOOD_BEVERAGE,
            ("beverage",),
            "filling_run",
            "%",
            "Beverage startup purge & spillage net loss rate",
        ),
        _spec(
            "MET-BEV-03",
            SectorId.FOOD_BEVERAGE,
            ("beverage",),
            "filling_run",
            "%",
            "Beverage solid packaging scrap rate",
        ),
        _spec(
            "MET-FIN-04B",
            SectorId.FOOD_BEVERAGE,
            ("beverage",),
            "filling_run",
            "CUR",
            "Beverage liquid overfill giveaway financial valuation",
        ),
        _spec(
            "MET-FIN-04C",
            SectorId.FOOD_BEVERAGE,
            ("bakery", "dairy", "beverage"),
            "batch_or_run",
            "CUR",
            "Solid packaging scrap financial valuation",
        ),
        _spec(
            "MET-CIP-01B",
            SectorId.FOOD_BEVERAGE,
            ("dairy", "beverage"),
            "cip_cycle",
            "L/cycle",
            "CIP water per qualified cycle",
        ),
        _spec(
            "MET-ENG-07A",
            SectorId.FOOD_BEVERAGE,
            ("dairy", "beverage"),
            "cip_cycle",
            "kWh/cycle",
            "CIP electrical energy per qualified cycle",
        ),
        # Textile (2 processes)
        _spec(
            "KPI-W11.TX",
            SectorId.TEXTILE,
            ("weaving", "knitting"),
            "shift_run",
            "CUR",
            "Textile net cash/accounting vs combined waste & downgrade valuation",
            requires_confirmed_fabric_spec=True,
        ),
        _spec(
            "KPI-E08.TX",
            SectorId.TEXTILE,
            ("weaving", "knitting"),
            "shift_run",
            "kWh",
            "Textile conserved shared compressed-air / utility allocation",
        ),
        _spec(
            "PROXY-W01",
            SectorId.TEXTILE,
            ("weaving",),
            "shift_run",
            "unitless_proxy",
            "Weaving recorded target sum diagnostic proxy (non-decision)",
            proxy_only=True,
            allows_waste_financial_valuation=False,
        ),
        _spec(
            "PROXY-W02",
            SectorId.TEXTILE,
            ("weaving",),
            "shift_run",
            "%",
            "Weaving target-to-denominator diagnostic ratio proxy (non-decision)",
            proxy_only=True,
            allows_waste_financial_valuation=False,
        ),
        _spec(
            "PROXY-W03",
            SectorId.TEXTILE,
            ("weaving",),
            "shift_run",
            "%",
            "Weaving category target share diagnostic proxy (non-decision)",
            proxy_only=True,
            allows_waste_financial_valuation=False,
        ),
        _spec(
            "PROXY-K01",
            SectorId.TEXTILE,
            ("knitting",),
            "shift_run",
            "kg",
            "Knitting recorded non-missing reject sum diagnostic proxy (non-decision)",
            proxy_only=True,
            allows_waste_financial_valuation=False,
        ),
        _spec(
            "PROXY-K02",
            SectorId.TEXTILE,
            ("knitting",),
            "shift_run",
            "%",
            "Knitting missingness & positive-event coverage diagnostic proxy (non-decision)",
            proxy_only=True,
            allows_waste_financial_valuation=False,
        ),
    ]
)


def assert_process_belongs_to_sector(*, sector: SectorId, process: str) -> None:
    """Validate process name is canonical for the declared sector."""

    allowed = EIGHT_PROCESSES_BY_SECTOR.get(sector, ())
    if process not in allowed:
        raise ValueError(
            f"INVALID_PROCESS_FOR_SECTOR:sector={sector.value}:process={process}:allowed={allowed}"
        )


def assert_metric_applicable(*, metric_id: str, sector: SectorId, process: str) -> SectorMetricSpec:
    """Fail closed if a metric is invoked on an unmapped or wrong sector/process."""

    spec = PROCESS_APPLICABILITY_REGISTRY.get(metric_id)
    if spec is None:
        raise ValueError(f"UNKNOWN_SECTOR_METRIC:{metric_id}")
    if spec.sector != sector:
        raise ValueError(
            f"METRIC_SECTOR_MISMATCH:metric={metric_id}:expected={spec.sector.value}:got={sector.value}"
        )
    if process not in spec.allowed_processes:
        raise ValueError(
            f"METRIC_PROCESS_NOT_APPLICABLE:metric={metric_id}:process={process}:"
            f"allowed={sorted(spec.allowed_processes)}"
        )
    return spec


def ensure_same_factory_scope(*, factory_id: UUID, record_factory_ids: Iterable[UUID]) -> None:
    """Reject cross-factory data leakage across sector process pools."""

    for item_fid in record_factory_ids:
        if item_fid != factory_id:
            raise ValueError(f"CROSS_FACTORY_CONTAMINATION_FORBIDDEN:{item_fid}!={factory_id}")
