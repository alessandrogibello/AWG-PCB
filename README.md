# AWG-PCB

4-layer Arbitrary Waveform Generator PCB for the Digilent Nexys A7 FPGA, using a 12-bit parallel DAC (ISL5857) clocked at 100 MHz.

![PCB 3D Render](docs/pcb_top.png)

## Signal Path

```mermaid
flowchart LR
    FPGA["Nexys A7 FPGA<br/>PMOD"] -->|"12-bit data + CLK"| DAC["12-bit DAC"]
    DAC --> AMP["Differential Amplifier <br/>1x / 6.2x"]
    AMP --> FILT["3rd-Order Sallen-Key<br/>Filter"] --> MUX["Filter or Bypass<br/>Relay"]
    AMP -->|"Bypass"| MUX
    MUX --> OUT["50 Ω + ESD<br/>BNC Output"]
    FPGA -.->|"Gain Select"| AMP
    FPGA -.->|"Filter Enable"| MUX
```

## Simulated Specifications

All numbers below are from `ngspice` simulations which can be found under `sim/`. A 10x probe load was used, and both typical and pessimistic corner cases were tested.

| Parameter | Typical | Pessimistic Margin | Notes |
| :--- | :--- | :--- | :--- |
| Sample rate | 100 MS/s | 100 MS/s | |
| Low-gain (`1x`) `-3 dB` BW | 52.5 MHz | 43.7 MHz | Filter bypass mode, `~1.8 Vpp` swing |
| High-gain (`6.2x`) `-3 dB` BW | 14.5 MHz | 12.3 MHz | |
| High-gain (`6.2x`) swing (Hi-Z) | ~10.8 Vpp | 10.76 Vpp | `10.78–11.59 Vpp` across `N = 25` Monte Carlo |
| High-gain (`6.2x`) swing (`50 Ω`) | — | ~3.46 Vpp | The output is current limited by AD8065 |

## Design Notes

The ground plane is cleared under the `U3` inverting node to cut pad to plane capacitance and preserve phase margin. 
In order to attenuate switching noise, ferrite beads are used before the analog rails. At the BNC output, a 49.9 Ω series resistor handles source termination and surge current limiting behind a low-capacitance TVS diode so ESD protection does not impact bandwidth.

## Documentation

- [docs/AWG-schematic.pdf](docs/AWG-schematic.pdf)
- [Releases](../../releases)

To generate Gerbers, BOM, CPL, schematic PDF, and 3D renders locally:

```bash
python scripts/export_fab.py v1.0
```

## Verification

The `sim/` directory contains an `ngspice` verification suite that reads live component values and netlists directly from `AWG.kicad_sch` and `AWG.kicad_pcb`:

```bash
python sim/run.py
python sim/run.py --list
python sim/run.py --load-r 75 --mc-runs 50 --tests 1 2 5
```

| Script | What it checks |
| :--- | :--- |
| `sim/bode.py` | AC Bode response across all 4 relay modes and `U3 -IN` keepout |
| `sim/slew.py` | Slew-rate roll-off, THD vs. frequency, and `50 Ω` current clipping |
| `sim/clock.py` | `100 MHz` PMOD clock integrity into `U1` and full-scale DAC step |
| `sim/power.py` | DC-DC ripple filtering, `LM1117` step response, and relay drivers |
| `sim/montecarlo.py` | `N = 25` component tolerance sweep and `150 V` BNC ESD clamp |
| `sim/netlist_check.py` | Live `kicad-cli` schematic netlist and 4-layer PCB sync check |
| `sim/end_to_end.py` | End-to-end SPICE run from PMOD (`J2`/`J3`) to BNC (`J5`) using the exported KiCad netlist |
