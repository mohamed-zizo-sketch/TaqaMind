# Academic data-sharing and anonymization specification

## Scope and permission record

Before receiving data, the faculty supervisor and factory data owner sign an access schedule defining task, named users, purpose, event period, fields, locations, retention deadline, incident route and destruction/return process. Record explicit decisions, owner, date and supporting agreement for each permission below. Where a permission is absent, that use is unapproved. The factory and university should review any applicable legal obligations independently.

| Use | Evidence required |
| --- | --- |
| Academic measurement and descriptive review | Owner identifies permitted records, analysis workspace, authorized analysts and allowable exports |
| Internal supervised or other experiment | Separate affirmative written approval, approved scientific protocol, appropriate protections and a verified independent holdout |
| Publication or presentations | Release owner approves outputs and citation, aggregation and suppression rules and optional embargo |
| Redistribution of raw data or derivative record-level material | Explicit granularity, recipients, scope and license; raw reuse permission is separate from academic analysis |
| Contractor, cloud or cross-border processing | Named system and recipients, storage region, access, subcontracting limits and owner review |
| Retention and closure | Exact expiry by purpose, documented deletion/revocation, allowed audit receipts and downstream copy controls |

Maintain proprietary recipes, supplier quantities, studies with limited rights, identifiable worker/customer codes and raw source records outside the public production repository. A notebook, file attachment or cloud artifact can disclose raw headers, embedded outputs or timing. Review every outbound artifact including workbook examples and metadata before release.

## Pseudonymization and field minimization

Use stable factory-local pseudonyms for factory, heat/lot/receipt, supplier, equipment, shipment and related group IDs. The factory generates consistent pseudonyms using a keyed digest or mapping. The controlled mapping and any secret remain with the owner. Maintain namespaces per factory and identifier type and document join cardinality. For an approved re-release preserve stable keys or capture an approved remapping version. Redact names, license plates, contact details, price and settlement terms unless necessary and specifically authorized.

Preserve exact relative order, intervals and event/time zone semantics for scientific replay. If calendars are sensitive, apply a stable factory-level time shift only after showing that within-factory chronology, intervals and critical season/shift signals are preserved or explicitly suppressed. Keep true timestamps with the controlled owner. Do not introduce row-level jitter. Retain factory isolation and paired groups even in public aggregates unless disclosing them poses a re-identification risk. Pseudonymization leaves residual linkage risk through rare grades, dates, suppliers, job patterns and combinations. Review small cells and prominent events before releasing aggregates.

## Custody, provenance and quality assurance

- Freeze original raw deliveries and hash each file. Add a restricted manifest with source owner, extraction time, source application, coverage, field definition, original measurement units and transformation version. Keep normalized data and approval/hold states separate from raw originals.
- Role-limit the restricted store, log access and approved transfers, use approved encryption and prohibit public repository commits, public folder links and raw examples in shared issue trackers. Use institutional backups under the same retention policy.
- Separate an original measured/observed value from estimates, physically measured outcomes, administrative deductions and modeled quantities. Record first availability and every correction, method revision, instrument and uncertainty. Validate that allowed older values can be replayed at the forecast cutoff.
- For partner or published datasets maintain a rights registry including a link to the deposit, terms and redistribution/attribution requirements. The public ALCHIMIA data license does not determine rights for unpublished replies or additional examples.
- Record deletion or return of restricted originals and all copies at closeout or revocation, and retain the minimal agreed audit receipt. Only approved aggregate outputs leave the research environment.
