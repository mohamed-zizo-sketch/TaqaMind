"""Generate and execute all five research notebooks with a fresh Jupyter kernel."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import sys
import nbformat as nbf
from nbclient import NotebookClient
from jupyter_client import KernelManager
from jupyter_client.kernelspec import KernelSpecManager

ROOT=Path(__file__).resolve().parents[1]
NOTEBOOKS=ROOT/"Notebooks"
M=nbf.v4.new_markdown_cell
C=nbf.v4.new_code_cell
start=C("""from pathlib import Path
import sys
import json
import pandas as pd
from IPython.display import display, Image
root = Path.cwd() if (Path.cwd() / 'Scripts').is_dir() else Path.cwd().parent
assert (root / 'Scripts' / 'alchimia_analysis.py').is_file()
sys.path.insert(0, str(root / 'Scripts'))
from alchimia_analysis import load_plant, PROXY, RATIO, COMPONENTS, q, correlations, verify_a
results = root / 'Results'
receipt = verify_a()
print(receipt['archive_sha256'], receipt['manifest_files_verified'], 'manifested files verified')""")
notebooks={
"01_Scrap_Waste_Data_Quality_and_Distributions": [
M("# Scrap Waste data quality and distributions\nLoad only the three accepted publisher exports. The component sum is a proxy over recorded kg, with no validated equivalence to physical contamination. The positive-weight ratio has an unconfirmed denominator."),
start,
M("## Source-grain checks\nRead original rows without deletion and inspect field availability and duplicate counts independently."),
C("""quality = pd.read_csv(results / 'Quality.csv')
profiles = pd.read_json(results / 'Plant_Profiles.json')
display(profiles[['plant','rows','unique_ids','exact_duplicate_rows','nonpositive_Weight','zero_pct']])
display(quality.pivot(index='field',columns='plant',values='missing').fillna('field absent'))"""),
M("## Component and feature distributions\nCalculate robust quantiles directly from preserved source rows. Keep all zeros, and restrict the ratio to positive reported Weight."),
C("""for plant in 'ABC':
    raw, df = load_plant(plant)
    cols = ['Weight',*COMPONENTS,PROXY,RATIO]
    stats = pd.DataFrame({k:q(df[k]) for k in cols}).T
    print(plant)
    display(stats[['n_valid','zero_n','p25','p50','p90','max']].round(3))
display(Image(filename=str(root / 'Figures' / 'Components_Boxplots.png')))"""),
M("## Interpretation\nHeaping and zeros can reflect the recording protocol. Tare, grade timing and outcome availability are unresolved. No outlier exclusions were applied to the primary results.")
],
"02_Scrap_Waste_Relationships_and_Leakage":[
M("# Scrap Waste conditional relationships and observation grain\nCorrelations are descriptive and each plant/mode is kept separate. Plant A has no mode field. Supplier and grade codes are plant-local."),
start,
M("## Pearson and tied-rank Spearman\nRecalculate directly for each available transport context and inspect source support."),
C("""rows = []
for plant in 'ABC':
    _, df = load_plant(plant)
    groups = [('All source rows',df)] + list(df.groupby('Transport')) if 'Transport' in df else [('Mode unavailable',df)]
    for mode, group in groups:
        rows.append((plant,mode,*correlations(group)))
display(pd.DataFrame(rows,columns=['Plant','Scope','n','Pearson','Spearman']).round(4))
display(Image(filename=str(root / 'Figures' / 'Weight_by_Transport.png')))"""),
M("## Group composition and repeated IDs\nRetain multiplicity, examine category support, and compare positive magnitude with zero prevalence."),
C("""g = pd.read_csv(results / 'Group_Statistics.csv')
cols=['plant','grouping','level','n','zero_pct','median_positive_kg']
display(g[g.grouping.eq('Supplier × ScrapType')].groupby('plant').head(2)[cols])
display(g[g.grouping.eq('Month')].groupby('plant').head(2)[cols])
display(pd.read_csv(results / 'Plant_B_Representative_Groups.csv'))
display(pd.read_csv(results / 'Common_Weight_Window.csv')[['plant','scope','n','pearson','spearman']].round(4))"""),
M("## Forecast cutoff and limits\nFreeze inputs at verified entry after available weighing and before unloading or inspection. ExitDate, Difference and contaminants are excluded. No supplier-history feature can be materialized because there is no verified outcome-published timestamp. Strictly prior available outcomes, approved as-of versions and same-entity exclusion are essential. The B pooled Pearson is transport-sensitive and C Rail car differs in sign from the pooled plant estimate. These do not establish cross-plant transfer.")
],
"03_EAF_Auxiliary_Grain_and_Energy_Boundaries":[
M("# EAF Waste and Energy: auxiliary grain and endpoint coverage\nThe report below was computed from preserved DEPI source files using the separate in-place audit. The notebook consumes released aggregate evidence only. Neither a paired net-Fe-loss target nor transformer-plus-dedusting active energy is available in the inspected mirror."),
start,
C("""aux = json.loads((results / 'DEPI_and_UCI_Auxiliary.json').read_text(encoding='utf-8'))
display(pd.DataFrame(aux['arc_table_profile'])[['file','rows','columns','duplicate_rows']])
display(pd.Series(aux['arc_grain'],name='Audited values').to_frame())
display(pd.DataFrame(aux['depi_files'])[['dataset','relative_depi_raw','bytes','verification']])"""),
M("## Observable and unavailable fields\nThe source permits key multiplicity and table-coverage checks. Measurement units, heat-to-meter allocation, released frozen recipes and closing iron inventory are unavailable. Arc and temperature would multiply on a direct key join. No fabricated target distributions, correlation analysis or kWh conversion is carried out. Actual process traces would also leak if substituted for the precharge plan. Literature trace IDs B01–B03 and B19 anchor the scientific alternatives.")
],
"04_Rebar_Auxiliary_Facility_Energy_and_Target_Gaps":[
M("# Rebar Waste and Energy: auxiliary facility evidence\nThe licensed UCI dataset is evaluated to demonstrate unit and boundary mismatch. It is facility interval data. Rebar lot-level crop, scale, rejects and assigned drive/auxiliary/pump energy remain unavailable."),
start,
C("""from zipfile import ZipFile
a = root.parent/'IR-R-A'/'Iron_Manufacturing_Data_Research'/'06_Datasets_Raw'
source = a/'UCI-851'/'steel+industry+energy+consumption.zip'
with ZipFile(source) as z:
    csv = next(name for name in z.namelist() if name.endswith('.csv'))
    data = pd.read_csv(z.open(csv))
print(len(data), 'interval rows;', data.duplicated().sum(), 'exact duplicates')
display(pd.DataFrame({'missing':data.isna().sum(),'distinct':data.nunique()}))
display(data.Usage_kWh.quantile([0,.25,.5,.75,.9,1]).rename('Facility interval kWh').to_frame())"""),
M("## Interpretation and cutoff\nA facility distribution does not reveal the distribution of rebar campaign energy. Figure-free inspection avoids suggesting a fabricated process-level effect. Contemporaneous load measurements and derived label-correlated fields have no verified forecasting availability. Stage-specific planned variables and event-level meters are required. See B04–B06 and B20 for laboratory and analogous industrial sources.")
],
"05_Scrap_Yard_Energy_Feeder_Coverage":[
M("# Scrap Yard Energy: inspection schema contrasted with electrical requirements\nALCHIMIA measures reported receiving attributes. The processing-lot contract needs feeder meters and load allocation across cranes, shears and balers. This coverage check demonstrates missing independent signals directly in source schemas."),
start,
C("""fields = ['ID','Weight','Transport','EntryDate','energy_kwh','equipment_id','batch_id','meter_timestamp']
rows=[]
for plant in 'ABC':
    raw, _ = load_plant(plant)
    rows.append({'Plant':plant,'rows':len(raw),**{field:field in raw for field in fields}})
display(pd.DataFrame(rows))
print('Recorded weight can support descriptive logistics analysis; the target energy column is unavailable.')"""),
M("## Leakage and measurement limits\nBefore handling, obtain a frozen equipment/task plan and comparable load basis. Later energy needs active kWh by asset with synchronized batch boundaries and an allocation audit. General lifting work and analogous logistics-crane experiments (B07 and B17) motivate variables but do not validate effects in a scrap yard.")
],
}
def main():
    NOTEBOOKS.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="taqamind-ir-b-kernel-") as tmp:
        kernel_dir=Path(tmp)/"ir-b"
        kernel_dir.mkdir()
        spec={"argv":[sys.executable,"-m","ipykernel_launcher","-f","{connection_file}"],
              "display_name":"Python 3","language":"python"}
        (kernel_dir/"kernel.json").write_text(json.dumps(spec),encoding="utf-8")
        ksm=KernelSpecManager(kernel_dirs=[tmp])
        for name,cells in notebooks.items():
            notebook=nbf.v4.new_notebook(cells=cells,metadata={"kernelspec":{"display_name":"Python 3","language":"python","name":"python3"},
                                                    "language_info":{"name":"python"}})
            km=KernelManager(kernel_name="ir-b",kernel_spec_manager=ksm)
            client=NotebookClient(notebook,km=km,timeout=150,resources={"metadata":{"path":str(NOTEBOOKS)}})
            executed=client.execute()
            nbf.validate(executed)
            code=[c for c in executed.cells if c.cell_type=="code"]
            assert [c.execution_count for c in code]==list(range(1,len(code)+1))
            assert all(c.outputs and all(o.output_type!="error" for o in c.outputs) for c in code)
            nbf.write(executed,NOTEBOOKS/f"{name}.ipynb")
            print(f"{name}: {len(code)} executed cells")

if __name__=="__main__":
    main()
