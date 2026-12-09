# 1.250 V Ultra-Low-Noise Curvature-Compensated SiGe HBT Bandgap Reference (IHP SG13G2, VACASK)

## Overview & Pin Interface

Implement a precision `1.250 V` bandgap voltage reference in IHP SG13G2 SiGe BiCMOS as `/app/circuit.sim` with top-level subcircuit:

```
subckt voltage_ref (vin vss vout nr en)
```

| Pin | Direction | Description |
|-----|-----------|-------------|
| `vin` | Supply | Positive power supply (`2.5 V` to `3.3 V` nominal operating range; regulated down to `1.80 V` low-dropout) |
| `vss` | Ground | Ground reference and p-substrate return (connected to testbench node `0`) |
| `vout` | Output | Regulated `1.250 V` buffered reference output, capable of sourcing `+5 mA` and sinking `-5 mA` across `0 pF` to `1 µF` zero-ESR capacitive loads |
| `nr` | Bypass | Noise-reduction filter pin; external `C_NR = 100 nF` to `vss` forms a low-pass RC filter attenuating bandgap core noise before the output buffer |
| `en` | Input | Active-high enable pin driven through a finite `10 kΩ` series resistance (`en = vin` active, `en = 0 V` shutdown) |

## Test Harness & Power Metering

- The supply `vdd (vin 0)` and enable driver `vensrc (ensrc 0)` through `ren (ensrc en) r=10k` are both metered:
  `I_total = I(vin) + I(en) = -vdd:flow(br) - vensrc:flow(br)`.
- External passives: `C_NR = 100 nF` on `nr` (opened to `0` for `NR`-attenuation verification), `C_L = 10 nF` nominal on `vout` (swept across `{0 pF, 100 pF, 10 nF, 1 µF}` zero-ESR during stability/load-step transients).
- Process corners: all five IHP SG13G2 corners `tt`, `ss`, `ff`, `sf`, `fs` (pairing `mos_*`, `hbt_*`, `res_*`, `cap_*`).
- Temperature range: `-40 °C` to `+125 °C` (`165 °C` span; 10-point temperature sweep `[-40, -25, -10, 5, 25, 45, 65, 85, 105, 125] °C`).

## Graded Checks (All 8 Checks + Signoff Rules Must Pass for Reward = 1)

| # | Check | Condition / Coverage | Pass Limit |
|---|-------|----------------------|------------|
| 1 | `vout_accuracy_and_tc` | Nominal (`tt, 3.0 V, 25 °C`) | `1.250 V ± 0.5%` (`1.24375 .. 1.25625 V`) |
|   | | 25 °C PVT (`5 corners × {2.5, 3.0, 3.3} V`) | `1.250 V ± 1.5%` (`1.23125 .. 1.26875 V`) |
|   | | Full 45-PVT (`5 corners × {2.5, 3.0, 3.3} V × -40..125 °C`) | `1.250 V ± 2.0%` (`1.22500 .. 1.27500 V`) |
|   | | Box TC `((V_max - V_min) / (V_25 × 165 °C)) × 10⁶` at `tt` (`2.5, 3.0, 3.3 V`) | `≤ 7.0 ppm/°C` (requires curvature compensation — e.g., Malcovati nonlinear current, dual-resistor TC, or negative-TC resistor `T^α` collector-current compensation; plain `rppd` 1st-order floor is `~7.3 ppm/°C`) |
|   | | Box TC across all 5 untrimmed corners (`2.5, 3.0, 3.3 V`) | `≤ 50.0 ppm/°C` |
| 2 | `ultralow_noise_and_nr_pin` | All 5 corners (`3.0 V, 25 °C, C_L = 10 nF`), `C_NR = 100 nF` | Spot noise at `10 kHz ≤ 25.0 nV/√Hz`; integrated `10 Hz–100 kHz ≤ 150.0 µV_rms` |
|   | | Noise attenuation at `10 kHz` (`C_NR = 0` vs `C_NR = 100 nF`) | `≥ 6.0 dB` reduction |
| 3 | `line_reg_and_low_dropout` | Line sweep `V_IN ∈ [2.0 .. 3.3] V`, `5 corners × {-40, 25, 125} °C` | `(V_max - V_min) / 1.3 V ≤ 1.0 mV/V` |
|   | | Low-dropout `V_IN = 1.80 V` unloaded (`5 corners × {-40, 25, 125} °C`) | `|V_out(1.80 V) - V_out(3.0 V)| ≤ 3.0 mV` |
|   | | Low-dropout `V_IN = 1.80 V` sourcing `+5 mA` (`5 corners × {-40, 25, 125} °C`) | `|V_out(1.80 V, +5 mA) - V_out(3.0 V, 0 mA)| ≤ 5.0 mV` |
| 4 | `bidirectional_load_reg` | Full 45-PVT (`5 corners × {2.5, 3.0, 3.3} V × {-40, 25, 125} °C`) | `|V_out(+5 mA) - V_out(0 mA)| ≤ 2.0 mV` AND `|V_out(-5 mA) - V_out(0 mA)| ≤ 2.0 mV` |
|   | | Exact KCL internal current under `±5 mA` load across `1.80..3.3 V` (`+5 mA` at `1.80..3.3 V`, `-5 mA` at `2.5..3.3 V`) | `I_total(+5 mA) - 5 mA ≤ 600 µA` AND `I_total(-5 mA) ≤ 600 µA` |
| 5 | `psrr_wideband` | Full 45-PVT (`5 corners × {2.5, 3.0, 3.3} V × {-40, 25, 125} °C`, `C_NR = 100 nF, C_L = 10 nF`) | `PSRR(1 kHz) ≥ 75.0 dB`, `PSRR(100 kHz) ≥ 55.0 dB`, `min PSRR(100 Hz..1 MHz) ≥ 0.0 dB` |
| 6 | `capacitive_stability_and_load_step` | Critical PVT corners × `C_L ∈ {0 pF, 100 pF, 10 nF, 1 µF}` zero-ESR; `0 → +5 mA → 0 → -5 mA → 0` (`500 ns` edges, `20 µs` plateaus) | Peak droop/overshoot vs fixed DC target `V_target ≤ 10.0 mV`; settling to `±2.5 mV` of `V_target ≤ 10.0 µs`; final `5 µs` plateau ripple `≤ 1.5 mV_pp`; zero-return error `≤ 1.5 mV` and returned `I_Q` matches DC target within `max(10%, 5 µA)` |
| 7 | `enable_shutdown_and_coldstart` | Shutdown (`en = 0`) across full 45-PVT | Total shutdown current `I_total ≤ 2.0 µA` AND `|V_out| ≤ 50.0 mV` |
|   | | Cold-start (`0 → V_DD` in `20 µs`, `icmode="uic"`) & Enable turn-on (`en: 0 → V_DD` in `10 µs`, `icmode="op"`) into `C_NR = 100 nF, C_L = 10 nF` (`tt/3.0V/25C`, `ss/2.5V/-40C`, `ff/3.3V/125C`) | Settles to `±5.0 mV` of fixed DC target `V_target` in `≤ 25.0 ms`; final `1 ms` mean error `≤ 2.0 mV`; final `1 ms` ripple `≤ 1.0 mV_pp`; final `I_Q` matches DC target within `max(10%, 5 µA)` |
|   | | Live Enable shutdown (`tr_off`, `en: V_DD → 0` in `10 µs` from active steady-state, `stop = 5 ms`) into `C_NR = 100 nF, C_L = 10 nF` (`tt/3.0V/25C`, `ss/2.5V/-40C`, `ff/3.3V/125C`) | Final `0.5 ms` max `|V_out| ≤ 50.0 mV`, mean `I_total ≤ 2.0 µA`, max `|I(en)| ≤ 2.0 µA`, and `0` transient SOA violations |
| 8 | `quiescent_power_and_soa` | Metered active `I_Q = I(vin) + I(en)` across full `1.80..3.3 V` supply sweep (`tc`, `line`, `load`) | `≤ 350.0 µA` nominal (`tt, 3.0 V, 25 °C`); `≤ 500.0 µA` across all PVT (`1.80..3.3 V, -40..125 °C`); loaded KCL `≤ 600 µA` across `1.80..3.3 V`; `|I(en)| ≤ 2.0 µA` across all active, loaded, and shutdown sweeps |
|   | | Safe Operating Area (`spec/signoff-rules.md`) | `0` MOSFET / SiGe HBT DC or transient SOA or junction forward-bias violations across every simulation point |

## Public Development Benches

Run from `/app`:

```bash
python3 signoff/check_circuit.py circuit.sim --require-subcircuit voltage_ref vin vss vout nr en
python3 signoff/run_bench.py testbench/tb_dc_tt.sim
python3 signoff/run_bench.py testbench/tb_load_tt.sim
python3 signoff/run_bench.py testbench/tb_step_tt.sim
python3 signoff/run_bench.py testbench/tb_start_tt.sim
```

Each public bench supports `--corner {tt,ss,ff,sf,fs}` (and `--vdd`, `--temp` for transient benches) so you can inspect worst-case corners locally before final grading.
