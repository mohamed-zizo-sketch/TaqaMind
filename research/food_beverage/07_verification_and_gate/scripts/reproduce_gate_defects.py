"""Reproduce FA-G01 through FA-G04 against the exact supplied Final Assurance validator."""

from __future__ import annotations

import sys
from pathlib import Path

FINAL_ASSURANCE_REPRO = Path(r"C:\t\Food_Beverage_Data_Research_Final_Assurance\Reproducibility")
OUT_LOG = Path(r"C:\t\Food_Beverage_Data_Research_Final_Publication_Gate\01_PreFix_Reproduction\FB_Gate_PreFix_Defects_Reproduction.log")

sys.path.insert(0, str(FINAL_ASSURANCE_REPRO))
import validate_final_assurance as fa  # noqa: E402


def main() -> int:
    OUT_LOG.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"source_validator={fa.__file__}",
    ]

    # FA-G01: planned_processing_temp_c = "garbage"
    fa_g01_rec = {
        "factory_id": "F",
        "batch_id": "B",
        "record_revision": 1,
        "production_line_id": "L",
        "production_timestamp": "2026-12-01T06:00:00+02:00",
        "product_category": "bread",
        "planned_batch_quantity_kg": 100,
        "planned_raw_material_kg": 110,
        "planned_processing_temp_c": "garbage",
        "planned_processing_duration_min": 1,
    }
    res_g01 = fa.validate_record(fa_g01_rec, task_key="bakery_waste_v1", kind="waste_inputs")
    lines.append(f"FA-G01_NUMERIC_GARBAGE={res_g01}")

    # FA-G02: record_revision = 2 with no correction_reason on input
    fa_g02_rec = {
        **fa_g01_rec,
        "planned_processing_temp_c": 240,
        "record_revision": 2,
    }
    res_g02 = fa.validate_record(fa_g02_rec, task_key="bakery_waste_v1", kind="waste_inputs")
    lines.append(f"FA-G02_INPUT_REV2_NO_REASON={res_g02}")

    # FA-G03: energy outcome 999 vs meter diff 1, missing machine/meter/boundary identities
    fa_g03_rec = {
        "factory_id": "F",
        "batch_id": "B",
        "record_revision": 1,
        "total_electrical_energy_kwh": 999,
        "meter_start_kwh": 100,
        "meter_end_kwh": 101,
        "measurement_start_ts": "2026-12-01T06:00:00+02:00",
        "measurement_end_ts": "2026-12-01T08:00:00+02:00",
        "target_status": "CONFIRMED",
    }
    res_g03 = fa.validate_record(
        fa_g03_rec,
        task_key="bakery_energy_v2",
        kind="energy_outcomes",
        require_training_eligible=True,
    )
    lines.append(f"FA-G03_ENERGY_MISMATCH_AND_MISSING_IDS={res_g03}")

    # FA-G04: rollover_max_register_kwh = NaN
    fa_g04_rec = {
        **fa_g03_rec,
        "meter_start_kwh": 100,
        "meter_end_kwh": 1,
        "rollover_max_register_kwh": float("nan"),
        "rollover_reconciled": True,
    }
    res_g04 = fa.validate_record(
        fa_g04_rec,
        task_key="bakery_energy_v2",
        kind="energy_outcomes",
        require_training_eligible=True,
    )
    lines.append(f"FA-G04_NONFINITE_ROLLOVER_NAN={res_g04}")
    lines.append("PREFIX_REPRODUCTION_COMPLETE")

    text = "\n".join(lines) + "\n"
    OUT_LOG.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
