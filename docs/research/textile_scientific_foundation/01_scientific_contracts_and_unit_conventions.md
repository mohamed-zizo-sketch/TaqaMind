# 01 — Scientific Contracts & Physical Unit Conventions

## Immutable Canonical Contract Fingerprints (Baseline `91192e51b450a9b76b3343b297e6029806dec1b1`)

| Task | Dataset Contract | SHA-256 Fingerprint |
| :--- | :--- | :--- |
| Weaving Waste V1 | `weaving_beam_batches` | `74970fe126ec5f1c89db13aa3120a915bbe9a220125ff0857ec8640222ed935f` |
| Knitting Waste V1 | `knitting_shift_runs` | `ddcc82b1d5cf59728759b0d1b607bd9ddd17e14ea6ee9012df25d08aa1f2eb84` |
| Weaving Energy V2 | `weaving_energy_batches` | `4f62714cdd98f8109eca6833df28b11a5c48895ea1fe6cb033155c2133f4c139` |
| Knitting Energy V2 | `knitting_energy_runs` | `3eb03196f8176199d7cc41efd59e3c2a5771a0ae97867d6d75c5f825d432d115` |

## Accepted Industrial Physics, Unit Conventions & Declared Tolerances

- **Yarn Linear Density (ISO 1144):** $\text{tex} = 590.5 / N_e$ applies to English cotton count single-ply `Ne/1` cotton yarn where resultant tex equals single-yarn tex. It does not independently verify fiber blend or complete multi-component yarn composition.
- **Knitting Tightness Factor:** TaqaMind accepts the `cm` convention $K_{\text{cm}} = \sqrt{\text{tex}} / l_{\text{cm}}$ (`tex^0.5/cm`), which is exactly $10\times$ larger than the publisher CSV `mm` convention $K_{\text{mm}} = \sqrt{\text{tex}} / l_{\text{mm}}$. Conventions must never be mixed without explicit conversion.
- **Declared Numerical Comparison Tolerances (Bounded Physical Verification):** Independent reconstruction comparisons in [bounded_physical_verification.py](reproducibility/bounded_physical_verification.py) use tolerance-based numerical matching (`rtol = 2e-2`, `atol = 0.1` for `tex`; `rtol = 2e-2`, `atol = 0.05` for tightness factor), **not** bit-for-bit floating-point equality.
- **Weaving Construction & Fabric-State Limits:** Length-to-mass conversion is fabric-state-specific (`grey` vs `finished` shrinkage, crimp, moisture regain) and requires confirmed width and areal density (`D-TX-04`).
- **Waste & Energy Measurement Boundaries:** `NULL` outcomes are never imputed as `0` ([FORM_01_TargetConfirmation.md](forms/FORM_01_TargetConfirmation.md), `D-TX-05`). Electrical energy requires calibrated sub-meter `kWh` deltas and signed [FORM_02_MeasurementBoundary.md](forms/FORM_02_MeasurementBoundary.md) separating machine drive from shared air-jet compressors (`D-TX-03`).
- **Research-Only Meter Delta Tolerance Disclaimer:** The `0.05 kWh` tolerance in [research_template_validator.py](reproducibility/research_template_validator.py) is a research-only nominal check tolerance, **not** a universal industrial measurement standard; actual production tolerance remains subject to meter resolution, calibration, measurement uncertainty, and owner approval (`D-TX-02`).
- **Literature Qualification:** All quantitative literature ranges and manufacturer ratings remain qualified by original technology, fabric state, units, and boundary, and are never substituted for measured factory observations.
