"""AC frequency response across all four relay modes and U3 -IN keepout impact."""

import numpy as np
from common import CFG, PCB, build_analog_stage, run_netlist, get_vec, save_plot


def run_ac(high_gain, filt_en, pessimistic=False, u3_keepout=None):
    lines = build_analog_stage(
        "DC 9.6m AC 1", "DC 9.6m AC -1",
        high_gain, filt_en, ".ac dec 100 10k 100Meg",
        pessimistic=pessimistic, u3_keepout=u3_keepout,
    )
    run_netlist(lines)
    freq = np.real(get_vec("frequency"))
    v = get_vec("v(vout_probe)")
    mag_db = 20.0 * np.log10(np.abs(v) / np.abs(v[0]))
    phase = np.unwrap(np.angle(v)) * 180.0 / np.pi
    phase -= phase[0]
    idx = np.where(mag_db <= -3.0)[0]
    f3db = freq[idx[0]] if len(idx) > 0 else np.nan
    return freq, mag_db, phase, f3db


def main():
    cases = [
        ("Low Gain (1x) + Bypass",      False, False, (37, 99, 235)),
        ("Low Gain (1x) + 3MHz Flt",    False, True,  (5, 150, 105)),
        ("High Gain (6.2x) + Bypass",   True,  False, (217, 119, 6)),
        ("High Gain (6.2x) + 3MHz Flt", True,  True,  (220, 38, 38)),
    ]

    typ_mag, pess_mag, ko_cmp = [], [], []
    print(f"[bode] {PCB['layers']}-layer, h={PCB['h_prepreg_mm']}mm")
    for label, hg, flt, col in cases:
        ft, mt, _, f3t = run_ac(hg, flt, pessimistic=False)
        fp, mp, _, f3p = run_ac(hg, flt, pessimistic=True)
        print(f"  {label:28s} | typ={f3t/1e6:5.2f}MHz ({np.max(mt):+4.2f}dB) | "
              f"pess={f3p/1e6:5.2f}MHz ({np.max(mp):+4.2f}dB)")
        typ_mag.append((ft, mt, f"{label} ({f3t/1e6:.2f}M)", col))
        pess_mag.append((fp, mp, f"{label} ({f3p/1e6:.2f}M)", col))

    f_ko, m_ko, _, f3_ko = run_ac(True, False, pessimistic=True, u3_keepout=True)
    f_nk, m_nk, _, f3_nk = run_ac(True, False, pessimistic=True, u3_keepout=False)
    print(f"  U3 -IN keepout (6.2x)        | with={f3_ko/1e6:.2f}MHz ({np.max(m_ko):+.2f}dB) | "
          f"without={f3_nk/1e6:.2f}MHz ({np.max(m_nk):+.2f}dB)")
    ko_cmp.append((f_ko, m_ko, f"With In1.Cu keepout ({f3_ko/1e6:.1f}M, {np.max(m_ko):+.1f}dB)", (5, 150, 105)))
    ko_cmp.append((f_nk, m_nk, f"No keepout ({f3_nk/1e6:.1f}M, {np.max(m_nk):+.1f}dB)", (220, 38, 38)))

    xticks = [(1e4, "10k"), (1e5, "100k"), (1e6, "1M"), (3e6, "3M"), (1e7, "10M"), (1e8, "100M")]
    save_plot("bode.png", "AC Frequency Response & U3 -IN Keepout", [
        {"title": f"Typical ({CFG['c_load_typ_pf']:g}pF)", "curves": typ_mag, "x_log": True, "ylim": (-70, 6), "x_ticks": xticks, "y_ticks": [0, -3, -20, -40, -60]},
        {"title": f"Pessimistic ({CFG['c_load_pess_pf']:g}pF)", "curves": pess_mag, "x_log": True, "ylim": (-70, 6), "x_ticks": xticks, "y_ticks": [0, -3, -20, -40, -60]},
        {"title": "High-Gain (6.2x) with vs without U3 -IN keepout", "curves": ko_cmp, "x_log": True, "ylim": (-20, 6), "x_ticks": xticks, "y_ticks": [3, 0, -3, -10, -20]},
    ])


if __name__ == "__main__":
    main()
