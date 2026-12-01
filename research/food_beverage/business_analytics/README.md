# Food & Beverage Business Analytics — Curated Research Publication

Portable research-only publication directory (`research/food_beverage/business_analytics/`).

## Requirements

- Python `>= 3.11`
- `openpyxl` (`pip install openpyxl`)

## Portable Reproduction (Linux / macOS)

Run from the root of `research/food_beverage/business_analytics/`:

```bash
python reference/verify_ba_final_assurance.py \
  --bindings-csv data/FB_BA_Final_Math_Symbol_Binding_Matrix_F.csv \
  --derived-csv data/FB_BA_Derived_Quantity_Register_Final.csv \
  --external-csv data/FB_BA_External_Prerequisite_Register_F.csv \
  --owner-xlsx data/FB_BA_Final_Unresolved_Owner_Decision_Register.xlsx \
  --b1-catalog dependencies/FB_BA_Formal_Scalar_Metric_Catalog_B1.xlsx \
  --d-entities dependencies/FB_BA_Business_Entity_Catalog_D.xlsx \
  --d-fields dependencies/FB_BA_Industrial_Field_Dictionary_D.xlsx \
  --out-dir ./_verify_out
```

## Windows PowerShell Invocation

```powershell
python reference/verify_ba_final_assurance.py --bindings-csv data/FB_BA_Final_Math_Symbol_Binding_Matrix_F.csv --derived-csv data/FB_BA_Derived_Quantity_Register_Final.csv --external-csv data/FB_BA_External_Prerequisite_Register_F.csv --owner-xlsx data/FB_BA_Final_Unresolved_Owner_Decision_Register.xlsx --b1-catalog dependencies/FB_BA_Formal_Scalar_Metric_Catalog_B1.xlsx --d-entities dependencies/FB_BA_Business_Entity_Catalog_D.xlsx --d-fields dependencies/FB_BA_Industrial_Field_Dictionary_D.xlsx --out-dir ./_verify_out
```
