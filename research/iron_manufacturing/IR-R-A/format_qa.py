import json
import os
import runpy
import subprocess
import sys
from pathlib import Path

root = Path(sys.argv[1])
skill = Path(sys.argv[2]) / "container_tools"
layout = json.loads(Path(sys.argv[3]).read_text())
for file in sorted({s["filename"] for s in layout}):
    sheets = [s for s in layout if s["filename"] == file]
    workbook = str(root / file)
    support = [arg for s in sheets for arg in ("--print-support",s["name"])]
    style = [arg for s in sheets for arg in ("--title",s["name"]+"!"+s["range"],
             "--gutter",s["name"]+"!A","--neutral-header",s["name"]+"!"+s["range"].replace("2","5"))]
    cmd = str(skill / "set_default_font.py")
    sys.argv = [cmd,workbook,"--middle",*support]
    if os.name == "nt" and not hasattr(os,"fchmod"):
        # The formatter copies POSIX mode bits from the original workbook.
        # Windows does not provide fchmod for an open file descriptor.
        os.fchmod = lambda fd, mode: None
    runpy.run_path(cmd, run_name="__main__")
    for command in [["check_style.py",workbook,"--middle",*support,*style],
                    ["check_formulas.py",workbook],["check_worksheet_order.py",workbook]]:
        proc = subprocess.run([sys.executable,str(skill / command[0]),*command[1:]],capture_output=True,text=True)
        if command[0] == "check_style.py":
            data = json.loads(proc.stdout)
            print(file, "style pass", data["pass"], "violations", data.get("violations"))
        else:
            print(proc.stdout.strip())
        if proc.returncode:
            raise SystemExit(proc.stderr or proc.returncode)
