## 1. Design Goal and Architecture Scope

Design a self-biased, transistor-level continuous-time comparator in Sky130
1.8 V core CMOS operating across a single supply of **0.90 V to 1.80 V**
(aligned with Sky130 `01v8` core transistor SOA `<= 1.95 V`) and industrial
temperature range **-40 °C to 85 °C**. The circuit must operate without any
external bias or clock pins, start up reliably from zero initial state (`uic`)
down to 0.90 V, accept rail-to-rail input common-mode voltages, exhibit genuine
quasi-DC static hysteresis with tight systematic and mismatch offset, drive
capacitive and DC push-pull loads cleanly, and remain inside a strict nanopower
current budget across both static and active operation.

## 2. Subcircuit Interface

Deliver `/app/circuit.spi` defining the exact top-level subcircuit:

```spice
.subckt nanopower_comparator vdd vss vinp vinn vout
...
.ends nanopower_comparator
```

| Pin | Direction | Description |
| --- | --- | --- |
| `vdd` | Power | Positive supply rail (`0.90 V` to `1.80 V`) |
| `vss` | Ground | Negative supply / reference (`0 V`) |
| `vinp` | Input | Non-inverting analog input (`vout -> vdd` when `vinp > vinn + V_TP`) |
| `vinn` | Input | Inverting analog input (`vout -> vss` when `vinp < vinn + V_TN`) |
| `vout` | Output | Push-pull rail-to-rail digital output |

## 3. Verification Coverage

Final hidden verification grades the complete **45-corner PVT Cartesian
product** plus a **20-run Monte Carlo mismatch sweep** using Sky130 continuous
models (`/opt/sky130/continuous/sky130.lib.spice`):

- **Process (5):** `tt`, `ff`, `ss`, `fs`, `sf`
- **Supply `VDD` (3):** `0.90 V`, `1.20 V`, `1.80 V`
- **Temperature (3):** `-40 °C`, `27 °C`, `85 °C`
- **Monte Carlo (20):** 20 independent `tt_mm` mismatch seeds at
  `VDD = 0.90 V`, `T = 27 °C`, `V_CM = 0.45 V` (seeded via `.options seed=<N>`
  placed before `.lib "/opt/sky130/continuous/sky130.lib.spice" tt_mm`, with
  `set ngbehavior=hsa` and `set num_threads=1` in `.spiceinit`)

All signal inputs (`vinp`, `vinn`) are driven through finite **`Rs = 10 kOhm`**
series source resistors. Capacitive transient load is **`CL = 15 pF`** on
`vout`. Current and power are metered on every external pin (`vdd`, `vinp`,
`vinn`).

## 4. Scored Electrical Requirements (8 Checks)

Strict pass (`reward = 1`) is binary: **1** only when all 8 checks pass across all 45 PVT
corners and all 20 Monte Carlo runs with finite measurements, and **0**
otherwise.

| # | Check Name | Conditions | Pass Requirement |
| --- | --- | --- | --- |
| 1 | `cold_start_and_rrio_delay` | `uic` cold-start (`0 -> VDD` ramp in `10 us`), settle within `240 us` for both polarities; `±50 mV` OD steps at `V_CM = {0.05, 0.50, 0.95} * VDD` (`vinp` stepped at `0.05/0.50*VDD`, `vinn` stepped at `0.95*VDD`), `CL = 15 pF`, `Rs = 10 kOhm` | Single monotonic LH/HL crossings; `1 ns <= t_PLH, t_PHL <= 80 us` across all 45 PVT corners and `<= 35 us` at `27 °C`; settled rails within `1%` of `VDD`/`VSS` (`<= 0.01*VDD` low, `>= 0.99*VDD` high); overshoot `<= 5% VDD` |
| 2 | `overdrive_dispersion_and_skew` | `±50 mV` LH/HL skew (`|t_PLH - t_PHL|`) across all three common-mode points `V_CM = {0.05, 0.50, 0.95} * VDD`, plus dual-overdrive steps (`30 mV` OD vs `100 mV` OD) at `V_CM = 0.50 * VDD` | Clean monotonic switching for `30 mV` and `100 mV` OD; `|t_PLH - t_PHL| <= 30 us` across all three `V_CM` points; `t_pd(30 mV) <= 110 us`; overdrive dispersion `|t_pd(30 mV) - t_pd(100 mV)| <= 50 us` |
| 3 | `continuous_rrio_toggle` | `4.0 kHz` (`250 us` period) continuous `±50 mV` square wave across `V_CM = {0.05, 0.50, 0.95} * VDD`, `CL = 15 pF` | Exactly one rise and one fall per input period in the five consecutive 250 µs windows from 300 to 1550 µs (left endpoint included, right excluded). In each complete output period (rise-to-rise and fall-to-fall), output swing `>= 0.90 * VDD`; duty cycle in `[0.30, 0.70]`; average dynamic supply current measured separately on each channel `I_Q,tog <= 1500 nA` |
| 4 | `quasi_dc_hysteresis_and_chatter_immunity` | (a) Slow `5.0 mV/ms` quasi-DC triangle ramp (`±50 mV` over `20 ms` up + `20 ms` down) at `V_CM = {0.05, 0.50, 0.95} * VDD`; (b) `2.0 ms` static deadband dwell at `V_diff = 0 mV` followed by `1.0 ms` of `20 kHz ±1.5 mV` sinusoidal noise burst at `V_CM = 0.50 * VDD`; (c) `100.0 s` static DC bistability hold at `V_diff = 0 mV` across `V_CM = {0.05, 0.50, 0.95} * VDD` after `±50 mV` initialization | Single monotonic `V_TP` (rising) and `V_TN` (falling) crossings; static hysteresis `V_HYS = V_TP - V_TN` in `[5.0 mV, 35.0 mV]`; systematic midpoint offset `|V_OS,sys| = |0.5*(V_TP + V_TN) - V_CM| <= 5.0 mV`; latched outputs stay `>= 0.95 * VDD` (high) and `<= 0.05 * VDD` (low) throughout both the dwell/noise burst and `[10 s, 100 s]` DC hold |
| 5 | `mismatch_offset_mc` | 20 `tt_mm` Monte Carlo seeds at `VDD = 0.90 V`, `27 °C`, `V_CM = 0.45 V`, `5.0 mV/ms` quasi-DC ramp (`±60 mV`) | Every seed switches monotonically with `V_HYS` in `[5.0 mV, 35.0 mV]`; sample standard deviation `sigma(V_OS) <= 6.0 mV`; `max |V_OS| <= 15.0 mV` |
| 6 | `push_pull_output_drive_and_edges` | DC loaded swing (`±50 mV` OD at `V_CM = 0.50 * VDD`): `I_LOAD = 15 uA` at `VDD = 0.90 V`, `I_LOAD = 50 uA` at `VDD = 1.20 V, 1.80 V`; 6 unloaded RRIO DC points; 10%–90% transient edges into `CL = 15 pF` | `VDD - V_OH <= 100 mV` at `0.90 V` (`15 uA`) and `<= 50 mV` at `>= 1.20 V` (`50 uA`); `V_OL <= 50 mV` everywhere; unloaded DC rails within `1%` of `VDD`/`VSS`; `t_R, t_F <= 2.0 us` |
| 7 | `quiescent_and_active_current` | Metered across all 6 static DC operating points (`I_Q,dc`), post-startup settled windows in the `uic` transient bench (`I_Q,tran`), the `40 ms` quasi-DC hysteresis ramp (`I_Q,ramp`), the `2.9 ms` dwell/noise window (`I_Q,dwell`), and the `100 s` DC bistability hold (`I_Q,hold`); plus Sky130 `01v8` Safe Operating Area across every static `.op` and dynamic `.tran` verification deck (`VDD = 0.90 V` to `1.80 V`) | `I_Q,dc, I_Q,tran, I_Q,ramp, I_Q,dwell, I_Q,hold <= 150 nA` across all 45 PVT corners and `<= 100 nA` at `27 °C`; total static power `P_tot = P_vdd + P_vinp + P_vinn >= 0` and `P_tot <= VDD * 150 nA`; every circuit node stays within `[-0.15 V, 1.95 V]` with instantaneous circuit-wide voltage span `max_n(V_n(t)) - min_n(V_n(t)) <= 1.95 V` |
| 8 | `input_bias_power_and_kickback` | All inputs driven through `Rs = 10 kOhm` (symmetrically stepping `vinp` and `vinn`); DC bias across 6 points, dynamic average input power during transient steps and toggling, and peak switching kickback | Static `|I_in| <= 2.0 nA`; dynamic average input power `P_in,dyn <= 20 nW`; peak switching kickback `|V_in_pin - V_in_src| <= 10 mV` |

## 5. Measurement Definitions

- **Propagation delay (`t_PLH`, `t_PHL`):** Time between the driven input source
  (`vinp` at `0.05/0.50*VDD`, `vinn` at `0.95*VDD`) crossing `V_CM` (`50%` input
  step) and `vout` crossing `0.5 * VDD`.
- **Rise/fall times (`t_R`, `t_F`):** `10%` to `90%` (`0.1 * VDD` to
  `0.9 * VDD`) and `90%` to `10%` transition times of `vout` into `CL = 15 pF`.
- **Quasi-DC hysteresis, DC bistability, and systematic offset:** Measured from
  a slow `5.0 mV/ms` triangle ramp so propagation delay contributes `< 0.4 mV`.
  `V_TP` is `V(vinp_src)` when `vout` crosses `0.5 * VDD` upward; `V_TN` is
  `V(vinp_src)` when `vout` crosses `0.5 * VDD` downward; `V_HYS = V_TP - V_TN`
  and `V_OS = 0.5 * (V_TP + V_TN) - V_CM`. True static positive-feedback
  bistability is further verified by latching HIGH (`+50 mV`) and LOW (`-50 mV`),
  returning to `V_diff = 0 mV`, and holding for `100.0 s` across all three
  `V_CM` levels.
- **Active and post-startup supply current (`I_Q,tran`, `I_Q,ramp`, `I_Q,dwell`,
  `I_Q,hold`, `I_Q,tog`):** Measure each comparator supply branch separately
  through zero-volt series meters sharing one supply, apply the limit to the
  largest time average (`max_ch mean(-I(VDD_ch))`), and check that the branch
  currents sum to the common supply current. Use the post-startup settled `uic` windows
  (`[240, 295 us]`, `[540, 595 us]`, `[840, 895 us]`), the active ramp
  (`[1 ms, 42 ms]`), the dwell+noise window (`[400 us, 3300 us]`), the `100 s`
  DC hold (`[10 s, 100 s]`), and the steady-state toggle window
  (`[300 us, 1550 us]`).
- **Dynamic input power (`P_in,dyn`):** Time-averaged power delivered by the
  input voltage sources, `mean(-V(inp_s)*I(vinp) - V(inn_s)*I(vinn))`.
- **Exact stimulus schedules & solver options:**
  - **Cold-start, RRIO delay & dual-overdrive dispersion (Checks 1–2, 7–8):** `.options reltol=1e-4 abstol=1e-13 vntol=1e-6`, `tran 1u 1350u 0 2u uic`. `VDD` ramps `PWL(0 0 10u VDD)` while input sources `VINP_S`/`VINN_S` start at their initial DC levels (`V_CM ± 50 mV`, including `-5 mV` at `V_CM = 0.045 V, VDD = 0.90 V`) from `t = 0` (plus a dedicated `CS_HI` channel held at `VINP_S = V_CM + 50 mV, VINN_S = V_CM` from `t = 0` to verify HIGH cold-start within `240 us`). All input steps use `200 ns` (`0.2 us`) transitions: RRIO delay channels (`LO` and `MD` stepping `VINP_S`, `HI` stepping `VINN_S`) step at `299.9..300.1 us` and `599.9..600.1 us`; the dual-overdrive dispersion channel (`V_CM = 0.50*VDD`, `VINN_S = V_CM`) starts at `V_CM - 50 mV`, steps to `+30 mV` (`299.9..300.1 us`), `-30 mV` (`599.9..600.1 us`), `+100 mV` (`899.9..900.1 us`), and `-100 mV` (`1099.9..1100.1 us`), holding to `1350 us`.
  - **`4.0 kHz` continuous toggle (Check 3):** `tran 2u 1650u 0 4u`, `VINN_S = V_CM`, `VINP_S = PULSE(V_CM-50m V_CM+50m 50u 200n 200n 124.8u 250u)`.
  - **Quasi-DC hysteresis & mismatch MC (Checks 4a, 5):** `tran 100u 43m 0 150u`, `VINN_S = V_CM`, `VINP_S = PWL(0 V_CM-50m 1m V_CM-50m 21m V_CM+50m 22m V_CM+50m 42m V_CM-50m)` (`1 ms` top/bottom holds); Monte Carlo (`±60 mV` at `0.90 V, V_CM = 0.45 V`, `.options ... method=gear`, `tran 100u 51m 0 150u`) uses `PWL(0 0.39 1m 0.39 25m 0.51 26m 0.51 50m 0.39)` and computes `sigma(V_OS)` with sample standard deviation (`ddof=1`).
  - **Deadband dwell + `20 kHz` noise burst (Check 4b):** `tran 2u 3350u 0 5u`, `VINP_S` holds `V_CM ± 50 mV` (`0..300 us`), steps to `V_CM` (`300..301 us`), dwells `2.0 ms` (`301..2301 us`), and adds `SIN(0 1.5m 20k 2301u 0 0)` over `2301..3350 us` (latched output checked over `[301, 3301] us`).
  - **`100 s` DC bistability hold (Check 4c):** `.options ... method=gear`, `tran 1m 100.0021 0 2.0`, `VINP_S` holds `V_CM ± 50 mV` (`0..2.0 ms`), steps to `V_CM` (`2.0..2.1 ms`), and holds to `100.0021 s`.

## 6. Design Rules & PDK Scope

- **Allowed Sky130 PDK devices**: Use standard Sky130 1.8 V MOSFETs (`sky130_fd_pr__nfet_01v8`, `sky130_fd_pr__pfet_01v8`, `sky130_fd_pr__nfet_01v8_lvt`, `sky130_fd_pr__pfet_01v8_lvt`, `sky130_fd_pr__pfet_01v8_hvt`), poly resistors (`sky130_fd_pr__res_high_po`, `sky130_fd_pr__res_xhigh_po`; `<= 14 MΩ` per unit), and MIM capacitors (`sky130_fd_pr__cap_mim_m3_1`, `sky130_fd_pr__cap_mim_m3_2`; `<= 10 pF` per element) within modeled PDK geometry bins. Omit explicit `ad`/`as`/`pd`/`ps` and `mult` on MOSFETs (specify `w`, `l`, `nf`, `m` only).
- **Self-contained netlist contract**: Submit only `.subckt` / `.ends` definitions in `/app/circuit.spi` using real PDK devices (no ideal `R`/`C`/`L`, independent/controlled/behavioral sources, `.include`/`.lib`/`.param`/`.model`/`.control`/`.ic`/`.nodeset`, or global ground `0`/`gnd` — route ground explicitly via `vss`).
- **Area budget**: Estimated layout area ≤ 0.008 mm².
- **Physical modeling note**: Evaluation models minimum xschem Sky130 MOS source/drain diffusion geometry (`0.29 µm` diffusion length) and mismatch multiplicity matching `m`.

## 7. Container Simulation Setup

For agent-authored `ngspice` verification decks in the container:

- **Simulator & `.spiceinit`:** Invoke `ngspice -b <deck.spi>` with `.lib "/opt/sky130/continuous/sky130.lib.spice" <corner>` (corners and `tt_mm` seeding in Section 3; `.spiceinit` settings are pre-installed in `/home/agent/.spiceinit` and `/app/.spiceinit`).

## Scoring

- **Strict pass (`reward = 1`):** Requires every functional, performance, signoff, power, and layout-area requirement above to pass across all graded conditions (`0` otherwise).
- **Performance-gated PPA Score (`[0, 1]`):** Once every functional, performance, and signoff check passes and the estimated layout area does not exceed `10×` the area limit (`0.008 mm²`), partial credit is awarded when power or layout area exceeds budget: `PPA Score = 0.5 · min(1, P_max / P) + 0.5 · min(1, A_max / A)` (using the worst failing power ratio when multiple power limits apply), capped at `1.0` on full pass. Passing designs are then compared on power and layout area, where lower is better, so once every requirement is met keep reducing both as far as you can. Estimate layout area yourself from your device sizes, multipliers and passives. Any functional, performance, signoff, or `> 10×` area violation scores `0`.
