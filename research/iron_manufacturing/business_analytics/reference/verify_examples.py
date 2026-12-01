"""Execute a curated subset of synthetic gate fixtures with fixed trusted definitions."""
from presentation_gate import present, e

BASE = {'metric': 'E01', 'definition': 'B-v1', 'label': 'Electrical energy', 'status': 'VALID', 'origin': 'MEASURED_ACTUAL', 'value': '12', 'unit': 'kWh', 'factory': 'synthetic-factory', 'site': 'demo', 'subsector': 'EAF', 'boundary': 'approved-alpha', 'quantity_kind': 'electrical-energy', 'denominator': 'exposure-A', 'period': 'illustrative A', 'as_of': '2026-12-01T18:00:00Z', 'source': 'fixture', 'approved': True, 'reason': '', 'support': 2, 'expected': 2, 'coverage_required': False}
CASES = [('0', {'value': '0'}, '0 kWh'), ('12', {'value': '12'}, '12 kWh'), ('0.00004999', {'value': '0.00004999'}, '4.999E-5 kWh'), ('0.00005', {'value': '0.00005'}, '5E-5 kWh'), ('0.00005001', {'value': '0.00005001'}, '0.0001 kWh'), ('-0.00004999', {'value': '-0.00004999'}, '-4.999E-5 kWh'), ('-0.00005', {'value': '-0.00005'}, '-5E-5 kWh'), ('-0.00005001', {'value': '-0.00005001'}, '-0.0001 kWh'), ('wrong unit', {'unit': 'kg'}, 'UNIT_KIND_CONFLICT'), ('wrong kind', {'quantity_kind': 'mass'}, 'UNIT_KIND_CONFLICT'), ('approved MWh', {'unit': 'MWh'}, '12 MWh'), ('recognized money', {'origin': 'ACTUAL_RECOGNIZED', 'label': 'Recognized cost', 'unit': 'currency', 'quantity_kind': 'money', 'currency': 'EGP', 'value': '0.00005'}, 'EGP 0.00')]
REGISTRY = {
    ("E01", "B-v1", "MEASURED_ACTUAL", "approved-alpha"): (
        "Electrical energy", "complete", frozenset({("kWh", "electrical-energy"), ("MWh", "electrical-energy")})
    ),
    ("E01", "B-v1", "ACTUAL_RECOGNIZED", "approved-alpha"): (
        "Recognized cost", "complete", frozenset({("currency", "money")})
    ),
}

if __name__ == "__main__":
    for name, changes, expected in CASES:
        try:
            observed = present(BASE | changes, REGISTRY)["value"]
        except e.ContractError as error:
            observed = str(error)
        assert observed == expected, (name, expected, observed)
    print(f"{len(CASES)} curated presentation fixtures passed")
