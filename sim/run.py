"""Run the AWG-PCB simulation suite.

Edit CONFIG for default parameters, or override them on the command line:
  python sim/run.py --list
  python sim/run.py --load-r 75 --mc-runs 50 --tests 1 2 5
"""

import argparse
import json
import os
import subprocess
import sys
import time

CONFIG = {
    "r_load_hiz_ohm": 10e6,   # 10x scope probe DC resistance
    "c_load_typ_pf": 12.0,    # 10x probe input capacitance
    "c_load_pess_pf": 18.0,   # probe + BNC adapter margin
    "r_load_alt_ohm": 50.0,   # alternate load for slew/current test
    "v_rail_pess": 11.76,     # -2% analog rail droop
    "u3_keepout": True,       # In1.Cu ground keepout under U3 -IN
    "r7_alt_ohm": 0.01,       # alternate R7 value for clock comparison
    "mc_runs": 25,
    "mc_seed": 42,
    "esd_surge_v": 150.0,
    "save_plots": True,
    "out_dir": "",
    "kicad_bin": "",
}

TESTS = [
    (1, "bode.py",          "AC Bode & keepout"),
    (2, "slew.py",          "Slew & load limits"),
    (3, "clock.py",         "100 MHz clock & step"),
    (4, "power.py",         "PDN, LDO & relays"),
    (5, "montecarlo.py",    "Monte Carlo & ESD"),
    (6, "netlist_check.py", "Netlist & PCB check"),
    (7, "end_to_end.py",    "Pmod-to-BNC netlist"),
]


def find_python(kicad_bin):
    """Use current Python if ngspice deps exist; otherwise use KiCad's bundled Python."""
    try:
        import numpy  # noqa: F401
        import PIL    # noqa: F401
        return sys.executable
    except ImportError:
        pass
    candidates = []
    if kicad_bin:
        candidates.append(os.path.join(kicad_bin, "python.exe" if sys.platform == "win32" else "python3"))
    if sys.platform == "win32":
        for ver in ("10.0", "9.0", "8.0"):
            candidates.append(rf"C:\Program Files\KiCad\{ver}\bin\python.exe")
    for p in candidates:
        if os.path.exists(p):
            return p
    return sys.executable


def parse_args():
    p = argparse.ArgumentParser(description="AWG-PCB 4-Layer Hardware Verification Runner")
    p.add_argument("--tests", type=int, nargs="+", metavar="N", help="Run only test IDs (e.g. --tests 1 2 5)")
    p.add_argument("--list", action="store_true", help="List available tests and current CONFIG, then exit")
    p.add_argument("--load-hiz", type=float, dest="r_load_hiz_ohm", help="10x probe / Hi-Z resistance (ohms)")
    p.add_argument("--c-load-typ", type=float, dest="c_load_typ_pf", help="Typical probe capacitance (pF)")
    p.add_argument("--c-load-pess", type=float, dest="c_load_pess_pf", help="Pessimistic probe capacitance (pF)")
    p.add_argument("--load-r", type=float, dest="r_load_alt_ohm", help="Alternate load resistance in Test 02 (ohms)")
    p.add_argument("--v-rail-pess", type=float, dest="v_rail_pess", help="Pessimistic +/- rail voltage (V)")
    p.add_argument("--no-u3-keepout", action="store_false", dest="u3_keepout", default=None, help="Disable U3 -IN keepout")
    p.add_argument("--r7-alt", type=float, dest="r7_alt_ohm", help="Alternate R7 clock resistor in Test 03 (ohms)")
    p.add_argument("--mc-runs", type=int, dest="mc_runs", help="Monte Carlo board count in Test 05")
    p.add_argument("--mc-seed", type=int, dest="mc_seed", help="Monte Carlo RNG seed")
    p.add_argument("--esd-surge", type=float, dest="esd_surge_v", help="ESD surge voltage in Test 05 (V)")
    p.add_argument("--no-plots", action="store_false", dest="save_plots", default=None, help="Skip writing PNG plots")
    p.add_argument("--out-dir", type=str, dest="out_dir", help="Directory for output PNG plots")
    p.add_argument("--kicad-bin", type=str, dest="kicad_bin", help="Override KiCad bin/ directory")
    return p.parse_args()


def main():
    args = parse_args()
    cfg = dict(CONFIG)
    for k in CONFIG:
        v = getattr(args, k, None)
        if v is not None:
            cfg[k] = v

    if args.list:
        print("Available tests:")
        for tid, script, desc in TESTS:
            print(f"  {tid}: {script:32s} - {desc}")
        print("\nActive CONFIG:")
        print(json.dumps(cfg, indent=2))
        return 0

    selected = [t for t in TESTS if not args.tests or t[0] in args.tests]
    if not selected:
        print("No matching tests selected.", file=sys.stderr)
        return 2

    sim_dir = os.path.dirname(os.path.abspath(__file__))
    py = find_python(cfg["kicad_bin"])
    env = os.environ.copy()
    env["AWG_SIM_CONFIG"] = json.dumps(cfg)

    print(f"AWG-PCB Verification Suite ({len(selected)} tests) | Python: {py}")
    results = []
    t_total = time.perf_counter()

    for tid, script, desc in selected:
        t0 = time.perf_counter()
        rc = subprocess.run([py, os.path.join(sim_dir, script)], env=env).returncode
        dt = time.perf_counter() - t0
        results.append((tid, desc, rc == 0, dt))
        print()

    print("=== SUMMARY ===")
    for tid, desc, ok, dt in results:
        status = "PASS" if ok else "FAIL"
        print(f"  [{status}] Test {tid:02d}: {desc:28s} ({dt:.2f}s)")
    print(f"Total time: {time.perf_counter() - t_total:.2f}s")
    return 0 if all(ok for _, _, ok, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
