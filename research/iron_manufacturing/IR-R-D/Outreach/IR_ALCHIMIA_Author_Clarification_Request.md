# Draft for approval · ALCHIMIA data clarification

Dear David Blazquez and Stefano Dettori,

We are working on TaqaMind, an academic project that studies which factory observations can support scientifically defensible waste and energy forecasts. We reviewed your deposits [Scrap dataset for plant A](https://zenodo.org/records/17630721), [Scrap dataset for plant B](https://zenodo.org/records/17632122) and [Scrap dataset for plant C](https://zenodo.org/records/17633305). Our timing of interest is immediately after verified entry registration and permitted weighing, before unloading or inspection. We would appreciate a short data-dictionary clarification for each plant.

1. What does `Weight` in kg represent at each plant? Is it laden vehicle, payload, declared, measured, or settlement-adjusted mass? Is separate tare captured, and when do each weighing event, timestamp and value become usable?
2. Please confirm the reported units and estimation or measurement method of `Soil`, `Water` and `Other`. Are they physically weighed, estimated from samples or recorded as commercial deductions? What moisture basis, rounding and detection limits apply? Can the components overlap? Do zeros mean measured absence, below detection, uninspected or zero deduction?
3. What is one source row and one ID for each transport mode? In Plant B, can an ID legitimately identify multiple line items, inspections, revisions or transactions? Is there a stable line key or authoritative version rule?
4. Is `ScrapType` the declaration available at entry or the inspected result? When is `Warehouse` assigned or revised? Are entry/exit values event times, and in what timezone? When is each field released and when does the outcome first become available, including revisions?
5. The deposited files list CC BY 4.0. Could you confirm the appropriate permission or license for any **additional** data dictionary, pseudonymized example and related metadata, including use in internal academic experiments and redistribution or quotation?

One annotated, redacted example or field lineage table would be sufficient. We do not need identities, supplier terms or partner names. We will cite the source and keep unpublished material within any permissions you specify.

Thank you,  
[Name, institution and faculty supervisor]
