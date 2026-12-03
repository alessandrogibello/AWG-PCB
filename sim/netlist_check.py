"""Check KiCad schematic connectivity, footprints, and 4-layer PCB net sync."""

import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCH = os.path.join(ROOT, "AWG.kicad_sch")
PCB = os.path.join(ROOT, "AWG.kicad_pcb")


def find_kicad_cli():
    cli = shutil.which("kicad-cli")
    if cli:
        return cli
    if sys.platform == "win32":
        for ver in ("10.0", "9.0", "8.0"):
            p = rf"C:\Program Files\KiCad\{ver}\bin\kicad-cli.exe"
            if os.path.exists(p):
                return p
    return "kicad-cli"


KICAD_CLI = find_kicad_cli()


def main():
    tmp_net = os.path.join(tempfile.gettempdir(), "awg_audit.net")
    env = os.environ.copy()
    env["KICAD_DOCUMENTS_HOME"] = tempfile.gettempdir()
    env["KICAD_CONFIG_HOME"] = tempfile.gettempdir()

    res = subprocess.run([KICAD_CLI, "sch", "export", "netlist", "--format", "kicadsexpr", "-o", tmp_net, SCH],
                         env=env, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"kicad-cli failed: {res.stderr}")

    txt = open(tmp_net, encoding="utf-8").read()
    os.remove(tmp_net)

    fps = {}
    for c in re.split(r"\(comp\s+\(ref\s+", txt.split("(components")[1].split("(libparts")[0])[1:]:
        ref = c.split('"')[1]
        m = re.search(r'\(footprint\s+"([^"]*)"\)', c)
        fps[ref] = m.group(1) if m else ""

    nets = {}
    pin_net = {}
    for n in re.split(r"\(net\s+\(code\s+", txt.split("(nets")[1])[1:]:
        nm = re.search(r'\(name\s+"([^"]+)"\)', n).group(1)
        nodes = {f"{r}.{p}" for r, p in re.findall(r'\(node\s+\(ref\s+"([^"]+)"\)\s+\(pin\s+"([^"]+)"\)', n)}
        nets[nm] = nodes
        for node in nodes:
            pin_net[node] = nm

    def refs_on(net_name):
        return {node.split(".")[0] for node in nets.get(net_name, set())}

    def nodes_of(ref):
        return {node: net for node, net in pin_net.items() if node.startswith(f"{ref}.")}

    failures = []
    for ref, fp in fps.items():
        if not fp:
            failures.append(f"Missing footprint on {ref}")
    for j in ("J2", "J3"):
        if "2.54mm" not in fps.get(j, ""):
            failures.append(f"{j} footprint is '{fps.get(j)}' (expected 2.54mm)")

    # 1. Power rail isolation & LDO wiring
    rails = ("GND", "+3.3V", "+12V", "-12V")
    if len({r for r in rails if r in nets}) < 4:
        failures.append(f"Missing expected power rail in {[r for r in rails if r not in nets]}")
    for bad in ("K1.8", "K2.8", "D1.2", "D3.2", "Q1.3", "Q2.3"):
        if bad in nets.get("+12V", set()):
            failures.append(f"{bad} shorted to +12V")
    for g in ("C12.2", "C13.2", "U5.1", "U4.9", "U4.16"):
        if g not in nets.get("GND", set()):
            failures.append(f"{g} not connected to GND")
    if "U5.2" not in nets.get("+3.3V", set()) or "U5.3" not in nets.get("+12V", set()):
        failures.append("U5 (LM1117MPX-3.3) not wired +12V -> +3.3V")

    # 2. Clock path: Pmod (J2/J3) -> R7 -> U1 (ISL5857)
    r7_nodes = list(nodes_of("R7").items())
    if len(r7_nodes) != 2 or r7_nodes[0][1] == r7_nodes[1][1]:
        failures.append(f"R7 clock resistor not wired across 2 distinct nets: {r7_nodes}")
        clk_summary = "INVALID"
    else:
        (n1, net1), (n2, net2) = r7_nodes
        if net1 in rails or net2 in rails:
            failures.append(f"R7 shorted to power rail: {r7_nodes}")
        s1, s2 = refs_on(net1), refs_on(net2)
        if ("J2" in s1 or "J3" in s1) and "U1" in s2:
            hdr_net, dac_net = net1, net2
        elif ("J2" in s2 or "J3" in s2) and "U1" in s1:
            hdr_net, dac_net = net2, net1
        else:
            failures.append(f"R7 does not bridge J2/J3 to U1 (nets: {net1}={s1}, {net2}={s2})")
            hdr_net, dac_net = net1, net2
        hdr_pins = sorted(n for n in nets.get(hdr_net, set()) if n.startswith(("J2.", "J3.")))
        u1_clk_pins = sorted(n for n in nets.get(dac_net, set()) if n.startswith("U1."))
        clk_summary = f"{hdr_pins} -> R7 -> {u1_clk_pins}"

    # 3. DAC data bus: at least 12 distinct non-rail nets bridging J2/J3 <-> U1
    data_nets = [
        nm for nm, nds in nets.items()
        if nm not in rails and any(x.startswith(("J2.", "J3.")) for x in nds) and any(x.startswith("U1.") for x in nds)
    ]
    if len(data_nets) < 12:
        failures.append(f"Expected >=12 DAC data nets between J2/J3 and U1, found {len(data_nets)}")

    # 4. Analog path: U1 -> R1/R3 -> U3 -> K1/U6/K2 -> R9 -> D4 & J5 (BNC)
    for r_ser, r_shunt in (("R1", "R10"), ("R3", "R11")):
        r_nets = set(nodes_of(r_ser).values())
        if not any(r_shunt in refs_on(nm) for nm in r_nets) or not any("U3" in refs_on(nm) for nm in r_nets):
            failures.append(f"DAC I/V path broken around {r_ser}/{r_shunt}/U3")
    r9_nets = list(nodes_of("R9").values())
    if len(set(r9_nets)) != 2 or not any("K2" in refs_on(nm) for nm in r9_nets) or not any({"D4", "J5"}.issubset(refs_on(nm)) for nm in r9_nets):
        failures.append(f"Output path broken around K2 -> R9 -> D4/J5 (R9 nets: {r9_nets})")
    if "J5.2" not in nets.get("GND", set()):
        failures.append("BNC shield J5.2 not connected to GND")

    # 5. PCB netlist sync check
    pcb_txt = open(PCB, encoding="utf-8").read()
    if '"In1.Cu"' not in pcb_txt or '"In2.Cu"' not in pcb_txt:
        failures.append("AWG.kicad_pcb is not 4-layer (missing In1.Cu / In2.Cu)")
    pcb_nets = set(re.findall(r'\(net\s+(?:\d+\s+)?"([^"]+)"\)', pcb_txt))
    missing_on_pcb = [nm for nm, nds in nets.items() if len(nds) >= 2 and nm not in pcb_nets]
    if missing_on_pcb:
        failures.append(f"Schematic nets missing from PCB: {missing_on_pcb[:5]}")

    print(f"[netlist_check] {len(fps)} parts, {len(nets)} nets")
    print(f"  clock : {clk_summary}")
    print(f"  data  : {len(data_nets)} Pmod<->DAC lines")
    if failures:
        for f in failures:
            print(f"  FAIL: {f}")
        raise SystemExit(1)
    print("  OK")


if __name__ == "__main__":
    main()
