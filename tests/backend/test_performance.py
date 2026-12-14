import pytest

from taqamind.backend.app import create_app
from taqamind.backend.performance import (
    BUSINESS_STATEMENT_TARGETS,
    verify_business_statement_budget,
)


def test_registered_provisional_targets_match_documented_operations():
    schema = create_app().openapi()
    operations = {
        route["operationId"] for path in schema["paths"].values() for route in path.values()
    }
    assert set(BUSINESS_STATEMENT_TARGETS) == operations


def test_query_gate_rejects_over_budget():
    verify_business_statement_budget("listDatasets", 2)
    with pytest.raises(AssertionError, match="exceeded"):
        verify_business_statement_budget("listDatasets", 3)
