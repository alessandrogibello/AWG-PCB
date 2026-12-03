"""Render before/after PCB PNGs between two git refs and write diff.html."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
CLI = shutil.which("kicad-cli") or r"C:\Program Files\KiCad\10.0\bin\kicad-cli.exe"

HTML = """<!doctype html>
<meta charset="utf-8">
<title>AWG PCB Visual Diff</title>
<style>
  body {{ font: 14px system-ui, sans-serif; margin: 20px; background: #111; color: #eee; }}
  .row {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 12px; margin-bottom: 24px; }}
  img {{ width: 100%; display: block; border: 1px solid #333; }}
  .diff {{ position: relative; }}
  .diff img.top {{ position: absolute; inset: 0; mix-blend-mode: difference; }}
</style>
<h3>{base} &rarr; {head}</h3>
{sections}
"""


def main():
    base = sys.argv[1] if len(sys.argv) > 1 else "HEAD~1"
    head = sys.argv[2] if len(sys.argv) > 2 else "HEAD"
    out = ROOT / (sys.argv[3] if len(sys.argv) > 3 else "build/diff")
    out.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        b_pcb, h_pcb = tmp / "base.kicad_pcb", tmp / "head.kicad_pcb"
        b_pcb.write_bytes(subprocess.check_output(["git", "-C", str(ROOT), "show", f"{base}:AWG.kicad_pcb"]))
        h_pcb.write_bytes(subprocess.check_output(["git", "-C", str(ROOT), "show", f"{head}:AWG.kicad_pcb"]))

        sections = []
        for side in ("top", "bottom"):
            for tag, pcb in (("before", b_pcb), ("after", h_pcb)):
                subprocess.run([
                    CLI, "pcb", "render", "--side", side, "--width", "1200", "--height", "900",
                    "--background", "opaque", "-o", str(out / f"{tag}_{side}.png"), str(pcb),
                ], check=True)
            sections.append(
                f"<h4>{side} (before | diff | after)</h4><div class='row'>"
                f"<img src='before_{side}.png'>"
                f"<div class='diff'><img src='before_{side}.png'><img class='top' src='after_{side}.png'></div>"
                f"<img src='after_{side}.png'></div>"
            )

    (out / "diff.html").write_text(HTML.format(base=base, head=head, sections="\n".join(sections)), encoding="utf-8")


if __name__ == "__main__":
    main()
