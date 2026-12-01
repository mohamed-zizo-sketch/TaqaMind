# Initial process and target assessment

The six source contracts define three Waste V1 quantity targets and three Energy V2 electrical targets. All six default to `UNCONFIRMED`. Prediction uses the information visible at each task cutoff. Outcomes stay in the measured target or in post-production reconciliation. Evidence identifiers resolve in [the literature register](../05_Literature/IR_Literature_References.csv).

## EAF meltshop

```text
Scrap, DRI, other metallics, flux and opening hot heel
    ↓ basket charging, DRI feeding, melting and refining
Electricity, oxy-fuel, oxygen and carbon → furnace
    ↓
Tapped liquid steel, closing heel, slag, dust, splash and recoverable skulls
```

**Waste** measures net non-recovered material per heat in metric tons under the existing contract. Its operating reconciliation uses charge and tap scales with credited skulls. Its inclusion list mentions scrap nonmetallic contaminants alongside iron oxide and dust. That creates an unresolved interpretation if the target is named metallic loss. For a physically coherent Fe balance, estimate the iron entering in each stream, account for opening and closing heel and all outputs, distinguish metallic Fe from oxidized Fe, and record recoverability separately. Gross slag, wet baghouse dust and gross charge-to-tap difference can each contain material outside the metallic-iron scope. Distinguish yield, credited losses and avoidable waste in the partner measurement protocol. Assess actual scale pairing, calibration and uncertainty before setting a tolerance. [EAF slag flowsheet study](https://www.mdpi.com/2075-4701/15/3/279) · [JRC Iron and Steel Production BREF](https://bureau-industrial-transformation.jrc.ec.europa.eu/reference/iron-and-steel-production)

**Energy** measures active kWh across the furnace transformer and dedicated dedusting feeder over one tap-to-tap heat. Include the extraction feeder only for the recorded interval and document how shared metering is allocated. Power demand in kW, cumulative active energy, reactive measurements, chemical heat and facility bill electricity have different meanings. Present specific electrical energy as kWh divided by a named mass. Actual tapped mass is suitable for a retrospective KPI, while planned tap mass produces a planned-throughput intensity. Record both explicitly. A supplier/furnace setpoint or pre-event charge recipe can be eligible. End-of-heat assay, tap weight, actual energized minutes and cumulative measured energy belong to the outcome record. [Five-furnace study](https://www.mdpi.com/2075-4701/11/9/1348) · [Physical feature engineering study](https://www.mdpi.com/2075-4701/15/1/13)

**Operating levers and context.** Charge mix, planned flux/oxygen, charge quantity and planned energy sequence are controllable within recipe and plant constraints. Supplier composition, incoming moisture, prior heel and refractory condition are context variables for the current decision. DRI fraction interacts with metallization, gangue and temperature. Oxygen can add chemical heat while increasing oxidation losses under some conditions. Literature supports conditional mechanisms and furnace-specific associations. It supplies no universal direction or factory parameter.

## Rebar hot rolling

```text
Billets, opening work in process and pass/cutting plans
    ↓ reheating → descaling → rolling/slitting → cooling → cutting/sorting
Fuel, drive electricity and auxiliary electricity → their respective consumers
    ↓
Accepted rebar, return stock, crop/cobble scrap, rejects, scale and closing work in process
```

**Waste** sums weighed crop ends, cobble scrap and dimensional rejects with reconciled mill scale per campaign lot. Confirm whether reheating scale and downstream descaling losses are captured, whether scale is dried or moisture-corrected, and which lot owns delayed scrap-bin movements. Distinguish recoverable scrap and reclassified saleable material. A direct lot balance should check input bills, output scales, separately counted return stock and lot inventory. Avoid counting a diverted bar in both crop and reject bins. Retain categories before aggregation so episodic cobbles and more predictable crop losses can be assessed separately. A nominal scale percentage produces an engineering estimate flagged independently of weighed labels. [Hot rolling BREF](https://bureau-industrial-transformation.jrc.ec.europa.eu/reference/ferrous-metals-processing-industry) · [Scale formation laboratory study](https://www.mdpi.com/2075-4701/14/2/189)

**Energy** integrates the main stand drives, reheating electrical auxiliaries and water-cooling pumps for the rolling lot. The source definition omits pumps in the short narrative but includes them in the explicit component list. Confirm auxiliary/pump feeder inventory and carryover between lots. Exclude reheating gas and EAF feeders. Deformation work depends on grade, temperature and reduction schedule. Thermal furnace fuel requires a separate balance. Plate rolling work and commercial force observations support candidate mechanisms, with transfer to rebar contingent on line and product configuration. [Plate rolling electricity study](https://journal.hep.com.cn/aimsera/EN/10.3934/era.2025019) · [Commercial roll-force study](https://www.mdpi.com/2075-4701/15/12/1346)

**Operating levers and context.** Forecast on planned billet size, rebar diameter, scheduled passes, speed, slitting and planned crop lengths. Steel grade, existing defects and groove wear influence feasible choices. Final productive yield, actual cut weights, final reject codes, measured drive load and actual run duration are downstream. Planned vs measured billet temperature and billet residence time must be independently logged.

## Scrap yard reception

```text
Supplier declaration, incoming vehicle/load and entry weighbridge
    ↓ unloading and independent inspection
Accepted ferrous scrap, soil, moisture, other debris and rejected loads
    ↓ separately scheduled handling batch, where applicable
Magnetic crane / shear / baler → sorted stock and yard feeder electricity
```

**Waste** currently sums recorded soil, water and other deductions in kg for one incoming delivery. The label could represent weighed contaminants, sampling-based estimates or commercial deductions. Require an inspection-method flag and keep rejected metallic mass and contractual deductions separate. Gross weight can be known at entry. Vehicle tare may be measured on exit. The planned denominator requires verification of whether the recorded entry value is laden vehicle mass, payload plus a known tare correction, or a later net commercial weight. A delivered `Weight` field is only conditionally usable until the depositor confirms its provenance. [Plant A](https://zenodo.org/records/17630721) · [Plant B](https://zenodo.org/records/17632122) · [Plant C](https://zenodo.org/records/17633305)

**Energy** uses yard substation active kWh for magnetic cranes, hydraulic shears and balers per reception or processing lot. Diesel loaders and the EAF transformer are excluded. Confirm which assets exist. Shredding and conveyors are outside the listed boundary unless a later review revises it. Reconcile feeder scope and equipment/batch overlap. When a facility lacks event meters, report a work-cycle estimate with assumptions separately from measured energy. Hoist mass and travel height support a mechanical-work proxy. Travel, idling, drive efficiency and possible regeneration shape electrical consumption. [Overhead crane energy study](https://www.mdpi.com/1996-1073/18/24/6550)

**Operating levers and context.** Yard assignment, planned routing and equipment dispatch can be controllable if already decided at the cutoff. Supplier, weather exposure and incoming grade are context. Prefer the supplier-declared grade known at entry. Final regrade, moisture deduction, exit time and exit tare are outcomes relative to a pre-unload prediction. For any supplier history, aggregate only records available strictly before the current prediction and test temporal and supplier dependence.

## Priority evidence to collect

| Task | Critical unresolved measurement | Candidate additions | First action |
| --- | --- | --- | --- |
| EAF Waste | Net Fe loss accounting, hot heel, contaminant treatment and skull credits | Grade-resolved charge, an opening heel estimate and independent Fe assays | Reconcile matched heat input/output ledgers with metallurgy and QA |
| EAF Energy | Dedicated EAF plus extraction meters and heat interval rules | Frozen power-on plan, initial charge temperature and charge mix | Request meter tags and synchronized per-heat rows with plan timestamps |
| Rebar Waste | Scale method, reheating inclusion and recoverable vs unrecoverable categories | Billet geometry, trim plan and pre-heat inspection | Audit representative lots across four separately weighed waste streams |
| Rebar Energy | Stand, reheating auxiliary and cooling-pump scope and allocations | Pass/reduction schedule, route and reliable pre-event billet temperature | Obtain feeder map and lot-aligned meter totals |
| Scrap Waste | Weighbridge sequence and physical vs commercial deduction methods | Known pre-entry tare, lagged supplier history and antecedent weather | Confirm Plant A/C metadata and independently record a local weighbridge pilot |
| Scrap Energy | Batch definition and substation feeder attribution | Motion, lift height and equipment dispatch plan | Map actual operations to a meter and check single-batch attribution |
