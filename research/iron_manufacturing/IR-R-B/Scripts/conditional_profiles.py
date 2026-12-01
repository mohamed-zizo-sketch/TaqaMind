"""Describe comparison windows and within-grade/site patterns without fitting models."""
import pandas as pd
from alchimia_analysis import load_plant, summary, PROXY, RESULTS

def main():
    rows=[]; contrasts=[]; pairs=[]
    for p in "ABC":
        raw, df=load_plant(p)
        positive=df.Weight.gt(0)
        g=[("Reported mode unavailable",df)] if "Transport" not in df else list(df.groupby("Transport"))
        for mode, group in g:
            selected=group[group.Weight.gt(15000)&group.Weight.le(35000)]
            rows.append({"plant":p,"scope":mode,"weight_range":"(15000,35000] kg","eligible_from_n":len(group),**summary(selected)})
            subset=group[group.Weight.gt(0)].copy()
            if len(subset)==0:
                continue
            for strat in ["ScrapType","Supplier"]:
                units=subset[[strat,"Weight",PROXY]].dropna()
                levels=units.groupby(strat)
                centered=units[["Weight",PROXY]]-levels[["Weight",PROXY]].transform("mean")
                eligible=levels.Weight.transform("size").gt(1)
                centered=centered.loc[eligible]
                corr=centered.corr().iloc[0,1] if len(centered)>=3 else float("nan")
                pairs.append({"plant":p,"scope":mode,"condition":strat,
                              "n_inside_groups_with_repeats":len(centered),"levels":levels.ngroups,"within_centered_pearson":corr})
        largest_type=df.ScrapType.value_counts().index[0]
        same_grade=df[df.ScrapType.eq(largest_type)]
        for supplier in same_grade.Supplier.value_counts().head(3).index:
            gp=same_grade[same_grade.Supplier.eq(supplier)]
            contrasts.append({"plant":p,"grade":largest_type,"supplier":supplier,
                              "grade_rows":len(same_grade),**summary(gp)})
    pd.DataFrame(rows).to_csv(RESULTS/"Common_Weight_Window.csv",index=False)
    pd.DataFrame(contrasts).to_csv(RESULTS/"Largest_Grade_Supplier_Contrasts.csv",index=False)
    pd.DataFrame(pairs).to_csv(RESULTS/"Within_Group_Weight_Associations.csv",index=False)

if __name__=="__main__":
    main()
