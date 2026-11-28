"""Monte Carlo tolerance sweep and BNC ESD surge clamp (CDSOD323-T15C + R9)."""

import numpy as np
from common import CFG, SCH, parse_float, D4_TVS_SUBCKT, build_analog_stage, run_netlist, get_vec, save_plot


def run_monte_carlo(n_mc=25, seed=42):
    rng = np.random.default_rng(seed)
    r_keys = ["R1", "R3", "R4", "R9", "R10", "R11", "R12", "Rfb1", "Rfb2", "R14", "R15", "R16"]
    bode_curves, f3_list, pk_list, vpp_list = [], [], [], []

    for i in range(n_mc):
        ov = {k: f"{parse_float(SCH[k]) * rng.uniform(0.99, 1.01):.6g}" for k in r_keys}
        for k in ("C20", "C21", "C22"):
            ov[k] = f"{parse_float(SCH[k]) * rng.uniform(0.95, 1.05):.6g}"
        for k in ("C1", "C2"):
            ov[k] = f"{max(0.5e-12, parse_float(SCH[k]) + rng.uniform(-0.25e-12, 0.25e-12)):.6g}"

        r8 = parse_float(SCH["R8"]) * rng.uniform(0.99, 1.01)
        ih = 0.5 * (32.0 * 1.20 * rng.uniform(0.975, 1.025) / r8)

        run_netlist(build_analog_stage(f"DC {ih:.5e} AC 1", f"DC {ih:.5e} AC -1",
                                       True, True, ".ac dec 80 10k 100Meg",
                                       pessimistic=True, val_overrides=ov))
        freq = np.real(get_vec("frequency"))
        v_ac = get_vec("v(vout_probe)")
        mdb = 20.0 * np.log10(np.abs(v_ac) / np.abs(v_ac[0]))
        idx = np.where(mdb <= -3.0)[0]
        f3_list.append(freq[idx[0]] / 1e6 if len(idx) > 0 else np.nan)
        pk_list.append(float(np.max(mdb)))
        bode_curves.append((freq, mdb, f"N={n_mc} Envelope" if i == 0 else "", (37, 99, 235) if i == 0 else (147, 197, 253)))

        run_netlist(build_analog_stage(f"SIN({ih:.5e} {ih:.5e} 1Meg)", f"SIN({ih:.5e} {-ih:.5e} 1Meg)",
                                       True, True, ".tran 10n 2.2u",
                                       pessimistic=True, val_overrides=ov))
        t_s, v_s = get_vec("time"), get_vec("v(vout_probe)")
        vpp_list.append(float(np.ptp(v_s[t_s >= 1.0e-6])))

    return bode_curves, np.array(f3_list), np.array(pk_list), np.array(vpp_list)


def sim_esd(with_tvs=True, surge_v=150.0):
    r9 = parse_float(SCH.get("R9", "49.9"))
    tvs = "X_d4 vout_bnc 0 D_CDSOD323_T15C" if with_tvs else "R_open vout_bnc 0 100Meg"
    lines = [
        "* BNC ESD Surge Clamp (CDSOD323-T15C + R9)",
        *D4_TVS_SUBCKT,
        f"V_surge n_s 0 EXP(0 {surge_v:g} 10n 1.2n 12n 45n)",
        "R_surge n_s vout_bnc 50",
        tvs,
        f"R9 vout_bnc vout_op {r9}",
        "V_vcc vcc 0 DC 12",
        ".model D_IC D(Is=10n Rs=1.5 N=1.5 Cjo=3p)",
        "D_ic vout_op vcc D_IC",
        "R_op vout_op 0 1k",
        ".tran 0.2n 120n", ".end",
    ]
    run_netlist(lines)
    t = get_vec("time") * 1e9
    vb, vop = get_vec("v(vout_bnc)"), get_vec("v(vout_op)")
    ir9 = (vb - vop) / r9
    return t, vb, vop, ir9


def main():
    n_mc = int(CFG["mc_runs"])
    seed = int(CFG["mc_seed"])
    surge_v = float(CFG["esd_surge_v"])
    print(f"[montecarlo] N={n_mc}, ESD surge={surge_v:g}V")
    bode, f3, pk, vpp = run_monte_carlo(n_mc, seed)
    print(f"  3MHz filter cutoff : {np.min(f3):.2f} - {np.max(f3):.2f} MHz (max peak {np.max(pk):+.2f} dB)")
    print(f"  6.2x 1MHz swing    : {np.min(vpp):.2f} - {np.max(vpp):.2f} Vpp")

    t_on, vb_on, vop_on, ir9_on = sim_esd(True, surge_v)
    t_off, vb_off, _, ir9_off = sim_esd(False, surge_v)
    print(f"  unprotected surge  : V(BNC)={np.max(vb_off):5.1f}V | I(op)={np.max(ir9_off)*1e3:.0f}mA")
    print(f"  CDSOD323 + R9      : V(BNC)={np.max(vb_on):5.2f}V | I(op)={np.max(ir9_on)*1e3:.1f}mA")

    xticks = [(1e4, "10k"), (1e5, "100k"), (1e6, "1M"), (3e6, "3M"), (1e7, "10M"), (1e8, "100M")]
    idx = np.arange(1, len(vpp) + 1, dtype=float)
    save_plot("montecarlo.png", "Monte Carlo Spread & CDSOD323-T15C ESD Clamp", [
        {"title": f"3MHz filter spread ({np.min(f3):.2f}-{np.max(f3):.2f} MHz, peak {np.max(pk):+.2f} dB)",
         "curves": bode[::-1], "x_log": True, "ylim": (-65, 6), "x_ticks": xticks, "y_ticks": [0, -3, -20, -40, -60]},
        {"title": f"6.2x 1MHz Vpp across {n_mc} boards ({np.min(vpp):.2f}-{np.max(vpp):.2f} Vpp)",
         "curves": [(idx, vpp, "Board Vpp", (217, 119, 6)),
                    (idx, np.full_like(idx, 10.0), "10.0 Vpp target", (220, 38, 38))], "ylim": (9.0, 12.5), "x_unit": ""},
        {"title": f"+{surge_v:g}V surge: unprotected ({np.max(vb_off):.0f}V) vs CDSOD323-T15C ({np.max(vb_on):.1f}V)",
         "curves": [(t_off, vb_off, "Unprotected V(BNC)", (220, 38, 38)),
                    (t_on, vb_on, "CDSOD323-T15C V(BNC)", (37, 99, 235)),
                    (t_on, vop_on, "Op-amp pin behind R9", (5, 150, 105))], "x_unit": " ns"},
    ])


if __name__ == "__main__":
    main()
