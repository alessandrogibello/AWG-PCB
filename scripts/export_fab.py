"""Export Gerbers, drills, BOM, CPL, schematic PDF, and 3D renders via kicad-cli."""

from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parent.parent
SCH = ROOT / "AWG.kicad_sch"
PCB = ROOT / "AWG.kicad_pcb"
CLI = shutil.which("kicad-cli") or r"C:\Program Files\KiCad\10.0\bin\kicad-cli.exe"
LAYERS = "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,F.Mask,B.Mask,Edge.Cuts"


def run(*cmd):
    subprocess.run([str(c) for c in cmd], check=True)


def main():
    ver = sys.argv[1] if len(sys.argv) > 1 else "v1.0"
    out = ROOT / (sys.argv[2] if len(sys.argv) > 2 else "build")
    gerb = out / "gerbers"

    shutil.rmtree(gerb, ignore_errors=True)
    gerb.mkdir(parents=True, exist_ok=True)

    run(CLI, "pcb", "export", "gerbers", "--layers", LAYERS, "--subtract-soldermask", "-o", f"{gerb}/", PCB)
    run(CLI, "pcb", "export", "drill", "--format", "excellon", "--excellon-units", "mm", "-o", f"{gerb}/", PCB)

    with zipfile.ZipFile(out / f"AWG-{ver}-gerbers.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(gerb.iterdir()):
            zf.write(f, arcname=f.name)

    run(CLI, "sch", "export", "bom", "-o", out / "AWG-bom.csv", SCH)
    run(CLI, "pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", "both", "-o", out / "AWG-cpl.csv", PCB)
    run(CLI, "sch", "export", "pdf", "-o", out / "AWG-schematic.pdf", SCH)

    for side in ("top", "bottom"):
        run(CLI, "pcb", "render", "--side", side, "--quality", "basic",
            "--background", "transparent", "--width", "1600", "--height", "1200",
            "-o", out / f"AWG-{side}.png", PCB)


if __name__ == "__main__":
    main()
