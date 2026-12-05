# Uncertainty and sensitivity assessment

## Deterministic checks

[The scenario output](../Results/Illustrative_Sensitivity_Scenarios.csv) identifies fixed inputs, parameter swept, units and formulas for A1–A6. Each row is an explicitly hypothetical calculation, without an assigned probability or industrial interpretation. The ranges are chosen to exhibit dependence, not claimed as plausible operating thresholds or measured distributions. [SI Brochure](https://www.bipm.org/en/publications/si-brochure)

| Exercise | Domain and assumptions | Numerical effect | Local uncertainty or invalidation |
| --- | --- | --- | --- |
| A1 Fe fraction | `m≥0, 0≤w≤1`; kg × mass fraction yields kg Fe for an isolated stream | 1,000 kg at Fe fraction 0.30–0.50 gives 300–500 kg Fe | Subsampling and moisture basis, mass accuracy, phase and recovery attribution. The example does not estimate a heat's loss. |
| A2 EAF energy | Positive Q in MJ, `0<η≤1`, nonnegative same-window extraction kWh | 3,600 MJ and 50 kWh extraction give 1,716.67 to 1,161.11 kWh as η goes 0.60→0.90 | Common reference, unknown heat losses, correlated η and Q, temperature and meter validity. Do not divide twice if Q includes transfer losses. |
| A3 crop mass | ρ>0 in kg/m³, A>0 in m², ℓ≥0 in m. Uniform section/density at cut | 7.85–23.55 kg for 0.10–0.30 m at example geometry | Area measured at the wrong stage, plan-vs-actual cut, thermal expansion, billet counts. The result excludes other losses. |
| A4 drive work | Positive torque in N·m, nonnegative rotation in rad and `0<η≤1` | 10 MJ work gives 3.70→2.92 kWh as efficiency goes 0.75→0.95 | Torque instrument, transmission, material variation. Positive-work expression excludes imported or exported regeneration and auxiliary loads. |
| A5 hoist work | Payload and upward lift ≥0, standard gravity assumption | 2,000 kg gives 0.01090 to 0.03269 kWh equivalent over 2–6 m | Scale, actual path, payload vs tackle, drive and control uncertainty. Bound applies only to the defined upward work. |
| A6 duty envelope | P≥0 active kW, h≥0 and fraction in [0,1] within the stated scenario | 100 kW for one hour at 0.25–1.00 gives 25–100 kWh | Incorrect active-input rating, overlapping operation, overload/duty, standby and missing factor. Do not infer full load. |

## Local measurement uncertainty

For a future adopted function `f(x)`, first-order variance propagation uses `u²(f) = J Σ Jᵀ` where the sensitivity vector J uses output units per input unit and Σ uses compatible squared/cross input units. Estimate meter/weighbridge calibration, assay and temperature repeatability, correlated inputs and source sampling from local verification. For `m·w`, sensitivities are `w` and `m`; for the heat example, `∂E/∂Q=1/(3.6η)` and `∂E/∂η=−Q/(3.6η²)`. For a wet-basis ratio or historical aggregate, denominator uncertainty and its covariance with the numerator matter, and division near zero is unstable. Model uncertainty from structural boundary or recoverability disagreements using distinct scenarios, not solely numerical error bars.

Unknown inspection conventions, incomplete meters, overlapping equipment allocations and mixed units are validity gates. Report coverage and discontinuities before numerical precision. Use a distributional propagation method only after justifying input distributions, dependencies and the model domain. No confidence or prediction intervals are reported. [JCGM 100:2008, sections 5.1–5.2](https://www.bipm.org/en/doi/10.59161/jcgm100-2008e)
