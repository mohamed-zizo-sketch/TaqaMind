"""Build and execute two acquisition evidence notebooks in fresh Jupyter kernels."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys

import nbformat as nbf
from nbclient import NotebookClient
from jupyter_client import KernelManager
from jupyter_client.kernelspec import KernelSpecManager

ROOT=Path(__file__).resolve().parents[1]
M,C=nbf.v4.new_markdown_cell,nbf.v4.new_code_cell
def bootstrap():
    return C("""from pathlib import Path
import csv, json, sys
from collections import Counter
from IPython.display import Markdown, display
root = Path.cwd() if (Path.cwd()/'Scripts').is_dir() else Path.cwd().parent
sys.path.insert(0,str(root/'Scripts'))
from verify_prior import verify
prior = verify()
print({key:value['verified_manifest_entries'] for key,value in prior.items() if key.startswith('checkpoint_')})
def load_csv(path):
    with path.open(encoding='utf-8',newline='') as stream:
        return list(csv.DictReader(stream))
def show(headers, rows):
    body = ['| ' + ' | '.join(headers) + ' |', '| ' + ' | '.join(['---']*len(headers)) + ' |']
    body += ['| ' + ' | '.join(str(x).replace('|',' / ') for x in row) + ' |' for row in rows]
    display(Markdown('\\n'.join(body)))""")
books={
"11_Measurement_Coverage_and_Acquisition_Gaps":[
M("# Measurement coverage and targeted gaps\nRecheck accepted evidence and show why existing public schemas do not prove eligible factory labels. Computations consume the prior acceptance records. No factory records are generated."),
bootstrap(),
C("""plants = json.loads((root.parent/'IR-R-B'/'Results'/'Plant_Profiles.json').read_text(encoding='utf-8'))
cols = ['Weight','EntryDate','ExitDate','Transport','Warehouse','Soil','Water','Other']
show(['Plant','Rows',*cols], [[p['plant'],p['rows'], *['present' if c in p['columns'] else 'absent' for c in cols]] for p in plants])"""),
M("The fields above are lexical coverage. They do not verify Weight availability, measurement type, component disjointness or approved release. A missing EntryDate cannot be replaced with ExitDate for entry-time research."),
C("""leads = load_csv(root/'Provenance'/'IR_Targeted_Data_Acquisition_Leads.csv')
counts=Counter(t for row in leads for t in row['Tasks'].split())
show(['Task code','Lead records','New matched physical labels'], [[t,n,0] for t,n in sorted(counts.items())])
print('Zero in the last column is an acquisition count, not an observed factory outcome.')"""),
M("Priority is scope and instrumentation documentation, then a separately approved extract. Author-request documents do not establish usable meter boundaries or permission.")
],
"12_Training_Schema_and_Feature_Availability":[
M("# Six-task training schemas and feature availability\nAudit the machine-readable dictionary assembled from the pinned contract snapshot and task-specific proposed measurement requirements."),
bootstrap(),
C("""rows=load_csv(root/'Results'/'Field_Dictionary.csv')
stage=Counter((r['Task'],r['Acquisition tier'],r['Stage']) for r in rows)
tasks = sorted({r['Task'] for r in rows})
show(['Task','Minimal PRE','Minimal DUR','Minimal POST','Extended additions','Draft outcome'],
     [[t,*[stage[t,'Minimal',s] for s in ('PRE','DUR','POST')],
       sum(stage[t,'Extended',s] for s in ('PRE','DUR','POST')),
       ', '.join(r['Field'] for r in rows if r['Task']==t and r['Scientific class']=='ACTUAL_OUTCOME')] for t in tasks])
assert all(r['Stage']=='PRE' for r in rows if r['Scientific class']=='ESSENTIAL_PREDICTOR')"""),
C("""data=json.loads((root/'Scripts'/'workbook_inputs.json').read_text(encoding='utf-8'))
entry = [tab for name, tabs in data for tab in tabs if tab.get('kind')=='entry']
assert len(entry)==20 and all(not tab['rows'] for tab in entry)
mappings=Counter(r['Contract mapping'] for r in rows)
show(['Mapping status','Fields'],sorted(mappings.items()))
print(len(entry),'empty acquisition tabs; all scientific essentials assigned to PRE')"""),
M("A stage label represents the intended collection role. A factory still has to prove the exact vintage and release time. Explicitly unresolved mappings stay in the dictionary for review and are not admitted as scientific predictors.")
]}
def main():
    with TemporaryDirectory(prefix="taqamind-ir-d-kernel-") as tmp:
        dest=Path(tmp)/"ir-d"
        dest.mkdir()
        spec={"argv":[sys.executable,"-m","ipykernel_launcher","-f","{connection_file}"],"display_name":"Python 3","language":"python"}
        (dest/"kernel.json").write_text(json.dumps(spec),encoding="utf-8")
        specs=KernelSpecManager(kernel_dirs=[tmp])
        output={}
        for name,cells in books.items():
            note=nbf.v4.new_notebook(cells=cells,metadata={"kernelspec":{"display_name":"Python 3","language":"python","name":"python3"}})
            km=KernelManager(kernel_name="ir-d",kernel_spec_manager=specs)
            ran=NotebookClient(note,km=km,timeout=150,resources={"metadata":{"path":str(ROOT/"Notebooks")}}).execute()
            nbf.validate(ran)
            code=[c for c in ran.cells if c.cell_type=="code"]
            assert [c.execution_count for c in code]==list(range(1,len(code)+1))
            assert all(c.outputs and all(o.output_type!="error" for o in c.outputs) for c in code)
            nbf.write(ran,ROOT/"Notebooks"/f"{name}.ipynb")
            output[name]={"kernel":"Fresh local Jupyter kernel","cells":len(code),"outputs":sum(len(c.outputs) for c in code),"errors":0}
            print(name,output[name])
        (ROOT/"Provenance"/"Notebook_Execution.json").write_text(json.dumps(output,indent=2)+"\n",encoding="utf-8")

if __name__=="__main__":
    main()
