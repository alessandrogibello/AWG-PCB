"""DC-DC ripple filtering, LM1117MPX-3.3 ESR step check, and G6K relay drivers."""

import numpy as np
from common import (
    CFG, SCH, parse_float, AD8065_PESS, D4_TVS_SUBCKT, FERRITE_SUBCKT,
    run_netlist, get_vec, save_plot,
)


def sim_pdn_ripple(use_ferrite=True):
    v_rail = CFG["v_rail_pess"]
    c_ld = f"{CFG['c_load_pess_pf']:g}p"
    fb = ["X_fb3 u4_p_out vcc BLM18PG471", "X_fb2 u4_n_out vee BLM18PG471"] if use_ferrite else [
        "R_nf3 u4_p_out vcc 0.01", "R_nf2 u4_n_out vee 0.01"
    ]
    lines = [
        "* U4 DCWN06A-12 ripple (150kHz + 1.5MHz + 8MHz) -> FB2/FB3 -> 0805 caps -> AD8065",
        *AD8065_PESS, *D4_TVS_SUBCKT, *FERRITE_SUBCKT,
        f"V_p1 u4_p1 0 DC {v_rail} SIN({v_rail} 15m 150k)",
        "V_p2 u4_p2 u4_p1 SIN(0 25m 1.5Meg)",
        "V_p3 u4_p u4_p2 SIN(0 20m 8Meg)",
        f"V_n1 u4_n1 0 DC {-v_rail} SIN({-v_rail} 15m 150k)",
        "V_n2 u4_n2 u4_n1 SIN(0 22m 1.5Meg)",
        "V_n3 u4_n u4_n2 SIN(0 18m 8Meg)",
        "R_up u4_p u4_p_out 0.25", "R_un u4_n u4_n_out 0.25",
        *fb,
        "C_c7 vcc c7_m 3.5u", "R_c7 c7_m c7_l 0.015", "L_c7 c7_l 0 0.7n",
        "C_c11 vcc c11_m 90n", "R_c11 c11_m c11_l 0.025", "L_c11 c11_l 0 0.6n",
        "C_c6 vee c6_m 3.5u", "R_c6 c6_m c6_l 0.015", "L_c6 c6_l 0 0.7n",
        "C_c17 vee c17_m 90n", "R_c17 c17_m c17_l 0.025", "L_c17 c17_l 0 0.6n",
        "I_a 0 iouta DC 9.26m", "I_b 0 ioutb DC 9.26m",
        "R10 iouta 0 49.9", "R11 ioutb 0 49.9",
        "R1 iouta u3_inn 1k", "R3 ioutb u3_inp 1k",
        "R12 u3_inp 0 6.2k", "Rfb2 u3_inn vout_amp 6.2k", "C2 u3_inn vout_amp 1p",
        "X_u3 u3_inp u3_inn vcc vee vout_amp AD8065_PESS",
        "R9 vout_amp vout_bnc 49.9", "X_d4 vout_bnc 0 D_CDSOD323_T15C",
        f"R_ld vout_bnc 0 {CFG['r_load_hiz_ohm']:g}", f"C_ld vout_bnc 0 {c_ld}",
        ".tran 10n 20u", ".end",
    ]
    run_netlist(lines)
    t = get_vec("time") * 1e6
    m = t >= 6.0
    vcc = get_vec("v(vcc)")[m]
    bnc = get_vec("v(vout_bnc)")[m]
    return t[m], (vcc - np.mean(vcc)) * 1e3, (bnc - np.mean(bnc)) * 1e6


def sim_lm1117_step(c_out_val, esr_val):
    """Test LM1117MPX-3.3 transient stability with 1uF low-ESR MLCC vs 10uF 0.4-ohm ESR."""
    lines = [
        "* LM1117MPX-3.3 loop stability under 25mA -> 60mA DAC step",
        "V_in vin 0 DC 11.8",
        "E_ldo vref 0 value = { 3.30 }",
        "R_ol vref vmid 0.35",
        "L_ol vmid vout 0.8u",
        f"C_out vout c_esr {c_out_val}",
        f"R_esr c_esr 0 {esr_val}",
        "C_hf vout 0 200n",
        "I_load vout 0 PULSE(25m 65m 2u 20n 20n 10u 20u)",
        ".tran 10n 12u", ".end",
    ]
    run_netlist(lines)
    return get_vec("time") * 1e6, get_vec("v(vout)")


def sim_relay(pessimistic=True):
    r6 = parse_float(SCH["R6"]) * (1.01 if pessimistic else 1.0)
    r2 = parse_float(SCH["R2"]) * (0.99 if pessimistic else 1.0)
    vgpio = 3.10 if pessimistic else 3.30
    vcc12 = CFG["v_rail_pess"] if pessimistic else 12.00
    rcoil = 1440.0 * (1.10 if pessimistic else 1.0)
    vto = 2.45 if pessimistic else 2.00
    lines = [
        "* Relay Coil Driver + 1N4148W Flyback",
        ".model D1N4148 D(Is=2.52n Rs=0.65 N=1.752 Cjo=4p M=0.4 tt=20n BV=100)",
        f".model M2N7002 NMOS(Vto={vto} Kp=0.22 Rd=3.5 Rs=0.5 Cgs=25p Cgd=6p)",
        f"V12 vcc12 0 DC {vcc12}",
        f"Vgpio gpio 0 PULSE(0 {vgpio} 1m 25n 25n 9m 20m)",
        f"R6 gpio gate {r6}", f"R2 gate 0 {r2}",
        "M1 drain gate 0 0 M2N7002",
        f"Rcoil vcc12 mid {rcoil}", "Lcoil mid drain 120m", "C_c vcc12 drain 15p",
        "D1 drain vcc12 D1N4148",
        ".tran 5u 14m", ".end",
    ]
    run_netlist(lines)
    t = get_vec("time") * 1e3
    vd = get_vec("v(drain)")
    v_coil = vcc12 - float(np.min(vd[t > 5.0]))
    return t, vd, v_coil


def main():
    print("[power] PDN ripple, LM1117 step & relay drivers")
    t_fb, vcc_fb, bnc_fb = sim_pdn_ripple(True)
    t_no, vcc_no, bnc_no = sim_pdn_ripple(False)
    att = 20.0 * np.log10(np.ptp(vcc_no) / max(1e-9, np.ptp(vcc_fb)))
    print(f"  +12V ripple (no FB -> FB2/3) : {np.ptp(vcc_no):.2f} -> {np.ptp(vcc_fb):.2f} mVpp ({att:+.1f} dB)")
    print(f"  BNC ripple (6.2x)            : {np.ptp(bnc_no):.1f} -> {np.ptp(bnc_fb):.1f} uVpp")

    t_mlcc, v_mlcc = sim_lm1117_step("1u", "0.02")
    t_tant, v_tant = sim_lm1117_step("10u", "0.45")
    print(f"  LM1117 step ringing          : 1uF MLCC={np.ptp(v_mlcc)*1e3:.1f} mV | 10uF ESR={np.ptp(v_tant)*1e3:.1f} mV")

    t_rt, vd_rt, vc_t = sim_relay(False)
    t_rp, vd_rp, vc_p = sim_relay(True)
    print(f"  G6K coil (must-op >=9.60V)   : typ={vc_t:.2f}V | pess={vc_p:.2f}V | flyback={np.max(vd_rp):.2f}V")

    save_plot("power.png", "PDN Ripple, LM1117 Stability & Relay Drivers", [
        {"title": f"+12V ripple: no FB3 ({np.ptp(vcc_no):.1f}mV) vs BLM18PG471 ({np.ptp(vcc_fb):.2f}mV)",
         "curves": [(t_no, vcc_no, "No ferrite (mV)", (220, 38, 38)),
                    (t_fb, vcc_fb, "With FB3 (mV)", (37, 99, 235))], "x_unit": " us"},
        {"title": "LM1117MPX-3.3 step response (1uF MLCC vs 10uF 0.45-ohm ESR)",
         "curves": [(t_mlcc, v_mlcc, "1uF MLCC", (217, 119, 6)),
                    (t_tant, v_tant, "10uF ESR", (5, 150, 105))], "x_unit": " us"},
        {"title": f"2N7002 + 1N4148W relay flyback (pess V_coil={vc_p:.2f}V)",
         "curves": [(t_rt, vd_rt, "Typical V(drain)", (37, 99, 235)),
                    (t_rp, vd_rp, "Pessimistic V(drain)", (220, 38, 38))], "x_unit": " ms"},
    ])


if __name__ == "__main__":
    main()
