"""Check all accepted checkpoints without executing or changing previous notebooks."""
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
PRIOR=ROOT.parent
CR=PRIOR/"IR-R-C"
sys.path.insert(0,str(CR/"Scripts"))
from methodology import verify_baseline as verify_a_b, verify_archive

def verify():
    receipt=verify_a_b()
    c=verify_archive(CR/"IRON_Research_Checkpoint_C.zip",CR,86993,
      "cfb1da5a1e17e83f543fd1b16e6d4a38255118508fd3c01dffcda827dd26ce0d",34,"IR_R_C_Evidence_Manifest.md")
    assert c["notebooks"]==5 and c["executed_code_cells"]==11 and c["saved_outputs"]==11 and c["saved_error_outputs"]==0
    receipt.update(checkpoint_C=c,prior_notebooks_preserved=10,prior_notebooks_reexecuted=False)
    return receipt

if __name__=="__main__":
    packet=verify()
    (ROOT/"Provenance"/"Accepted_Baseline_Verification.json").write_text(json.dumps(packet,indent=2)+"\n",encoding="utf-8")
    print([(k, v["verified_manifest_entries"]) for k,v in packet.items() if k.startswith("checkpoint_")])
