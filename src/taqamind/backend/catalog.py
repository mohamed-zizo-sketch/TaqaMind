"""Project the fixed task catalog from the scientific domain contracts."""

from functools import cache

from taqamind.backend.contracts import Task
from taqamind.core.contracts import DatasetContract, DomainContract
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.domains.food_beverage.domain import build_food_beverage_domain
from taqamind.domains.food_beverage.processes.bakery import TASK_ID as BAKERY_WASTE_TASK
from taqamind.domains.iron_manufacturing.domain import build_iron_manufacturing_domain
from taqamind.domains.textile.domain import build_textile_domain_contract


@cache
def _domains() -> tuple[DomainContract, ...]:
    return (
        build_food_beverage_domain(),
        build_iron_manufacturing_domain(),
        build_textile_domain_contract(),
    )


def get_task_contract(sector: str, process: str, task: str) -> DatasetContract:
    return (
        next(domain for domain in _domains() if domain.domain_id == sector)
        .get_task(process, task)
        .dataset_contract
    )


@cache
def task_catalog() -> tuple[Task, ...]:
    records = []
    for domain in _domains():
        for process in domain.processes:
            for task in process.tasks:
                contract = task.dataset_contract
                records.append(
                    Task(
                        sector=domain.domain_id,
                        process=process.process_id,
                        task_id=task.task_id,
                        mapping_targets={c.name: c.unit for c in contract.all_columns},
                        contract_version=contract.version,
                        contract_fingerprint=calculate_contract_fingerprint(contract),
                        target_unit=contract.target.feature.unit,
                        target_confirmation=contract.target.confirmation.status.value,
                        production_execution="unavailable_pending_authority",
                        academic_demo_available=(domain.domain_id, process.process_id, task.task_id)
                        == ("food_beverage", "bakery", BAKERY_WASTE_TASK),
                    )
                )
    return tuple(sorted(records, key=lambda row: (row.sector, row.process, row.task_id)))
