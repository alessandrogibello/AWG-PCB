"""AD8065 slew-rate rolloff, THD vs frequency, and 50-ohm output current clipping."""

import numpy as np
from common import CFG, build_analog_stage, get_dac_ifs_ma, run_netlist, get_vec, save_plot


def sim_sine(high_gain, f_mhz, r_load=None, pessimistic=True):
    f = f_mhz * 1e6
    period = 1.0 / f
    i_half = 0.5 * get_dac_ifs_ma(pessimistic=pessimistic) * 1e-3
    lines = build_analog_stage(
        f"SIN({i_half:.5e} {i_half:.5e} {f:.4e})",
        f"SIN({i_half:.5e} {-i_half:.5e} {f:.4e})",
        high_gain, False, f".tran {period/200:.4e} {5*period:.4e}",
        r_load=r_load, pessimistic=pessimistic,
    )
    run_netlist(lines)
    t = get_vec("time")
    v = get_vec("v(vout_probe)")
    v_ss = v[t >= 3 * period]
    t_ss = t[t >= 3 * period]
    vpp = float(np.ptp(v_ss))

    tu = np.linspace(t_ss[0], t_ss[-1], 512)
    vu = np.interp(tu, t_ss, v_ss) - np.mean(v_ss)
    fft = np.abs(np.fft.rfft(vu))
    f1 = fft[2]
    thd = 100.0 * float(np.sqrt(np.sum(fft[4::2] ** 2))) / f1 if f1 > 0 else 0.0
    return vpp, thd


def main():
    print("[slew] slew-rate and load limits")
    f_lo = np.array([1, 5, 10, 15, 20, 25, 30, 40], dtype=float)
    lo_typ, lo_pess, thd_lo = [], [], []
    for fm in f_lo:
        vt, _ = sim_sine(False, fm, None, pessimistic=False)
        vp, th = sim_sine(False, fm, None, pessimistic=True)
        lo_typ.append(vt); lo_pess.append(vp); thd_lo.append(th)
        print(f"  1x (10x probe) @ {fm:4.1f} MHz | typ={vt:4.2f}V | pess={vp:4.2f}V (THD={th:4.2f}%)")

    r_alt = f"{CFG['r_load_alt_ohm']:g}"
    f_hi = np.array([0.5, 1, 2, 3, 4, 5, 7, 10], dtype=float)
    hi_hiz, hi_50, thd_hi = [], [], []
    for fm in f_hi:
        vhz, th = sim_sine(True, fm, None, pessimistic=True)
        v50, th50 = sim_sine(True, fm, r_alt, pessimistic=True)
        hi_hiz.append(vhz); hi_50.append(v50); thd_hi.append(th)
        print(f"  6.2x (pess)    @ {fm:4.1f} MHz | probe={vhz:5.2f}V (THD={th:4.2f}%) | {r_alt}ohm={v50:4.2f}V (THD={th50:4.2f}%)")

    save_plot("slew.png", f"Slew-Rate & {r_alt}-Ohm Current Limits", [
        {"title": "Low Gain (1x, 10x probe): Vpp vs frequency",
         "curves": [(f_lo, np.array(lo_typ), "Typical", (37, 99, 235)),
                    (f_lo, np.array(lo_pess), "Pessimistic", (220, 38, 38))], "x_unit": " MHz"},
        {"title": f"High Gain (6.2x): 10x probe vs {r_alt}-ohm load",
         "curves": [(f_hi, np.array(hi_hiz), "10x probe", (5, 150, 105)),
                    (f_hi, np.array(hi_50), f"{r_alt}-ohm load", (217, 119, 6))], "x_unit": " MHz"},
        {"title": "Worst-case THD (%) vs frequency",
         "curves": [(f_lo, np.array(thd_lo), "Low Gain THD%", (37, 99, 235)),
                    (f_hi, np.array(thd_hi), "High Gain THD%", (220, 38, 38))], "x_unit": " MHz"},
    ])


if __name__ == "__main__":
    main()
