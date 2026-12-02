# 03 — Four-Task Modelability Dispositions & Unresolved Owner Decisions

Full machine-readable matrix: [TX_R_F_Final_Four_Task_Modelability_Matrix.csv](tables/TX_R_F_Final_Four_Task_Modelability_Matrix.csv).

## Final Four-Task Scientific Readiness Dispositions

Engineering capability, descriptive research eligibility, empirical modelability, and industrial production qualification remain strictly separated. **All four tasks remain `NOT_QUALIFIED` for industrial production training:**

- **Weaving Waste V1 (`weaving_beam_batches`):** `SCIENTIFIC_MODELABILITY_DEFERRED`
- **Knitting Waste V1 (`knitting_shift_runs`):** `SCIENTIFIC_MODELABILITY_DEFERRED`
- **Weaving Energy V2 (`weaving_energy_batches`):** `COLLECTION_MODE_ONLY — EMPIRICAL MODELING FORMALLY DEFERRED`
- **Knitting Energy V2 (`knitting_energy_runs`):** `COLLECTION_MODE_ONLY — EMPIRICAL MODELING FORMALLY DEFERRED`

> The historical `137` synthetic Textile engineering tests at `91192e51b450a9b76b3343b297e6029806dec1b1` verify software/contract plumbing on synthetic fixtures only and must not be represented as a synchronized final regression of any unpublished `WP10-C1` source tree or as empirical qualification.

## Unresolved Scientific Owner Decisions (`D-TX-01` .. `D-TX-05`)

All five owner decisions remain **UNRESOLVED** pending authoritative owner sign-off:

1. **`D-TX-01` (Missing `planned_utilization_pct`):** No universal `100%` utilization default is permitted.
2. **`D-TX-02` (Energy unit metadata, calibration & rollover authority):** No nameplate `kW * hr` substitution for measured `kWh`; meter-delta tolerance subject to calibration and owner approval ([FORM_02_MeasurementBoundary.md](forms/FORM_02_MeasurementBoundary.md)).
3. **`D-TX-03` (Air-jet compressed-air electrical attribution):** Explicit boundary declaration required (`machine_drive_only` vs `drive_plus_compressed_air`) via [FORM_02_MeasurementBoundary.md](forms/FORM_02_MeasurementBoundary.md).
4. **`D-TX-04` (Weaving length-to-mass conversion):** Fabric-state-specific (`grey` vs `finished`) width, GSM, and shrinkage/regain specification required.
5. **`D-TX-05` (Waste target semantics & genuine zero outcomes):** Explicit unit (`yd`/`kg`), tare/moisture convention, and `MEASURED_ZERO` vs `MISSING` protocol required via [FORM_01_TargetConfirmation.md](forms/FORM_01_TargetConfirmation.md).
