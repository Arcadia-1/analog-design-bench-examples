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
- Process corners: all five IHP SG13G2 corners — `tt = (mos_tt, hbt_typ, res_typ, cap_typ)`, `ss = (mos_ss, hbt_wcs, res_wcs, cap_wcs)`, `ff = (mos_ff, hbt_bcs, res_bcs, cap_bcs)`, `sf = (mos_sf, hbt_wcs, res_bcs, cap_typ)`, `fs = (mos_fs, hbt_bcs, res_wcs, cap_typ)`.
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
|   | | Noise attenuation at `10 kHz` (`C_NR = 0` vs `C_NR = 100 nF`) | `≥ 18.0 dB` reduction |
| 3 | `line_reg_and_low_dropout` | Line sweep `V_IN ∈ [2.0 .. 3.3] V`, `5 corners × {-40, 25, 125} °C` | `(V_max - V_min) / 1.3 V ≤ 1.0 mV/V` |
|   | | Low-dropout `V_IN = 1.80 V` unloaded (`5 corners × {-40, 25, 125} °C`) | `|V_out(1.80 V) - V_out(3.0 V)| ≤ 3.0 mV` |
|   | | Low-dropout `V_IN = 1.80 V` sourcing `+5 mA` (`5 corners × {-40, 25, 125} °C`) | `|V_out(1.80 V, +5 mA) - V_out(3.0 V, 0 mA)| ≤ 5.0 mV` |
| 4 | `bidirectional_load_reg` | Full 45-PVT (`5 corners × {2.5, 3.0, 3.3} V × {-40, 25, 125} °C`) | `|V_out(+5 mA) - V_out(0 mA)| ≤ 2.0 mV` AND `|V_out(-5 mA) - V_out(0 mA)| ≤ 2.0 mV` |
|   | | Exact KCL internal current under `±5 mA` load across `1.80..3.3 V` (`+5 mA` at `1.80..3.3 V`, `-5 mA` at `2.5..3.3 V`) | `I_total(+5 mA) - 5 mA ≤ 600 µA` AND `I_total(-5 mA) ≤ 600 µA` |
| 5 | `psrr_wideband` | Full 45-PVT (`5 corners × {2.5, 3.0, 3.3} V × {-40, 25, 125} °C`, `C_NR = 100 nF, C_L = 10 nF`) | `PSRR(1 kHz) ≥ 75.0 dB`, `PSRR(100 kHz) ≥ 55.0 dB`, `min PSRR(100 Hz..1 MHz) ≥ 30.0 dB` |
| 6 | `capacitive_stability_and_load_step` | Critical PVT corners × `C_L ∈ {0 pF, 100 pF, 10 nF, 1 µF}` zero-ESR; `0 → +5 mA → 0 → -5 mA → 0` (`500 ns` edges, `20 µs` plateaus) | Peak droop/overshoot vs fixed DC target `V_target ≤ 10.0 mV`; settling to `±2.5 mV` of `V_target ≤ 10.0 µs`; final `5 µs` plateau ripple `≤ 1.5 mV_pp`; zero-return error `≤ 1.5 mV` and returned `I_Q` matches DC target within `max(10%, 5 µA)` |
| 7 | `enable_shutdown_and_coldstart` | Shutdown (`en = 0`) across full 45-PVT | Total shutdown current `I_total ≤ 2.0 µA` AND `|V_out| ≤ 50.0 mV` |
|   | | Cold-start (`0 → V_DD` in `20 µs`, `icmode="uic"`) & Enable turn-on (`en: 0 → V_DD` in `10 µs`, `icmode="op"`) into `C_NR = 100 nF, C_L = 10 nF` (`tt/3.0V/25C`, `ss/2.5V/-40C`, `ff/3.3V/125C`) | Settles to `±5.0 mV` of fixed DC target `V_target` in `≤ 25.0 ms`; final `1 ms` mean error `≤ 2.0 mV`; final `1 ms` ripple `≤ 1.0 mV_pp`; final `I_Q` matches DC target within `max(10%, 5 µA)` |
|   | | Live Enable shutdown (`tr_off`, `en: V_DD → 0` in `10 µs` from active steady-state, `stop = 5 ms`) into `C_NR = 100 nF, C_L = 10 nF` (`tt/3.0V/25C`, `ss/2.5V/-40C`, `ff/3.3V/125C`) | Final `0.5 ms` max `|V_out| ≤ 50.0 mV`, mean `I_total ≤ 2.0 µA`, max `|I(en)| ≤ 2.0 µA`, and `0` transient SOA violations |
| 8 | `quiescent_power_and_soa` | Metered active `I_Q = I(vin) + I(en)` across full `1.80..3.3 V` supply sweep (`tc`, `line`, `load`) | `≤ 350.0 µA` nominal (`tt, 3.0 V, 25 °C`); `≤ 500.0 µA` across all PVT (`1.80..3.3 V, -40..125 °C`); loaded KCL `≤ 600 µA` across `1.80..3.3 V`; `|I(en)| ≤ 2.0 µA` across all active, loaded, and shutdown sweeps |
|   | | Safe Operating Area (`1 mV` tolerance) | `0` MOSFET / SiGe HBT DC or transient SOA or junction forward-bias violations across every simulation point (`sg13_lv_*` `|Vgs|, |Vgd|, |Vds| <= 1.32 V` DC / `1.452 V` `1.10×` tran; `sg13_hv_*` `|Vgs|, |Vgd|, |Vds| <= 3.63 V` DC / `3.993 V` `1.10×` tran; `npn13G2`/`npn13G2l` `|Vbe| <= 1.6 V, |Vbc| <= 5.1 V, |Vce| <= 1.6 V`; `npn13G2v` `|Vbe| <= 1.6 V, |Vbc| <= 7.0 V, |Vce| <= 2.2 V`; `≤ 0.40 V` DC junction/n-well/HBT `V(bn) - V(c)` forward bias) |

## Exact Testbench Stimuli & Measurement Definitions

- **Line regulation & low-dropout (`check 3`):** Evaluates `V_IN ∈ [3.3, 3.0, 2.7, 2.5, 2.2, 2.0, 1.8] V` (`line_reg = (max(V_out) - min(V_out)) / 1.3 V` across `2.0..3.3 V`; `1.80 V` compared against `3.0 V` at the same temperature).
- **Noise & NR-pin attenuation (`check 2`):** `analysis nz_nr noise out="vout" in="vdd" from=10 to=100k mode="dec" points=10` at `3.0 V, 25 °C` (`C_NR = 100 nF`, `C_L = 10 nF`), then `C_NR = 0` (`nz_open`). `onoise` (`V²/Hz`) is integrated via trapezoidal rule over `10 Hz..100 kHz` for RMS noise, and `nr_reduction_db = 20*log10(sqrt(onoise_open(10k)) / sqrt(onoise_nr(10k)))`.
- **Wideband PSRR (`check 5`):** Because active `en` tracks `vin`, **both** `vdd (vin 0)` **and** `vensrc (ensrc 0)` (behind `ren = 10 kΩ`) carry `mag=1` simultaneously (`from=100 to=1M mode="dec" points=10`, `C_NR = 100 nF`, `C_L = 10 nF`, `I_L = 0`); `PSRR(f) = -20*log10|V(vout)|`.
- **Bidirectional load-step transient (`check 6`):** Evaluated across the 5 critical PVT corners `[(tt, 3.0 V, 25 °C), (ss, 2.5 V, -40 °C), (ff, 3.3 V, 125 °C), (sf, 3.3 V, 125 °C), (fs, 2.5 V, -40 °C)]` and `C_L ∈ {0, 100 pF, 10 nF, 1 µF}` (`C_NR = 100 nF`). `iload (vout 0)` (`>0` sourcing out of `vout`, `<0` sinking into `vout`) uses `type="pwl" wave=[0,0, 5u,0, 5.5u,5m, 25u,5m, 25.5u,0, 45u,0, 45.5u,-5m, 65u,-5m, 65.5u,0, 95u,0]` (`stop=95u, step=200n, maxstep=500n, icmode="op", tran_method="gear2"`). Settling (`<= 10.0 µs` to `V_target ± 2.5 mV`) is measured from `5.5 µs` (`[5.5, 25.0] µs`) and `45.5 µs` (`[45.5, 65.0] µs`); `5 µs` plateau ripple (`<= 1.5 mV_pp`) is checked on `[20, 25] µs`, `[60, 65] µs`, and `[90, 95] µs`; zero-return mean error (`<= 1.5 mV`) and `I_Q` match are evaluated over `[90, 95] µs`.
- **DC shutdown, cold-start, EN turn-on, and live EN shutdown (`check 7`):**
  - DC shutdown (`en = 0 V` via `10 kΩ`, `C_NR = 100 nF`, `C_L = 10 nF`, **no external load resistor on `vout`**) runs with `options gshunt=1e-11`.
  - Transient runs (`C_NR = 100 nF`, `C_L = 10 nF`, **no external output bleed resistor** — the DUT must actively pull down or internally bleed `C_L = 10 nF` to `<= 50 mV` within `5 ms` during `tr_off`):
    1. **Cold-start (`tr_cold`, `icmode="uic"`, `stop=25m, step=50u, maxstep=200u`):** Both `vdd` and `vensrc` use `type="pulse" val0=0 val1=V_DD delay=10u rise=20u` (ramps `10 µs -> 30 µs`).
    2. **EN turn-on (`tr_en`, `icmode="op"`, `stop=25m`):** `vdd` steady DC `V_DD`; `vensrc` uses `type="pulse" val0=0 val1=V_DD delay=20u rise=10u` (ramps `20 µs -> 30 µs`). For both `tr_cold` and `tr_en`, settling time (`<= 25.0 ms` to `V_target ± 5.0 mV`) is measured starting from `t_start = 30 µs`, and final `1 ms` metrics are over `[24 ms, 25 ms]`.
    3. **Live EN shutdown (`tr_off`, `icmode="op"`, `stop=5m, step=20u, maxstep=100u`):** `vdd` steady DC `V_DD`; `vensrc` uses `type="pulse" val0=V_DD val1=0 delay=20u rise=10u` (falls `20 µs -> 30 µs`); final `0.5 ms` window is `[4.5 ms, 5.0 ms]`.

## Allowed Devices & Resource Budgets

- **VACASK 0.3.4 syntax:** `/app/circuit.sim` must contain only `subckt name (ports) ... ends` definitions and `//` or `/* ... */` comments (line continuation `\`; no top-level directives, ideal primitives/sources, quotes, `$`, or `@`).
- **Instances & hierarchy:** Use `inst (nodes) master param=value`; global node `0` is forbidden (use `vss`), helper subcircuits take no parameters (hierarchy depth ≤ 8, no recursion or PDK/reserved names), and resistor (`1`, `2`) or capacitor (`plus`, `minus`) signal terminals must not be shorted together.
- **Literals:** Parameter values must be plain numbers with scientific notation or a case-sensitive SI prefix (`a f p n u m k meg M G T`, not combined with an exponent) and **no unit suffix** — **`M` = 10⁶** (`meg` = 10⁶) and **`m` = 10⁻³**.

| Master | Terminals | Allowed Parameters & Bounds | Mandatory Substrate Tie |
|---|---|---|---|
| `sg13_lv_nmos` | `(d g s b)` | `w ∈ [0.15u, 1m]` (req), `l ∈ [0.13u, 100u]` (req), `ng ∈ [1, 1000]` (int), `m ∈ [1, 100]` (int) | `b` → `vss` |
| `sg13_lv_pmos` | `(d g s b)` | `w ∈ [0.15u, 1m]` (req), `l ∈ [0.13u, 100u]` (req), `ng ∈ [1, 1000]` (int), `m ∈ [1, 100]` (int) | `b` = n-well |
| `sg13_hv_nmos` | `(d g s b)` | `w ∈ [0.30u, 1m]` (req), `l ∈ [0.45u, 100u]` (req), `ng ∈ [1, 1000]` (int), `m ∈ [1, 100]` (int) | `b` → `vss` |
| `sg13_hv_pmos` | `(d g s b)` | `w ∈ [0.30u, 1m]` (req), `l ∈ [0.40u, 100u]` (req), `ng ∈ [1, 1000]` (int), `m ∈ [1, 100]` (int) | `b` = n-well |
| `npn13G2` | `(c b e bn)` | `nx ∈ [1, 10]` (int) | `bn` → `vss` |
| `npn13G2l` | `(c b e bn)` | `nx ∈ [1, 4]` (int), `le ∈ [1u, 2.5u]` | `bn` → `vss` |
| `npn13G2v` | `(c b e bn)` | `nx ∈ [1, 4]` (int), `le ∈ [1u, 5u]` | `bn` → `vss` |
| `rppd`, `rhigh` | `(1 2 bn)` | `w ∈ [0.5u, 1m]` (req), `l ∈ [0.5u, 1m]` (req), `b ∈ [0, 50]` (int), `m ∈ [1, 100]` (int) | `bn` → `vss` |
| `rsil` | `(1 2 bn)` | `w ∈ [0.5u, 1m]` (req), `l ∈ [0.5u, 1m]` (req), `m ∈ [1, 100]` (int) | `bn` → `vss` |
| `cap_cmim` | `(plus minus)` | `w ∈ [1.14u, 100u]` (req), `l ∈ [1.14u, 100u]` (req), `m ∈ [1, 100]` (int) | — |

**Flattened die-area and device budgets** (evaluated across full flattened hierarchy of `voltage_ref`):
- Total MIM capacitor area `sum(w * l * m)` ≤ `133,000 µm²` (`~200 pF`)
- Total MOS gate area `sum(w * l * m)` ≤ `50,000 µm²`
- Total resistor body area `sum(w * l * (b + 1) * m)` ≤ `50,000 µm²`
- Total HBT emitter count `sum(nx)` ≤ `500`
- Total flattened leaf device instances ≤ `1,000`

## Pre-Flight Static Check & Container Simulation Setup

Run the static netlist eligibility and budget checker before simulating:

```bash
python3 /app/signoff/check_circuit.py /app/circuit.sim --require-subcircuit voltage_ref vin vss vout nr en
```

Run custom VACASK testbenches in a directory containing `.vacaskrc.toml` (pre-copied into `/app` and `/home/agent`, or copy `"$IHP_PDK_ROOT/libs.tech/vacask/.vacaskrc.toml"` where `IHP_PDK_ROOT=/opt/ihp/pdk/ihp-sg13g2`):

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 vacask -qp <tb.sim>
```

Use the following VACASK deck header (instantiating testbench ideal passives via `sg13g2_default_mod_r r=...` and `sg13g2_default_mod_c c=...`):

```
include "sg13g2_vacask_common.lib"
include "cornerMOShv.lib" section=<mos_tt|mos_ss|mos_ff|mos_sf|mos_fs>
include "cornerMOSlv.lib" section=<mos_tt|mos_ss|mos_ff|mos_sf|mos_fs>
include "cornerHBT.lib" section=<hbt_typ|hbt_wcs|hbt_bcs>
include "cornerRES.lib" section=<res_typ|res_wcs|res_bcs>
include "cornerCAP.lib" section=<cap_typ|cap_wcs|cap_bcs>
include "/app/circuit.sim"
model vsource vsource
model isource isource
```
