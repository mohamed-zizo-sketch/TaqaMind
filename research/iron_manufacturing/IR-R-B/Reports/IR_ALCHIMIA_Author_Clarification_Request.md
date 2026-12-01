# Draft clarification request to ALCHIMIA dataset authors

Dear Dr. Blazquez and Dr. Dettori,

We are reviewing the three public ALCHIMIA scrap-arrival datasets for TaqaMind, an industrial research project. We would like to understand which fields can support a forecast at the entry weighbridge, before unloading and inspection. Could you clarify the following separately for Plants A, B and C?

1. What does Weight represent? Is it the laden vehicle, the payload after tare, a declared weight or a settlement-adjusted value? At what process step is it measured, recorded and available? Can inspection deductions change it?
2. How are Soil, Water and Other quantified? Please distinguish physical weighing, sampling or inspection estimates and deductions. What is the basis for moisture, how are results rounded, and what do recorded zeros mean? Is there a separate uninspected state?
3. What does one row and one ID represent? In Plant B, can repeated IDs or identical rows be legitimate line items, re-inspections, split receipts or updates? Is an approved grouping key or line identifier available?
4. Are ScrapType and Warehouse entered before inspection, or can they be reassigned afterward? Are entry and exit fields event timestamps, and what timezone is used? Is an outcome availability or finalization timestamp kept separately?
5. Are there any documented grade mappings across deposits or mode-specific data dictionaries? An anonymized example showing entry weight, tare, inspection timing and final recorded values would be sufficient.

We would use your clarification for scientific documentation and cite the sources you identify. We do not need plant or supplier identities.

Thank you.
