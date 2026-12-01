"""Write an aggregate-only descriptive chart and additional ALCHIMIA quality checks."""
import argparse
import json
from pathlib import Path

import pandas as pd

parser = argparse.ArgumentParser()
parser.add_argument("raw", type=Path)
parser.add_argument("output", type=Path)
args = parser.parse_args()
rows = []
for plant in ("A", "B", "C"):
    path = args.raw / f"ALCHIMIA-{plant}" / f"scrap_{plant}.csv"
    data = pd.read_csv(path)
    for label, subset in [("All modes", data), *list(data.groupby("Transport"))] if "Transport" in data else [("All modes", data)]:
        recorded = subset[["Soil", "Water", "Other"]].sum(axis=1, min_count=3)
        rows.append({
            "plant":plant, "scope":label, "rows":len(subset), "complete_component_rows":int(recorded.notna().sum()),
            "zero_recorded_components":int(recorded.eq(0).sum()), "zero_share_pct":round(recorded.eq(0).mean()*100, 2),
            "repeated_id_excess_rows":int(len(subset)-subset["ID"].nunique()),
            "median_reported_weight_kg":float(subset["Weight"].median()),
        })
(args.output / "ALCHIMIA_Mode_Diagnostics.json").write_text(json.dumps(rows, indent=2)+"\n",encoding="utf-8")
elements = [
    '<svg xmlns="http://www.w3.org/2000/svg" width="750" height="310" role="img" aria-labelledby="title desc">',
    '<title id="title">Loads with zero recorded contaminant components by plant</title>',
    '<desc id="desc">Percentage with soil plus water plus other equal to zero among source records. Recording methods and transport mixes differ by plant.</desc>',
    '<rect width="750" height="310" fill="#f8fafb"/>',
    '<g font-family="Arial,sans-serif" fill="#233b50">',
    '<text x="25" y="40" font-size="22" font-weight="bold">Loads with zero recorded contaminant components</text>',
    '<text x="25" y="67" font-size="13">ALCHIMIA source rows across all recorded modes</text>',
]
for tick in range(0,31,5):
    x = 124 + tick*17
    elements += [f'<line x1="{x}" y1="91" x2="{x}" y2="229" stroke="#e0e8ed"/>',f'<text x="{x}" y="249" text-anchor="middle" font-size="12">{tick}%</text>']
for i,row in enumerate(r for r in rows if r["scope"] == "All modes"):
    y = 100+i*45
    width = row["zero_share_pct"]*17
    elements += [f'<text x="25" y="{y+20}" font-size="14">Plant {row["plant"]}</text>',
                 f'<rect x="124" y="{y}" width="{width:.1f}" height="28" fill="#336b87"/>',
                 f'<text x="{width+132:.1f}" y="{y+20}" font-size="13">{row["zero_share_pct"]:.2f}%</text>']
elements += ['<text x="25" y="283" font-size="12">Recorded zeros depend on inspection, recording and transport mix.</text>', '</g></svg>']
(args.output / "ALCHIMIA_Recorded_Zero_Contaminants.svg").write_text("\n".join(elements)+"\n", encoding="utf-8")
