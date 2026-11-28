"""Pmod 100 MHz clock integrity into ISL5857 (R7 vs jumper) and full-scale DAC step."""

import numpy as np
from common import CFG, SCH, parse_float, build_analog_stage, get_dac_ifs_ma, run_netlist, get_vec, save_plot


def sim_pmod_clock(f_mhz, r7_ohms, c_dac_in="5p"):
    period = 1.0 / (f_mhz * 1e6)
    tr = 0.8e-9
    pw = 0.5 * period - tr
    t_end = 4.0 * period
    lines = [
        "* Nexys A7 Pmod (200 ohm) -> R7 -> 4-layer 15mm trace -> ISL5857 CLK (5 pF)",
        f"V_fpga fpga_die 0 PULSE(0 3.3 0 {tr:.3e} {tr:.3e} {pw:.3e} {period:.3e})",
        "R_pmod fpga_die pmod_pin 200",
        "L_hdr pmod_pin r7_in 4n",
        f"R7 r7_in clk_trace {r7_ohms}",
        "* 4-layer microstrip (15mm over 0.1mm In1.Cu GND: ~5nH, ~1.5pF)",
        "L_tr clk_trace clk_dac 5n",
        "C_tr clk_trace 0 1.5p",
        f"C_isl clk_dac 0 {c_dac_in}",
        f".tran {period/200:.4e} {t_end:.4e}",
        ".end",
    ]
    run_netlist(lines)
    t = get_vec("time") * 1e9
    v = get_vec("v(clk_dac)")
    v_ss = v[t >= 2.0 * period * 1e9]
    return t, v, float(np.min(v_ss)), float(np.max(v_ss))


def sim_dac_step(fs_msps, high_gain, filt_en):
    dt = 1.0 / (fs_msps * 1e6)
    ifs = get_dac_ifs_ma(pessimistic=True) * 1e-3
    t_edge = 1.5e-9
    src_a = f"PULSE(0 {ifs:.5e} 20n {t_edge:.3e} {t_edge:.3e} {4*dt:.3e} {10*dt:.3e})"
    src_b = f"PULSE({ifs:.5e} 0 20n {t_edge:.3e} {t_edge:.3e} {4*dt:.3e} {10*dt:.3e})"
    lines = build_analog_stage(src_a, src_b, high_gain, filt_en, ".tran 0.2n 140n", pessimistic=True)
    run_netlist(lines)
    return get_vec("time") * 1e9, get_vec("v(vout_probe)")


def main():
    r7_bom = parse_float(SCH.get("R7", "50"))
    r7_alt = float(CFG["r7_alt_ohm"])
    print("[clock] Pmod clock integrity & DAC step")
    clk_curves = []
    for f_mhz, r7_val, lbl, col in [
        (50.0,  r7_bom, f"50 MHz, R7={r7_bom:g} ohm", (37, 99, 235)),
        (100.0, r7_bom, f"100 MHz, R7={r7_bom:g} ohm", (220, 38, 38)),
        (100.0, r7_alt, f"100 MHz, R7={r7_alt:g} ohm", (5, 150, 105)),
    ]:
        t, v, vmin, vmax = sim_pmod_clock(f_mhz, r7_val)
        ok = "PASS" if (vmin < 0.8 and vmax > 2.0) else "MARGINAL"
        print(f"  {lbl:24s} | Vmin={vmin:.2f}V (<0.8V), Vmax={vmax:.2f}V (>2.0V) -> {ok}")
        clk_curves.append((t[t <= 40.0], v[t <= 40.0], f"{lbl} ({vmax:.2f}V)", col))

    t_lg, v_lg = sim_dac_step(100.0, high_gain=False, filt_en=False)
    t_hg, v_hg = sim_dac_step(100.0, high_gain=True, filt_en=False)
    t_fl, v_fl = sim_dac_step(100.0, high_gain=True, filt_en=True)

    save_plot("clock.png", "Pmod Clock Integrity & DAC Step Response", [
        {"title": "ISL5857 CLK pin (200-ohm Pmod + 5pF load)",
         "curves": clk_curves, "x_unit": " ns", "legend_pos": "top_right"},
        {"title": "Low-Gain (1x) full-scale step",
         "curves": [(t_lg, v_lg, "1x bypass", (37, 99, 235))], "x_unit": " ns"},
        {"title": "High-Gain (6.2x) full-scale step",
         "curves": [(t_hg, v_hg, "6.2x bypass", (217, 119, 6)),
                    (t_fl, v_fl, "6.2x + 3MHz filter", (5, 150, 105))], "x_unit": " ns"},
    ])


if __name__ == "__main__":
    main()
