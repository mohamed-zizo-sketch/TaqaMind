# EAF physical modeling assessment

## EAF Waste

Choose one heat, boundaries from charge additions through tap, and one accounting policy for recovering skulls and scrap. Define `Fe_i = m_i · w_Fe,i`, where mass is kg, the **elemental** Fe fraction is dimensionless on the same wet/dry basis and the result is kg Fe. With mutually exclusive accounting streams,

```text
Fe_charge + Fe_additions + Fe_opening_inventory
= Fe_tapped + Fe_closing_inventory + Fe_slag + Fe_dust
  + Fe_recovered_external + Fe_unrecovered_other + closure_error
```

Measure tapped and charged mass where available and use representative assays for heterogeneous streams. Log estimates for opening and closing heel, sampled slag Fe-bearing phases, dust capture/loss and unmeasured residues. Distinguish entrained metallic Fe from oxidized Fe in slag; oxidation converts phases but conserves elemental Fe. Do not subtract gross slag mass from elemental Fe. Classify externally recovered material once according to the destination ledger. A recovered skull credited as a production output must not also be counted as unrecovered residue or closing heel. Keep closure error explicit with sign and uncertainty. Large closure error invalidates a label. Align this physical target with the pinned contract, whose inclusion list currently mentions nonmetallic contamination. [Static HBI EAF balance, sections 3.1–3.2](https://www.mdpi.com/2075-4701/10/3/311) · [EAF/LF slag characterization, section 3](https://www.mdpi.com/2075-4701/15/3/279)

A prospective estimate may use frozen recipe and supplier Fe ranges, a prior already-closed heel estimate, and same-furnace calibrated partition/loss scenarios. Its predicted ending inventory, slag and residues are scenarios with assumptions. Actual current-heat tap, assays, skull recovery and ending inventory contribute to reconciliation only. A1 illustrates 300–500 kg Fe in one 1,000 kg stream as Fe fraction varies from 0.30 to 0.50. It is not a plant heat or measured loss.

## EAF Energy

Use the furnace thermal boundary for process requirements and a separate electrical-meter boundary for the contract, namely transformer plus separately attributed dedusting feeder over the same tap-to-tap heat. With a common reference state, sensible heat is `Σm∫c_p(T)dT` and latent heat is `ΣmL`. With kg, kJ/(kg·K), K and kJ/kg these expressions give kJ. Phase and reaction terms depend on mixture and temperature. Include slag/off-gas enthalpy, cooling, radiation and retained material inventory in explicit terms, counting each loss once. Subtract only useful independently defined chemical and burner heat, avoiding double-counted carbon oxidation, burner input or enthalpy. Chemical heat and thermal efficiency are not meter readings. [HBI study, section 3.2, equations 14–20](https://www.mdpi.com/2075-4701/10/3/311) · [Five industrial EAFs, sections 2.2 and 4](https://www.mdpi.com/2075-4701/11/9/1348)

For an illustrative positive net furnace thermal demand `Q_net` in MJ, a meter-boundary engineering expression is `E = Q_net/(3.6·η) + E_extraction` kWh. Here `η` is a separate transfer factor in (0,1], `3.6` is MJ/kWh, and extraction is active kWh over the same allocated window. If a model already includes transfer losses in Q, collapse or redefine η to avoid double counting. Negative net demand, unknown losses or shared extraction without attribution invalidate the interpretation. Calibration requires local feed chemistry, planned charge state/temperature, meter tags, energy and actual throughput, and different maintenance/furnace regimes. Freeze recipe, planned charge and setpoints. Reserve meters, actual durations and actual flux/fuel/oxygen records for outcome and calibration. A2 changes only assumed efficiency. No universal furnace coefficient is assigned.
