# Food & Beverage Research — Data Governance & Confidentiality (FB-R-D)

1. **Anonymization & Minimization:** Replace plant/supplier names with canonical `factory_id` codes; exclude commercial pricing, customer PII, and proprietary ingredient ratios unless explicitly authorized.
2. **Raw Data & Correction Lineage:** Preserve raw factory exports read-only; record measurement revisions via `record_revision` rather than silent overwrites.
3. **Inspection vs Redistribution:** Distinguish permission to inspect factory data internally from permission to redistribute or publish; never commit restricted factory datasets to git repositories.
4. **Target Confirmation Governance:** All collected targets remain `UNCONFIRMED` until signed off by the responsible factory engineer/QA lead.
