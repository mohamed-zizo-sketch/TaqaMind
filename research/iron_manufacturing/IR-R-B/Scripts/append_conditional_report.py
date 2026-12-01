"""Append measured conditional comparisons to the relationship report."""
import pandas as pd
from alchimia_analysis import ROOT

def main():
    from make_reports import table, main as generate_reports
    generate_reports()
    results=ROOT/"Results"
    common=pd.read_csv(results/"Common_Weight_Window.csv")
    inside=pd.read_csv(results/"Within_Group_Weight_Associations.csv")
    grade=pd.read_csv(results/"Largest_Grade_Supplier_Contrasts.csv")
    path=ROOT/"Reports"/"IR_Scientific_Feature_Relationship_Assessment.md"
    common_view=common[["plant","scope","eligible_from_n","n","zero_pct","median_proxy_kg","pearson","spearman"]]
    inside_view=inside[["plant","scope","condition","n_inside_groups_with_repeats","levels","within_centered_pearson"]]
    grade_view=grade[["plant","grade","supplier","grade_rows","n","unique_ids","zero_pct","median_proxy_kg","p90_proxy_kg"]]
    sections=[
        "## Comparisons within common support",
        "The selected descriptive window (15,000, 35,000] kg is used to compare overlapping reported Weight without treating the band as a validity rule. Truck associations in B and C become negative inside the band. Boats have only one record in the window and rail shows a much smaller, composition-sensitive subset. Site, time and label semantics remain unresolved.",
        table(list(common_view.columns),list(common_view.itertuples(index=False,name=None))),
        "## Within-group association",
        "Subtract the corresponding plant-mode-grade or plant-mode-supplier means separately from positive-weight observations, then correlate the residual quantities within that mode. Groups with one observation provide no within-level deviations and are omitted. This is not simultaneous adjustment for grade and supplier or a fitted model. The high boat correlation persists after either centering, while the C rail sign varies by the grouping choice. These are descriptive changes under different conditioning rules.",
        table(list(inside_view.columns),list(inside_view.itertuples(index=False,name=None))),
        "## Supplier variation within the largest recorded grade",
        "The table compares the three suppliers with the most rows in each plant's largest grade. Supplier contrasts remain after holding the recorded grade constant, but weight, mode, repeated IDs and processes can still differ. C's ST17 has a median of 300 kg for SP350 and 850 kg for SP379. These codes and medians apply to each local data extract only.",
        table(list(grade_view.columns),list(grade_view.itertuples(index=False,name=None))),
    ]
    path.write_text(path.read_text(encoding="utf-8")+"\n"+"\n\n".join(sections)+"\n",encoding="utf-8")

if __name__=="__main__":
    main()
