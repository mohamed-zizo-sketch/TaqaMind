# Entities

Selected definition fields from the accepted external research artifact. Rows retain their original grain and order.

| Entity | Label | Authority | Grain | Stable key | Lifecycle |
| --- | --- | --- | --- | --- | --- |
| FAC | Factory and site | MASTER | One registered site within a factory | tenant_id,factory_id,site_id | Effective registration and exit |
| AST | Asset configuration | CMMS | One asset configuration revision at a site | asset_id,config_id | Effective engineering approval |
| GRA | Product and material grade | MASTER | One site-local grade definition | grade_id | Effective mapping with owner approval |
| EVT | Production event | MES | One heat, rolling lot, receipt event or handling operation | event_id,event_kind | Plan, execute, close, release and correct |
| PLN | Production plan line | PLAN | One event or job in frozen plan version | plan_id,event_id | Freeze, supersede or cancel |
| MOV | Material movement | MES | One weighed movement or measured stock transfer | movement_id | Release, reverse or correct with genealogy |
| ASY | Assay result | LIMS | One sample×analyte method result | assay_id | Qualify, release, correct |
| DSP | Terminal disposition | QA | One material fragment×disposition purpose | disposition_id | Approve, supersede or withdraw |
| STA | Asset operating interval | SCADA | One disjoint asset state interval | state_id | Validate or correct evidence |
| CAP | Ideal rate and capacity | CMMS | One asset×grade×operating regime policy | capacity_id | Approve effective rule before use |
| REC | Scrap delivery and receipt | WB | One local verified physical receipt | receipt_id | Arrive, weigh, inspect, release |
| SUP | Supplier master | PROC | One supplier in the site's identity namespace | supplier_id | Approve effective identity and revisions |
| COM | Delivery commitment and settlement reference | PROC | One approved delivery commitment | commitment_id | Freeze terms, receive, settle, reverse through ledger |
| INS | Quality inspection | QA | One released inspection or sample | inspection_id | Capture method, release, correct or withdraw |
| INV | Inventory snapshot | INV | One location×grade×basis×time | snapshot_id | Close, correct and reconcile holdings |
| MTR | Meter topology node | EMS | One meter×effective configuration | meter_id,meter_config_id | Commission, assign and revise topology |
| BND | Measurement boundary | EMS | One boundary version×meter membership | boundary_id,boundary_version,meter_id | Approve effective membership |
| INT | Meter reading interval | EMS | One physical channel×interval×revision | interval_id | Ingest, certify and correct |
| CAL | Calibration and reset evidence | EMS | One calibration certificate or reset/rollover event | certificate_id | Qualify, expire or correct |
| EAL | Energy allocation bridge | EMS | One source interval×recipient×method | energy_allocation_id | Approve and freeze rule |
| FUL | Fuel quantity and heating basis | EMS | One fuel observation by asset and period | fuel_id | Qualify carrier and correct |
| TAR | Tariff and billing terms | LEDGER | One account×boundary×TOU×effective window | tariff_id | Approve effective tariff before use |
| POS | Ledger posting or cost scenario | LEDGER | One distinct posting or approved scenario line | posting_id | Post, reverse or correct |
| FXR | Exchange rate | LEDGER | One currency pair×rate date×provider | fx_id | Approve effective revision |
| PAL | Ledger allocation bridge | LEDGER | One posting×recipient cost object×method | allocation_id | Approve partition and reconcile |
| PRQ | Prediction request | TM | One scoped submitted request | request_id | Submit, block, fail, complete or retry |
| OBS | Prediction input observation | TM | One verified immutable input snapshot | observation_id | Capture and accept, supersede through new snapshot |
| PRD | Prediction response | TM | One completed response linked to event revision | response_id | Issue against frozen model and contract |
| ACT | Measured actual outcome | QA | One event×target×measurement revision | actual_id | Measure, release, approve, correct or withdraw |
| LNK | Prediction actual linkage | TM | One decision×actual revision×policy version | link_id | Versioned qualification and revocation |
| POP | Expected population snapshot | PLAN | One independently derived scope×policy×cutoff version | population_id | Freeze, publish and supersede |
| MEM | Expected population member | PLAN | One expected key/window/field in population version | population_id,population_version,member_id | Expected, excluded, cancelled or pending |
| REV | Revision envelope | MASTER | One source record version for stable scoped key | record_id,record_version | Append, approve, supersede, withdraw, reverse |
| QAL | Field qualification | QA | One expected member×field assessed as of cutoff | qualification_id | Assess, release or correct |
| CLK | Local calendar | PLAN | One shift or period in approved calendar version | calendar_id,period_id | Effective approval with timezone reference |
| MIX | Normalization strata | MES | One frozen comparison×stratum assignment | mix_id,stratum_id | Freeze weights and methodology |
| ORP | Approved constraint parameter | CMMS | One approved scope×parameter version | parameter_id | Engineering sign-off and expiry |
| FEA | Versioned prediction feature instance | TM | One verified observation×feature version | feature_instance_id | Freeze source evidence and feature availability |
