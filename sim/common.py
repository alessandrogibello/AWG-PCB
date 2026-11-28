"""ngspice wrapper, KiCad schematic/PCB parser, component models, and PNG plotter."""

import ctypes
import json
import math
import os
import re
import shutil
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULT_CFG = {
    "r_load_hiz_ohm": 10e6,
    "c_load_typ_pf": 12.0,
    "c_load_pess_pf": 18.0,
    "r_load_alt_ohm": 50.0,
    "v_rail_pess": 11.76,
    "u3_keepout": True,
    "r7_alt_ohm": 0.01,
    "mc_runs": 25,
    "mc_seed": 42,
    "esd_surge_v": 150.0,
    "save_plots": True,
    "out_dir": "",
    "kicad_bin": "",
}

CFG = dict(DEFAULT_CFG)
if os.environ.get("AWG_SIM_CONFIG"):
    CFG.update(json.loads(os.environ["AWG_SIM_CONFIG"]))


def find_kicad_bin():
    if CFG.get("kicad_bin") and os.path.isdir(CFG["kicad_bin"]):
        return CFG["kicad_bin"]
    if sys.platform == "win32":
        for ver in ("10.0", "9.0", "8.0"):
            p = rf"C:\Program Files\KiCad\{ver}\bin"
            if os.path.isdir(p):
                return p
    elif sys.platform == "darwin":
        p = "/Applications/KiCad/KiCad.app/Contents/MacOS"
        if os.path.isdir(p):
            return p
    cli = shutil.which("kicad-cli")
    return os.path.dirname(cli) if cli else ""


def find_kicad_cli():
    kbin = find_kicad_bin()
    exe = "kicad-cli.exe" if sys.platform == "win32" else "kicad-cli"
    if kbin and os.path.exists(os.path.join(kbin, exe)):
        return os.path.join(kbin, exe)
    return shutil.which("kicad-cli") or exe


KICAD_BIN = find_kicad_bin()


def _norm_val(v):
    v = v.strip().replace("Ω", "").replace("ohm", "").replace("OHM", "")
    v = v.replace("µ", "u").replace(" ", "")
    return re.sub(r"[Ff]$", "", v)


def parse_float(val_str):
    s = _norm_val(str(val_str))
    mults = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "Meg": 1e6, "MEG": 1e6, "G": 1e9}
    for sfx, mult in mults.items():
        if s.endswith(sfx):
            return float(s[:-len(sfx)]) * mult
    return float(s)


def load_schematic_values():
    """Read live component values from AWG.kicad_sch."""
    path = os.path.join(ROOT, "AWG.kicad_sch")
    sch = open(path, encoding="utf-8").read()
    vals = {}
    for blk in sch.split("\n\t(symbol\n")[1:]:
        mr = re.search(r'\(property "Reference" "([^"]+)"', blk)
        mv = re.search(r'\(property "Value" "([^"]+)"', blk)
        if mr and mv and mr.group(1) not in vals:
            vals[mr.group(1)] = _norm_val(mv.group(1))
    return vals


def load_pcb_info():
    """Extract stackup layer count, F.Cu-to-In1 height, and via count from AWG.kicad_pcb."""
    path = os.path.join(ROOT, "AWG.kicad_pcb")
    if not os.path.exists(path):
        return {"layers": 4, "h_prepreg_mm": 0.1, "er": 4.05, "vias": 0}
    pcb = open(path, encoding="utf-8").read()
    has_in1 = '(4 "In1.Cu"' in pcb or '"In1.Cu"' in pcb.split("(setup")[0]
    layers = 4 if has_in1 else 2
    m_h = re.search(r'\(layer "dielectric 1".*?\(thickness ([\d.]+)\).*?\(epsilon_r ([\d.]+)\)', pcb, re.S)
    h_mm = float(m_h.group(1)) if m_h else (0.1 if layers == 4 else 1.5)
    er = float(m_h.group(2)) if m_h else 4.05
    vias = len(re.findall(r"\n\t\(via\s", pcb))
    return {"layers": layers, "h_prepreg_mm": h_mm, "er": er, "vias": vias}


SCH = load_schematic_values()
PCB = load_pcb_info()


# Component subcircuits (matched to BOM + 4-layer parasitics)

# D4: Bourns CDSOD323-T15C (15V bidirectional TVS, Cj = 3.0 pF, SOD-323)
D4_TVS_SUBCKT = [
    ".subckt D_CDSOD323_T15C a b",
    ".model DTVS_LEG D(Is=0.8n Rs=0.45 N=1.5 Cjo=3.0p M=0.35 Vj=0.7 BV=16.7 IBV=1m)",
    "L_pkg a a_int 0.7n",
    "D_a a_int mid DTVS_LEG",
    "D_b b mid DTVS_LEG",
    "R_leak a_int b 500Meg",
    ".ends D_CDSOD323_T15C",
]

# FB1, FB2, FB3: Murata BLM18PG471SN1D (470 ohm @ 100 MHz, 0.20 ohm DC, 0603)
FERRITE_SUBCKT = [
    ".subckt BLM18PG471 p1 p2",
    "R_dc p1 mid 0.20",
    "L_fb mid p2 0.75u",
    "R_ac mid p2 470",
    "C_par p1 p2 0.15p",
    ".ends BLM18PG471",
]

# K1, K2: Omron G6K-2F-Y DC12 DPDT relay contact (~40 dB isolation @ 100 MHz)
RELAY_SUBCKT = [
    ".subckt G6K_ON_NO com no nc",
    "R_on com no_int 0.10",
    "L_on no_int no 1.8n",
    "R_off com nc 1G",
    "C_open com nc 0.25p",
    "C_cross no nc 0.18p",
    "C_gnd com 0 0.45p",
    ".ends G6K_ON_NO",
    ".subckt G6K_ON_NC com no nc",
    "R_on com nc_int 0.10",
    "L_on nc_int nc 1.8n",
    "R_off com no 1G",
    "C_open com no 0.25p",
    "C_cross no nc 0.18p",
    "C_gnd com 0 0.45p",
    ".ends G6K_ON_NC",
]

# U3, U6: Analog Devices AD8065ARZ (Typical: 145 MHz GBW, 180 V/us, 45 mA)
AD8065_TYP = [
    ".subckt AD8065 inp inn vcc vee out",
    "V_os inp_os inp DC 0.4m",
    "I_bp inp 0 DC 6p",
    "I_bn inn 0 DC 6p",
    "Cin_p inp 0 2.1p",
    "Cin_n inn 0 2.1p",
    "Cin_d inp_os inn 4.5p",
    "E_err inp_eff inp_os value = { 3.16e-5 * 0.5*(V(inp)+V(inn)) + 5e-5 * ((V(vcc)-12) + (V(vee)+12)) }",
    "G_slew 0 n_p1 value = { 19.76u * tanh( (V(inp_eff)-V(inn)) * 1e5 / (19.76u * 1e9) ) }",
    "R_p1 n_p1 0 1.78G",
    "C_p1 n_p1 0 0.1098p",
    "E_p2 n_p2_in 0 n_p1 0 1.0",
    "R_p2 n_p2_in n_p2 1k",
    "C_p2 n_p2 0 0.723p",
    "E_clamp n_int 0 value = { 0.5*(V(vcc)+V(vee)) + (0.5*(V(vcc)-V(vee)) - 0.5) * tanh( (V(n_p2) - 0.5*(V(vcc)+V(vee))) / max(1.0, 0.5*(V(vcc)-V(vee)) - 0.5) ) }",
    "G_out n_int out_s value = { 0.045 * tanh((V(n_int) - V(out_s)) / (0.045 * 1.0)) }",
    "R_bleed out_s 0 100Meg",
    "V_isense out_s out DC 0",
    "I_q vcc vee DC 6.4m",
    "G_ivcc vcc 0 value = { max(0, I(V_isense)) }",
    "G_ivee 0 vee value = { max(0, -I(V_isense)) }",
    ".ends AD8065",
]

# Worst-case design margin corner (~20% derated GBW/slew, 35 mA Iout limit, higher Cin)
AD8065_PESS = [
    ".subckt AD8065_PESS inp inn vcc vee out",
    "V_os inp_os inp DC 1.5m",
    "I_bp inp 0 DC 50p",
    "I_bn inn 0 DC 50p",
    "Cin_p inp 0 2.8p",
    "Cin_n inn 0 2.8p",
    "Cin_d inp_os inn 5.5p",
    "E_err inp_eff inp_os value = { 1.0e-4 * 0.5*(V(inp)+V(inn)) + 1.26e-4 * ((V(vcc)-12) + (V(vee)+12)) }",
    "G_slew 0 n_p1 value = { 15.92u * tanh( (V(inp_eff)-V(inn)) * 7.93e4 / (15.92u * 1e9) ) }",
    "R_p1 n_p1 0 1.0G",
    "C_p1 n_p1 0 0.1098p",
    "E_p2 n_p2_in 0 n_p1 0 1.0",
    "R_p2 n_p2_in n_p2 1k",
    "C_p2 n_p2 0 0.965p",
    "E_clamp n_int 0 value = { 0.5*(V(vcc)+V(vee)) + (0.5*(V(vcc)-V(vee)) - 0.85) * tanh( (V(n_p2) - 0.5*(V(vcc)+V(vee))) / max(1.0, 0.5*(V(vcc)-V(vee)) - 0.85) ) }",
    "G_out n_int out_s value = { 0.035 * tanh((V(n_int) - V(out_s)) / (0.035 * 1.25)) }",
    "R_bleed out_s 0 100Meg",
    "V_isense out_s out DC 0",
    "I_q vcc vee DC 6.8m",
    "G_ivcc vcc 0 value = { max(0, I(V_isense)) }",
    "G_ivee 0 vee value = { max(0, -I(V_isense)) }",
    ".ends AD8065_PESS",
]


def get_dac_ifs_ma(pessimistic=False):
    """I_OUTFS = 32 * V_FSADJ / R8. Typical V_FSADJ=1.20V, pessimistic -2.5% & R8 +1%."""
    r8 = parse_float(SCH.get("R8", "2k"))
    if pessimistic:
        return (32.0 * 1.17 / (r8 * 1.01)) * 1e3
    return (32.0 * 1.20 / r8) * 1e3


def build_analog_stage(src_a, src_b, high_gain, filt_en, analysis_cmd,
                       r_load=None, c_load=None, pessimistic=False,
                       u3_keepout=None, val_overrides=None):
    """
    Build SPICE netlist from live AWG.kicad_sch + 4-layer PCB parasitics:
      - 0805 passives (35V 4.7uF X7R derated to ~3.5uF @ 12V bias + 0.8nH ESL)
      - U3 -IN keepout: 0.7pF typ / 1.2pF pess (vs 2.0pF/2.6pF without In1.Cu keepout)
      - D4 CDSOD323-T15C (3.0pF), FB2/FB3 BLM18PG471, G6K-2F-Y relay contacts
    """
    vmap = dict(SCH)
    if val_overrides:
        vmap.update(val_overrides)

    if r_load is None:
        r_load = f"{CFG['r_load_hiz_ohm']:g}"
    if c_load is None:
        c_load = f"{CFG['c_load_pess_pf'] if pessimistic else CFG['c_load_typ_pf']:g}p"
    if u3_keepout is None:
        u3_keepout = bool(CFG["u3_keepout"])

    op_sub = AD8065_PESS if pessimistic else AD8065_TYP
    op_name = "AD8065_PESS" if pessimistic else "AD8065"
    k1_model = "G6K_ON_NO" if high_gain else "G6K_ON_NC"
    k2_model = "G6K_ON_NC" if filt_en else "G6K_ON_NO"

    v_rail = CFG["v_rail_pess"] if pessimistic else 12.00
    c_pad = "0.22p" if pessimistic else "0.15p"
    c_dac = "6.0p" if pessimistic else "4.8p"
    if u3_keepout:
        c_sum = "1.2p" if pessimistic else "0.7p"
    else:
        c_sum = "2.6p" if pessimistic else "2.0p"

    def rv(key, pscale=1.0):
        return f"{parse_float(vmap[key]) * (pscale if pessimistic else 1.0):.6g}"

    def cv(key, pscale=1.0, padd=0.0):
        return f"{parse_float(vmap[key]) * (pscale if pessimistic else 1.0) + (padd if pessimistic else 0.0):.6g}"

    return [
        "* AWG-PCB 4-Layer Hardware Netlist",
        *op_sub,
        *D4_TVS_SUBCKT,
        *FERRITE_SUBCKT,
        *RELAY_SUBCKT,
        f"V_u4_p u4_p 0 DC {v_rail}",
        f"V_u4_n u4_n 0 DC {-v_rail}",
        "R_u4_p u4_p u4_p_out 0.25",
        "R_u4_n u4_n u4_n_out 0.25",
        "X_fb3 u4_p_out vcc BLM18PG471",
        "X_fb2 u4_n_out vee BLM18PG471",
        "* 0805 35V 4.7uF X7R (~3.5uF @ 12V) + 100nF decoupling",
        "C_c7 vcc c7_e 3.5u", "R_c7 c7_e 0 0.015",
        "C_c11 vcc c11_e 90n", "R_c11 c11_e 0 0.025",
        "C_c6 vee c6_e 3.5u", "R_c6 c6_e 0 0.015",
        "C_c17 vee c17_e 90n", "R_c17 c17_e 0 0.025",
        "C_c9 vcc c9_e 3.5u", "R_c9 c9_e 0 0.015",
        "C_c18 vcc c18_e 90n", "R_c18 c18_e 0 0.025",
        "C_c10 vee c10_e 3.5u", "R_c10 c10_e 0 0.015",
        "C_c19 vee c19_e 90n", "R_c19 c19_e 0 0.025",
        f"I_a 0 iouta {src_a}",
        f"I_b 0 ioutb {src_b}",
        "R_dac_a iouta 0 100k", f"C_dac_a iouta 0 {c_dac}",
        "R_dac_b ioutb 0 100k", f"C_dac_b ioutb 0 {c_dac}",
        f"R10 iouta 0 {rv('R10', 0.99)}",
        f"R11 ioutb 0 {rv('R11', 1.01)}",
        f"R1 iouta u3_inn {rv('R1', 1.01)}", f"C_p_r1 iouta u3_inn {c_pad}",
        f"R3 ioutb u3_inp {rv('R3', 0.99)}", f"C_p_r3 ioutb u3_inp {c_pad}",
        f"C_sum u3_inn 0 {c_sum}",
        "C_inp u3_inp 0 0.7p",
        f"Rfb1 u3_inn fb_lo {rv('Rfb1', 0.99)}",
        f"C1 u3_inn fb_lo {cv('C1', 1.0, 0.25e-12)}",
        f"Rfb2 u3_inn fb_hi {rv('Rfb2', 0.99)}",
        f"C2 u3_inn fb_hi {cv('C2', 1.0, 0.25e-12)}",
        f"R4 u3_inp g_lo {rv('R4', 1.01)}", f"C_p_r4 u3_inp g_lo {c_pad}",
        f"R12 u3_inp g_hi {rv('R12', 1.01)}", f"C_p_r12 u3_inp g_hi {c_pad}",
        f"X_k1a vout_amp fb_hi fb_lo {k1_model}",
        f"X_k1b 0 g_hi g_lo {k1_model}",
        f"X_u3 u3_inp u3_inn vcc vee vout_amp {op_name}",
        f"R16 vout_amp sk1 {rv('R16', 1.01)}",
        f"C21 sk1 0 {cv('C21', 1.05)}",
        f"R15 sk1 sk2 {rv('R15', 1.01)}",
        f"C20 sk2 vout_filt {cv('C20', 1.05)}",
        f"R14 sk2 u6_inp {rv('R14', 1.01)}",
        f"C22 u6_inp 0 {cv('C22', 1.05)}",
        f"X_u6 u6_inp vout_filt vcc vee vout_filt {op_name}",
        f"X_k2 vout_out vout_amp vout_filt {k2_model}",
        f"R9 vout_out vout_bnc {rv('R9', 1.01)}",
        "X_d4 vout_bnc 0 D_CDSOD323_T15C",
        "C_bnc vout_bnc 0 1.0p",
        "L_probe vout_bnc vout_probe 10n",
        f"R_load vout_probe 0 {r_load}",
        f"C_cable vout_probe 0 {c_load}",
        analysis_cmd,
        ".end",
    ]


# ngspice C API bindings

def _load_ngspice():
    if sys.platform == "win32":
        if KICAD_BIN and os.path.isdir(KICAD_BIN):
            os.add_dll_directory(KICAD_BIN)
            dll = os.path.join(KICAD_BIN, "ngspice.dll")
            if os.path.exists(dll):
                return ctypes.CDLL(dll)
        return ctypes.CDLL("ngspice.dll")
    if sys.platform == "darwin":
        candidates = [
            os.path.join(KICAD_BIN, "..", "Frameworks", "libngspice.0.dylib"),
            "/opt/homebrew/lib/libngspice.dylib",
            "libngspice.dylib",
        ]
    else:
        candidates = ["libngspice.so.0", "libngspice.so"]
    for cand in candidates:
        try:
            return ctypes.CDLL(cand)
        except OSError:
            continue
    raise OSError("Could not locate ngspice shared library (ngspice.dll / libngspice)")


_ng = _load_ngspice()
_SendChar = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
_SendStat = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
_ControlledExit = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_bool, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)
_logs = []

@_SendChar
def _cb_char(msg, ident, userdata):
    _logs.append(msg.decode(errors="replace"))
    return 0

@_SendStat
def _cb_stat(msg, ident, userdata):
    return 0

@_ControlledExit
def _cb_exit(status, immediate, quit_exit, ident, userdata):
    return 0

_ng.ngSpice_Init(_cb_char, _cb_stat, _cb_exit, None, None, None, None)

class _Complex(ctypes.Structure):
    _fields_ = [("real", ctypes.c_double), ("imag", ctypes.c_double)]

class _VectorInfo(ctypes.Structure):
    _fields_ = [
        ("v_name", ctypes.c_char_p),
        ("v_type", ctypes.c_int),
        ("v_flags", ctypes.c_short),
        ("v_realdata", ctypes.POINTER(ctypes.c_double)),
        ("v_compdata", ctypes.POINTER(_Complex)),
        ("v_length", ctypes.c_int),
    ]

_ng.ngGet_Vec_Info.argtypes = [ctypes.c_char_p]
_ng.ngGet_Vec_Info.restype = ctypes.POINTER(_VectorInfo)
_ng.ngSpice_Command.argtypes = [ctypes.c_char_p]
_ng.ngSpice_Command.restype = ctypes.c_int
_ng.ngSpice_Circ.argtypes = [ctypes.POINTER(ctypes.c_char_p)]
_ng.ngSpice_Circ.restype = ctypes.c_int


def run_netlist(lines):
    _logs.clear()
    _ng.ngSpice_Command(b"destroy all")
    _ng.ngSpice_Command(b"remcirc")
    c_lines = (ctypes.c_char_p * (len(lines) + 1))()
    for i, line in enumerate(lines):
        c_lines[i] = line.encode()
    c_lines[len(lines)] = None
    if _ng.ngSpice_Circ(c_lines) != 0:
        raise RuntimeError("ngSpice_Circ failed:\n" + "\n".join(_logs))
    if _ng.ngSpice_Command(b"run") != 0:
        raise RuntimeError("ngspice run failed:\n" + "\n".join(_logs))


def get_vec(name):
    ptr = _ng.ngGet_Vec_Info(name.encode())
    if not ptr:
        raise RuntimeError(f"ngspice vector '{name}' not found:\n" + "\n".join(_logs))
    vi = ptr.contents
    n = vi.v_length
    if vi.v_realdata:
        return np.ctypeslib.as_array(vi.v_realdata, shape=(n,)).copy()
    if vi.v_compdata:
        arr = np.ctypeslib.as_array(vi.v_compdata, shape=(n,))
        return np.array([c["real"] + 1j * c["imag"] for c in arr])
    raise RuntimeError(f"ngspice vector '{name}' has no data (tran/ac failed):\n" + "\n".join(_logs))


# Minimal PIL plotter

def _font(size):
    for p in (
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
    ):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def save_plot(filename, title, panels):
    if not CFG.get("save_plots", True):
        return
    ft, fs, fk = _font(18), _font(15), _font(12)
    w, ph, gap = 1120, 230, 85
    h = 75 + len(panels) * (ph + gap)
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((70, 14), title, fill=(17, 24, 39), font=ft)

    for idx, p in enumerate(panels):
        x0, y0, pw = 70, 70 + idx * (ph + gap), 990
        draw.rectangle([x0, y0, x0 + pw, y0 + ph], fill=(250, 251, 252), outline=(180, 188, 200), width=1)
        draw.text((x0, y0 - 24), p["title"], fill=(17, 24, 39), font=fs)

        x_log = p.get("x_log", False)
        all_x = np.concatenate([c[0] for c in p["curves"]])
        all_y = np.concatenate([c[1] for c in p["curves"]])
        xmin, xmax = float(np.min(all_x)), float(np.max(all_x))
        if x_log:
            xmin, xmax = math.log10(xmin), math.log10(xmax)
        ymin, ymax = p.get("ylim") or (float(np.min(all_y)) * 1.12 - 0.3, float(np.max(all_y)) * 1.12 + 0.3)

        y_ticks = p.get("y_ticks")
        if y_ticks is None:
            step = max(0.5, round((ymax - ymin) / 4.0, 1))
            y_ticks = np.arange(math.ceil(ymin / step) * step, ymax + 1e-9, step)
        for yv in y_ticks:
            if ymin <= yv <= ymax:
                gy = y0 + int((ymax - yv) / (ymax - ymin) * ph)
                draw.line([x0, gy, x0 + pw, gy], fill=(209, 213, 219) if abs(yv) < 1e-6 else (229, 231, 235))
                draw.text((x0 - 56, gy - 8), f"{yv:g}", fill=(75, 85, 99), font=fk)

        x_ticks = p.get("x_ticks") or [(v, f"{v:g}{p.get('x_unit', '')}") for v in np.linspace(xmin, xmax, 5)]
        for xv, lbl in x_ticks:
            xx = math.log10(xv) if x_log else xv
            if xmin <= xx <= xmax:
                gx = x0 + int((xx - xmin) / (xmax - xmin) * pw)
                draw.line([gx, y0, gx, y0 + ph], fill=(229, 231, 235))
                draw.text((gx - 16, y0 + ph + 6), lbl, fill=(75, 85, 99), font=fk)

        labeled = []
        for x_arr, y_arr, lbl, col in p["curves"]:
            pts = []
            for xv, yv in zip(x_arr, y_arr):
                xx = math.log10(xv) if x_log else xv
                px = x0 + int((xx - xmin) / (xmax - xmin) * pw)
                yc = max(ymin, min(ymax, float(yv)))
                py = y0 + int((ymax - yc) / (ymax - ymin) * ph)
                pts.append((px, py))
            if len(pts) > 1:
                draw.line(pts, fill=col, width=2)
            if lbl:
                labeled.append((lbl, col))

        if labeled:
            pos = p.get("legend_pos", "bottom_left" if x_log else "top_right")
            bw, bh = 285, 10 + len(labeled) * 18
            bx0 = x0 + 12 if pos == "bottom_left" else x0 + pw - bw - 10
            by0 = y0 + ph - bh - 10 if pos == "bottom_left" else y0 + 10
            draw.rectangle([bx0, by0, bx0 + bw, by0 + bh], fill=(255, 255, 255), outline=(209, 213, 219))
            for li, (lbl, col) in enumerate(labeled):
                ly = by0 + 5 + li * 18
                draw.rectangle([bx0 + 8, ly + 4, bx0 + 22, ly + 12], fill=col)
                draw.text((bx0 + 28, ly), lbl, fill=(31, 41, 55), font=fk)

    out_dir = CFG.get("out_dir") or os.path.dirname(__file__)
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, filename)
    with open(out_path, "wb") as f:
        img.save(f, "PNG")
    print(f"  Saved {out_path}")
