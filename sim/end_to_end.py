"""End-to-end SPICE run from Pmod (J2/J3) to BNC (J5) built from the live KiCad netlist."""

import os
import re
import subprocess
import tempfile
import numpy as np

from common import (
    CFG, ROOT, AD8065_PESS, D4_TVS_SUBCKT, FERRITE_SUBCKT, RELAY_SUBCKT,
    find_kicad_cli, parse_float, run_netlist, get_vec, save_plot,
)

SCH_PATH = os.path.join(ROOT, "AWG.kicad_sch")


def export_schematic_netlist():
    """Export live KiCad S-expression netlist and parse components + nets."""
    tmp = os.path.join(tempfile.gettempdir(), "awg_e2e.net")
    env = os.environ.copy()
    env["KICAD_DOCUMENTS_HOME"] = tempfile.gettempdir()
    env["KICAD_CONFIG_HOME"] = tempfile.gettempdir()
    res = subprocess.run(
        [find_kicad_cli(), "sch", "export", "netlist", "--format", "kicadsexpr", "-o", tmp, SCH_PATH],
        env=env, capture_output=True, text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"kicad-cli failed: {res.stderr}")
    txt = open(tmp, encoding="utf-8").read()
    os.remove(tmp)

    comps = {}
    for blk in re.split(r"\(comp\s+\(ref\s+", txt.split("(components")[1].split("(libparts")[0])[1:]:
        ref = blk.split('"')[1]
        mv = re.search(r'\(value\s+"([^"]*)"\)', blk)
        comps[ref] = mv.group(1) if mv else ""

    nets = {}
    pin_net = {}
    for blk in re.split(r"\(net\s+\(code\s+", txt.split("(nets")[1])[1:]:
        nm = re.search(r'\(name\s+"([^"]+)"\)', blk).group(1)
        nodes = [(r, p) for r, p in re.findall(r'\(node\s+\(ref\s+"([^"]+)"\)\s+\(pin\s+"([^"]+)"\)', blk)]
        nets[nm] = nodes
        for r, p in nodes:
            pin_net[(r, p)] = nm
    return comps, nets, pin_net


def safe_net(name):
    """Sanitize KiCad net name to a valid unique ngspice node identifier ('GND' -> '0')."""
    if name == "GND":
        return "0"
    s = name.replace("+", "p_").replace("-", "n_")
    s = re.sub(r"[^A-Za-z0-9_]", "_", s)
    return ("n_" + s) if s[0].isdigit() else s


def refs_on(nets, net_name):
    return {r for r, _ in nets.get(net_name, [])}


def pins_of(pin_net, ref):
    return {p: net for (r, p), net in pin_net.items() if r == ref}


def discover_topology(comps, nets, pin_net):
    """Identify clock, 12-bit data bus, op-amp pins, relay pins, and BNC from live netlist."""
    # Clock net: J2/J3 -> R7 -> U1
    r7_pins = pins_of(pin_net, "R7")
    r7_nets = list(r7_pins.values())
    if len(r7_nets) != 2:
        raise RuntimeError(f"R7 must have 2 pins, found {r7_pins}")
    if any(r in ("J2", "J3") for r in refs_on(nets, r7_nets[0])):
        clk_hdr_net, clk_dac_net = r7_nets[0], r7_nets[1]
    else:
        clk_hdr_net, clk_dac_net = r7_nets[1], r7_nets[0]

    # Data nets: non-rail nets shared directly between J2/J3 and U1
    rails = {"GND", "+3.3V", "+12V", "-12V"}
    data_nets = sorted(
        nm for nm, nds in nets.items()
        if nm not in rails
        and any(r in ("J2", "J3") for r, _ in nds)
        and any(r == "U1" for r, _ in nds)
    )
    if len(data_nets) < 12:
        raise RuntimeError(f"Expected >=12 DAC data nets, found {len(data_nets)}")
    data_nets = data_nets[:12]

    # DAC analog outputs: IOUTA -> R1/R10, IOUTB -> R3/R11
    iouta_net = next(n for n in pins_of(pin_net, "R1").values() if "R10" in refs_on(nets, n))
    ioutb_net = next(n for n in pins_of(pin_net, "R3").values() if "R11" in refs_on(nets, n))

    # Op-amp pin mapping by connected passives (ignore unconnected NC pins)
    def map_opamp(ref, inn_ref, inp_ref, unity_follower=False):
        pm = pins_of(pin_net, ref)
        inn = next(n for n in pm.values() if inn_ref in refs_on(nets, n))
        inp = next(n for n in pm.values() if inp_ref in refs_on(nets, n))
        vcc = next(n for n in pm.values() if "FB3" in refs_on(nets, n) or n == "+12V")
        vee = next(n for n in pm.values() if "FB2" in refs_on(nets, n) or n == "-12V")
        if unity_follower:
            out = inn
        else:
            used = {inn, inp, vcc, vee, "GND"}
            out = next(n for n in pm.values() if n not in used and not n.startswith("unconnected"))
        return {"inp": safe_net(inp), "inn": safe_net(inn), "vcc": safe_net(vcc),
                "vee": safe_net(vee), "out": safe_net(out)}

    u3 = map_opamp("U3", "R1", "R3")
    u6 = map_opamp("U6", "C20", "R14", unity_follower=True)

    # Relays K1 (gain), K2 (filter) & BNC J5
    k1_pins = pins_of(pin_net, "K1")
    k2_pins = pins_of(pin_net, "K2")
    j5_pins = pins_of(pin_net, "J5")
    bnc_sig = safe_net(j5_pins["1"])
    bnc_gnd = safe_net(j5_pins["2"])

    return {
        "clk_hdr": safe_net(clk_hdr_net),
        "clk_dac": safe_net(clk_dac_net),
        "data": [safe_net(n) for n in data_nets],
        "iouta": safe_net(iouta_net),
        "ioutb": safe_net(ioutb_net),
        "u3": u3, "u6": u6,
        "k1": {p: safe_net(n) for p, n in k1_pins.items()},
        "k2": {p: safe_net(n) for p, n in k2_pins.items()},
        "bnc_sig": bnc_sig, "bnc_gnd": bnc_gnd,
    }


def build_netlist_spice(comps, pin_net, topo, f_clk_mhz, f_sig_mhz, high_gain, filt_en):
    """Translate the real KiCad schematic netlist into an ngspice simulation."""
    v_rail = CFG["v_rail_pess"]
    c_load = f"{CFG['c_load_pess_pf']:g}p"
    period = 1.0 / (f_clk_mhz * 1e6)
    tr = 0.8e-9
    pw = 0.5 * period - tr
    t_end = 0.8e-6

    lines = [
        "* AWG-PCB End-to-End Schematic Netlist Simulation (Pmod J2/J3 -> BNC J5)",
        *AD8065_PESS, *D4_TVS_SUBCKT, *FERRITE_SUBCKT, *RELAY_SUBCKT,
        f"V_12p {safe_net('+12V')} 0 DC {v_rail}",
        f"V_12n {safe_net('-12V')} 0 DC {-v_rail}",
        f"V_3v3 {safe_net('+3.3V')} 0 DC 3.30",
    ]

    # Instantiate all real 2-pin passives (R*, C*, FB*) with worst-case pessimistic tolerances
    r_plus = {"R1", "R4", "R9", "R11", "R12", "R14", "R15", "R16"}
    r_minus = {"R3", "R10", "Rfb1", "Rfb2"}
    for ref, val in sorted(comps.items()):
        pm = pins_of(pin_net, ref)
        if len(pm) != 2:
            continue
        p_keys = sorted(pm.keys())
        n1, n2 = safe_net(pm[p_keys[0]]), safe_net(pm[p_keys[1]])
        if ref.startswith("R"):
            r_val = parse_float(val)
            if ref in r_plus:
                r_val *= 1.01
            elif ref in r_minus:
                r_val *= 0.99
            lines.append(f"{ref} {n1} {n2} {r_val:.6g}")
        elif ref.startswith("C"):
            c_val = parse_float(val)
            if ref in ("C20", "C21", "C22"):
                c_val *= 1.05
            elif ref in ("C1", "C2"):
                c_val += 0.25e-12
            # Derate 0805 X7R 4.7uF on +/-12V rails to ~3.5uF
            if c_val >= 4.0e-6 and any(x in (n1, n2) for x in (safe_net("+12V"), safe_net("-12V"))):
                c_val = 3.5e-6
            lines.append(f"{ref} {n1} {n2} {c_val:.6g}")
        elif ref.startswith("FB"):
            lines.append(f"X_{ref} {n1} {n2} BLM18PG471")

    # D4 TVS on its exact schematic nets
    d4p = pins_of(pin_net, "D4")
    lines.append(f"X_D4 {safe_net(d4p['1'])} {safe_net(d4p['2'])} D_CDSOD323_T15C")

    # Pmod Clock Driver (Nexys A7 200-ohm + 4nH header) -> real R7 -> real U1 CLK net
    lines += [
        f"V_pmod_clk pmod_clk_die 0 PULSE(0 3.3 0 {tr:.3e} {tr:.3e} {pw:.3e} {period:.3e})",
        "R_pmod_clk pmod_clk_die pmod_clk_pin 200",
        f"L_pmod_clk pmod_clk_pin {topo['clk_hdr']} 4n",
        f"C_isl_clk {topo['clk_dac']} 0 5p",
    ]

    # Clean 12-bit clocked DAC behavior driven by real Pmod CLK threshold + real R8 I_OUTFS
    r8_ohm = parse_float(comps.get("R8", "2k"))
    i_fs = 32.0 * 1.17 / (r8_ohm * 1.01)
    f_sig = f_sig_mhz * 1e6
    lines += [
        f"B_clk_en clk_ok 0 V = {{ 0.5 * (1.0 + tanh(5.0 * (V({topo['clk_dac']}) - 1.65))) }}",
        f"B_dac_code dac_norm 0 V = {{ 0.5 + 0.495*sin(2*3.14159265*{f_sig:.4e}*time) }}",
        # Sample-and-hold on Pmod CLK net so dead/disconnected R7 kills output
        "G_sh_1 0 sh_1 value = { V(clk_ok) * (V(dac_norm) - V(sh_1)) / 200 }",
        "C_sh_1 sh_1 0 5p",
        "R_sh_bleed sh_1 0 100Meg",
        "B_hold dac_held 0 V = { V(sh_1) }",
        f"B_iouta 0 {topo['iouta']} I = {{ {i_fs:.6e} * V(dac_held) * 0.5 * (1.0 + tanh(20.0 * (V({safe_net('+3.3V')}) - 2.7))) }}",
        f"B_ioutb 0 {topo['ioutb']} I = {{ {i_fs:.6e} * (1.0 - V(dac_held)) * 0.5 * (1.0 + tanh(20.0 * (V({safe_net('+3.3V')}) - 2.7))) }}",
        f"C_dac_a {topo['iouta']} 0 6p",
        f"C_dac_b {topo['ioutb']} 0 6p",
    ]

    # Op-amps U3 & U6 on exact schematic nets
    u3, u6 = topo["u3"], topo["u6"]
    lines += [
        f"C_u3_sum {u3['inn']} 0 1.2p",
        f"X_U3 {u3['inp']} {u3['inn']} {u3['vcc']} {u3['vee']} {u3['out']} AD8065_PESS",
        f"X_U6 {u6['inp']} {u6['inn']} {u6['vcc']} {u6['vee']} {u6['out']} AD8065_PESS",
    ]

    # Relays K1 and K2 on their exact schematic nets (G6K-2F-Y: 3/6=COM, 4/5=NO, 2/7=NC)
    k1_m = "G6K_ON_NO" if high_gain else "G6K_ON_NC"
    k2_m = "G6K_ON_NO" if filt_en else "G6K_ON_NC"
    k1, k2 = topo["k1"], topo["k2"]
    lines += [
        f"X_K1A {k1['3']} {k1['4']} {k1['2']} {k1_m}",
        f"X_K1B {k1['6']} {k1['5']} {k1['7']} {k1_m}",
    ]
    if not k2["3"].startswith("unconnected"):
        lines.append(f"X_K2 {k2['3']} {k2['4']} {k2['2']} {k2_m}")
    else:
        lines.append(f"X_K2 {k2['6']} {k2['5']} {k2['7']} {k2_m}")
    lines += [
        f"R_bnc_load {topo['bnc_sig']} {topo['bnc_gnd']} {CFG['r_load_hiz_ohm']:g}",
        f"C_bnc_load {topo['bnc_sig']} {topo['bnc_gnd']} {c_load}",
        ".options rshunt=1e12",
        f".tran 1n {t_end:.4e}",
        ".end",
    ]
    return lines


def main():
    comps, nets, pin_net = export_schematic_netlist()
    topo = discover_topology(comps, nets, pin_net)
    print("[end_to_end] live KiCad netlist (Pmod -> BNC)")
    print(f"  clock : {topo['clk_hdr']} -> R7 -> {topo['clk_dac']}")
    print(f"  path  : {topo['iouta']} / {topo['ioutb']} -> U3({topo['u3']['out']}) -> BNC({topo['bnc_sig']})")
    print(f"  K1    : { {k: topo['k1'][k] for k in sorted(topo['k1'])} }")
    print(f"  K2    : { {k: topo['k2'][k] for k in sorted(topo['k2'])} }")

    modes = [
        ("Low Gain (1x) + Bypass",    False, False, (37, 99, 235)),
        ("High Gain (6.2x) + Bypass", True,  False, (217, 119, 6)),
        ("High Gain (6.2x) + 3MHz",   True,  True,  (5, 150, 105)),
    ]
    bnc_curves = []
    t_clk, v_clk = None, None
    for lbl, hg, flt, col in modes:
        lines = build_netlist_spice(comps, pin_net, topo, f_clk_mhz=100.0, f_sig_mhz=2.0,
                                    high_gain=hg, filt_en=flt)
        run_netlist(lines)
        t = get_vec("time") * 1e9
        vbnc = get_vec(f"v({topo['bnc_sig']})") - (get_vec(f"v({topo['bnc_gnd']})") if topo["bnc_gnd"] != "0" else 0.0)
        if t_clk is None:
            t_clk = t[t <= 40.0]
            v_clk = get_vec(f"v({topo['clk_dac']})")[t <= 40.0]
            v_diff = get_vec(f"v({topo['iouta']})") - get_vec(f"v({topo['ioutb']})")
            t_full = t
        vpp = float(np.ptp(vbnc[t >= 300.0]))
        v_u3 = float(np.ptp(get_vec(f"v({topo['u3']['out']})")[t >= 300.0]))
        print(f"  {lbl:28s} | U3={v_u3:5.2f} Vpp | BNC={vpp:5.2f} Vpp")
        bnc_curves.append((t, vbnc, f"{lbl} ({vpp:.2f} Vpp)", col))

    save_plot("end_to_end.png", "End-to-End KiCad Netlist (Pmod -> BNC)", [
        {"title": "100 MHz Pmod clock at U1 CLK pin",
         "curves": [(t_clk, v_clk, "U1 CLK (post-R7)", (37, 99, 235))], "x_unit": " ns"},
        {"title": "ISL5857 differential output across R10/R11",
         "curves": [(t_full, v_diff * 1e3, "V(IOUTA - IOUTB) mV", (124, 58, 237))], "x_unit": " ns"},
        {"title": "BNC output V(J5.1) across relay modes",
         "curves": bnc_curves, "x_unit": " ns"},
    ])


if __name__ == "__main__":
    main()
