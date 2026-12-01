"""Generate review notes from observed results and audited evidence."""
import json
import re
import pandas as pd
from alchimia_analysis import ROOT,RESULTS,PROXY,load_plant

def table(headers, rows):
    def cell(x):
        if pd.isna(x): return "—"
        if isinstance(x,float): return f"{x:,.3f}"
        if isinstance(x,int): return f"{x:,}"
        return str(x).replace("|"," · ")
    return "| "+" | ".join(headers)+" |\n| "+" | ".join(["---"]*len(headers))+" |\n"+"\n".join(
           "| "+" | ".join(cell(x) for x in row)+" |" for row in rows)

def read(name):
    return pd.read_csv(RESULTS/f"{name}.csv")

def save(name,body):
    (ROOT/"Reports"/name).write_text(re.sub(r"^ {4}", "", body, flags=re.M).strip()+"\n",encoding="utf-8")

def main():
    profile=pd.read_json(RESULTS/"Plant_Profiles.json")
    grp=read("Group_Statistics")
    assoc=read("Weight_Associations")
    dist=read("Distributions")
    dup=read("Plant_B_Repeated_ID_Groups")
    examples=read("Plant_B_Representative_Groups")
    sens=read("Sensitivity")
    digits=read("Digit_Preference")
    patterns=read("Component_Patterns")
    braw,_=load_plant("B")
    all_rows=list(profile[["plant","rows","unique_ids","supplier_count","scrap_types","exact_duplicate_rows",
                            "repeated_ID_excess","nonpositive_Weight","zero_n","zero_pct","first","last"]].itertuples(index=False,name=None))
    by_mode=grp[grp.grouping.eq("Transport")]
    by_mode_display=list(by_mode[["plant","level","n","zero_pct","median_weight_kg","median_proxy_kg","median_positive_kg","pearson","spearman"]].itertuples(index=False,name=None))
    all_m=dist[dist.scope.isin(["All reported modes","Mode unavailable"])]
    mr=list(all_m[["plant","field","n_valid","zero_n","min","p50","p90","p99","max","positive_p50"]].itertuples(index=False,name=None))
    dg=digits[digits.scope.isin(["All reported modes","Mode unavailable"])].copy()
    dg["multiple_10_pct"]=dg.multiple_10_positive_n/dg.positive_n*100
    digr=list(dg[["plant","field","positive_n","integer_positive_n","multiple_10_pct"]].itertuples(index=False,name=None))
    ss=list(sens[["plant","scenario","source_n","rows_removed","n","median_proxy_kg","p90_proxy_kg","pearson","spearman"]].itertuples(index=False,name=None))
    common=assoc[assoc.field.eq(PROXY)&assoc.subset.eq("All source weights")]
    pearson=list(common[["plant","scope","n","pearson","spearman"]].itertuples(index=False,name=None))
    group_counts=[(p,k,len(g),int((g.n<20).sum()),int(g.n.max())) for (p,k),g in grp.groupby(["plant","grouping"])]
    summary_groups=table(["Plant","Group definition","Levels","Levels with n < 20","Largest group n"],group_counts)
    save("IR_ALCHIMIA_Deep_EDA_Report.md",f"""
    # ALCHIMIA deep descriptive analysis
    
    The verified A/B/C CSVs contain {int(profile.rows.sum()):,} records. The plants were profiled independently. All original rows remain in the primary summaries. Recorded component sum is a research proxy. The ratio is component sum divided by positive reported Weight, whose mass basis is unverified. Unit and measurement limitations for the source fields are in the target semantics report.
    
    ## Coverage and quality
    
    {table(["Plant","Rows","Distinct IDs","Suppliers","Grades","Exact duplicates","Repeat excess","Nonpositive Weight","Zero proxy","Zero %","First source timestamp","Last source timestamp"],all_rows)}
    
    A and C use the recorded entry timestamp. B uses exit dates for lifecycle description only. All date values parsed without errors in the selected source fields. Field-level missingness and cardinalities are in [Quality.csv](../Results/Quality.csv). Transport is absent in A, Warehouse is absent in C and EntryDate is absent in B. Absence of a field is different from missing cells within a provided field. No negative components or component sums exceeding observed Weight were found in the source values. This is a numeric screen, with no inference about weighing validity.
    
    ## Target and feature distributions
    
    {table(["Plant","Field","Eligible n","Zeros","Min","Median","P90","P99","Max","Positive median"],mr)}
    
    The recorded proxy and numerical component fields are kg. The ratio rows are percentages over positive reported Weight only. See the reusable [distribution table](../Results/Distributions.csv) for the complete quantiles and mode scope. The [joint pattern table](../Results/Component_Patterns.csv) uses three bit positions ordered Soil, Water, Other. The all-zero group is 000, and a 1 records a strictly positive component. Positive tails and repeated zeros may reflect inspection, rounding, mode or actual material. [Component boxplots](../Figures/Components_Boxplots.png)
    
    {table(["Plant","Mode","Rows","Zero proxy %","Median Weight kg","Median proxy kg","Median positive proxy kg","Pearson","Spearman"],by_mode_display)}
    
    ## Digit preference
    
    {table(["Plant","Field","Positive n","Positive integer n","Positive multiples of 10 %"],digr)}
    
    The [digit diagnostics](../Results/Digit_Preference.csv) additionally count terminal digits and multiples of 5 and 100 on the stated domains. Heaping can arise from device precision, inspection estimates, quantity steps or reporting transformation. It cannot identify the instrument or the nondetection rule.
    
    ## Sensitivity and exclusions
    
    {table(["Plant","Sensitivity scenario","Source n","Affected rows","Kept n","Median proxy kg","P90 kg","Pearson","Spearman"],ss)}
    
    The Weight > 0 rule defines the valid arithmetic denominator only. Drop-later-exact-copy and unique-ID-only results test sensitivity to uncertain source behaviors and are not recommended cleaning. The positive-proxy screen changes the estimand to observed positive records. A source repeat may be legitimate. Extreme values remain in the primary analysis and are inspected in their mode context. No numerical ceiling was imposed. [Sensitivity definitions and counts](../Results/Sensitivity.csv)
    """)
    pattern_counts=dup.varying_fields.fillna("none").value_counts()
    pv=table(["Varying-field pattern","Repeated ID groups"],list(pattern_counts.head(12).items()))
    examples_rows=list(examples[["ID","rows","exact_dup_excess","varying_fields","constant_fields","modes","min_Weight","max_Weight","min_proxy","max_proxy"]].itertuples(index=False,name=None))
    variation=read("Plant_B_Varying_Fields")
    calculated=[]
    for name, g in braw.groupby("Transport"):
        calculated.append((name,len(g),int(g.ID.nunique()),int(g.duplicated().sum()),int(g.Weight.le(0).sum())))
    save("IR_ALCHIMIA_Grouping_and_Duplicate_Assessment.md",f"""
    # ALCHIMIA grouping and duplicate assessment
    
    Plant B has 15,029 rows and 13,788 distinct IDs. Its 1,241 excess rows belong to {len(dup):,} repeated-ID groups containing {int(dup.rows.sum()):,} rows. There are {int(dup.distinct_full_rows.eq(1).sum()):,} repeated groups with a single unique full row and {int(dup.distinct_full_rows.gt(1).sum()):,} with varying rows. The full-file exact duplicate excess is 91. Report row and ID counts, while keeping the effective number of independent observations **UNKNOWN**. Identical copies could be accidental repeats or legitimate indistinguishable exports. Distinct repeated rows may represent material lines, weighing stages, inspection revisions or settlement splits. Constant supplier, mode and exit date support a common arrival hypothesis but cannot resolve line semantics.
    
    {table(["Mode","Source rows","Distinct IDs","Exact duplicate excess","Nonpositive Weight"],calculated)}
    
    No repeated group spans transport modes in the audited extract. Across repeated groups, the recorded Transport, ExitDate, Warehouse and Supplier stay constant. Variables with observed changes and their support are below. This statement concerns repeated-ID groups, rather than variation across the plant.
    
    {table(list(variation.columns),list(variation.itertuples(index=False,name=None)))}
    
    {pv}
    
    ## Representative records
    
    {table(["Source ID","Rows","Exact duplicate excess","Varies","Stays constant","Mode","Min Weight","Max Weight","Min proxy","Max proxy"],examples_rows)}
    
    Source IDs are public, coded identifiers. The examples represent exact equality, grade-only variation and grade/weight/component variation. The underlying group file documents all counted fields. Do not aggregate distinct rows without a verified line identity and conservation rule. Keep a future operation's line/grain and edit provenance explicit. A and C have unique IDs as delivered but independence is still a scientific design question. B Boat, B Truck, C Rail car and C Truck remain separate contexts, with no explicit mode for A.
    """)
    save("IR_Scientific_Feature_Relationship_Assessment.md",f"""
    # Scientific feature relationship assessment
    
    ## Reported Weight and recorded components
    
    {table(["Plant","Scope","Paired rows","Pearson","Spearman"],pearson)}
    
    B's pooled Pearson is high despite a near-zero negative Spearman. In B trucks the Pearson is materially lower and in C trucks it falls to a similar magnitude. C's Rail car Pearson and Spearman are negative even though its overall estimates are positive. B Boat remains positively associated within mode, but has only 77 records with both positive Weight and positive component sum and a different mass range. Results mix zero prevalence, magnitude, lateral group composition and tail leverage. B Truck and C Truck have similar unadjusted Pearson but limited rank association, unknown mass semantics and different time periods. That is insufficient for transfer. A has no recorded mode. [Scatterplots by plant and transport](../Figures/Weight_by_Transport.png) · [Correlation and weight-stratum tables](../Results/Weight_Associations.csv)
    
    Group-specific correlations are computed only when paired observations vary and at least three paired rows exist. Spearman uses average ranks for ties. The [group table](../Results/Group_Statistics.csv) provides support, zero share, median, interquartile range, P90, positive median and both correlations. Weight bands are fixed descriptive bands in kg, not engineering bounds. They expose range and mix differences at overlapping support. Very small or low-variation groups carry little inferential support. No supplier or grade codes were numerically ranked.
    
    ## Categorical, timing and measurement considerations
    
    | Candidate | Expected mechanism and observed analysis | Cutoff and site limitation |
    | --- | --- | --- |
    | Supplier | Storage, sorting or commercial coding can shift recorded contaminant composition. Within-plant Supplier and Supplier × ScrapType group rows separate zero prevalence from positive magnitude. | Supplier may be known by entry but verified historical quality is unavailable. Different supplier mix, coding and inspections confound cross-site comparisons. |
    | ScrapType | Material type and handling influence impurity burden. Compare types within supplier and supplier strata within type. | Verify initial declaration versus final regrade. Codes cannot be aligned across plants. |
    | Transport | Different load size, handling and inspection policies affect both the weight range and component reporting. Observed transport stratification changes the association. | B and C share a Truck label only. Boat and Rail car stay distinct. Do not assume A mode. Verify timestamp and mode-specific observation grain. |
    | Warehouse | Planned routing can encode material stream or inspection policy. A/B distributions and counts describe patterns; C has no Warehouse. | Final assignment may depend on inspection. A/B assignments need audited as-of versions. |
    | Entry time | Seasonal/shift exposures may alter water and intake mix. A/C month/hour summaries describe the recorded clock; B month uses exit date solely for diagnostic coverage. | Site timezone and administrative vs event clock UNKNOWN. Do not interpret recorded hour as plant shift without confirmation. |
    | Historical supplier quality | Prior material and process history is plausible context. No eligible historical feature is constructed because outcome availability times are absent. | Require prior event and first availability strictly before cutoff, newest already approved version, stable plant-local entities and no current/related delivery rows. |
    
    A's recorded entry-month Pearson varies from 0.045 to 0.093. C's ranges from 0.400 to 0.505 on all modes. Those are descriptive, not stability estimates adjusted for mix. B has two November rows and 22 December rows, so the late months have limited support. B's period is 2022, C covers the first half of 2024 and A covers July through September 2024. Cross-plant differences cannot be separated from calendar, procurement and potential inspection differences here.
    
    ## Group support
    
    {summary_groups}
    
    The n < 20 column is an evidence-reading flag, not an exclusion or universal adequacy requirement. Future analyses should use clearly defined groups, receipt grain, temporal availability and verified measurement methods. Conditional profiles are exploratory associations and do not establish interventions, model ranking or predictive validity.
    """)
    aux=json.loads((RESULTS/"DEPI_and_UCI_Auxiliary.json").read_text(encoding="utf-8"))
    g=aux["arc_grain"]
    save("IR_DEPI_Auxiliary_Evidence_Assessment.md",f"""
    # DEPI and facility electricity auxiliary evidence
    
    Nine DEPI originals were compared in place against the hashes in Checkpoint A. The seven linked mirror CSVs still lack an authoritative producer license, verified units, point lists and event mapping. Arc and temperature files contain multiple rows per heat key. Their keys overlap for {g["overlapping_heat_ids"]:,} IDs and an inner join on the key alone would produce {g["potential_many_to_many_rows_no_join_performed"]:,} pairings. This count comes from key-count multiplication. A materialized join was unnecessary. The seven-table union contains {g["keys_union"]:,} keys and the all-table intersection contains {g["keys_intersection_all_tables"]:,}. Active/reactive values and elapsed arc intervals lack sufficient metering semantics for measured kWh. Frozen precharge plans, charge/tap/heel consumption streams and combined transformer/dedusting events are missing.
    
    The blending archive contains materials parameters, scenarios, a source registry and chemistry samples at a different grain. Its CC BY 4.0 record does not certify every separately referenced third-party source. The flexibility archive identifies synthetic scenarios and computational outputs. Its package states CC BY 4.0 for identified data and documentation and MIT for source code. Use those artifacts as engineering context only. The legacy calibrated CSV mixes measured, assumed and derived fields, so it provides no independent industrial measured target. [Blending publisher record](https://zenodo.org/records/22162000) · [Flexibility publisher record](https://zenodo.org/records/21447633)
    
    UCI has 35,040 facility electricity intervals. It supplies no rebar campaign, EAF heat or scrap-operations feeder attribution. Same-interval derived values are not proven forecast-time fields. [UCI original record](https://archive.ics.uci.edu/dataset/851/steel+industry+energy+consumption)
    
    Future use requires an original provider and license, field-level units and measurement origin, immutable observation keys and clocks, meter circuits and inclusion boundaries, allocation rules and posted-time lineage. External DEPI originals have not been copied into this evidence package.
    """)
    
if __name__ == "__main__":
    main()
