# 3.30 V / 100 mA Ultra-Low-Noise RF LDO (GF180MCU, Xyce)

## 1. Interface & Operating Conditions

Implement `/app/circuit.spi` containing top-level subcircuit:

```spice
.subckt dut vin vout en nr gnd
...
.ends dut
```

| Pin | Direction | Role |
|---|---|---|
| `vin` | Power input | Unregulated supply rail: `3.60 V .. 5.50 V` operating (`4.30 V` nominal); swept down to `3.00 V` for dropout |
| `vout` | Regulated output | Fixed `3.300 V` regulated output rail sourcing `0 mA .. 100 mA` |
| `en` | Logic input | Active-high enable driven through finite `R_EN = 10 kOhm` source impedance (`V_EN(LO) <= 0.4 V`, `V_EN(HI) >= 2.0 V` up to `V_IN`) |
| `nr` | Noise-reduction pin | External grounded noise-reduction capacitor `C_NR` (`100 nF` nominal, `10 nF .. 470 nF` range, `10 mOhm` ESR) |
| `gnd` | Ground return | Single ground reference pin (metered via ideal `0 V` ammeter for exact KCL `I_gnd`) |

### External Passives & PVT Envelope

- **Output capacitor `C_OUT`**: `10 uF` (`10 mOhm` ESR) nominal; stability and transient performance verified across `1 uF .. 47 uF` with `5 mOhm .. 100 mOhm` ESR.
- **Noise-reduction capacitor `C_NR`**: `100 nF` (`10 mOhm` ESR) nominal; verified across `10 nF .. 470 nF`.
- **Process corners**: All five GF180MCU corners (`tt`, `ss`, `ff`, `sf`, `fs`) with correlated BJT, poly-resistor, and MIM-capacitor corners (`typical`, `ss`, `ff`).
- **Temperature range**: `-40 °C` to `+125 °C` (`27 °C` nominal; hidden signoff includes intermediate temperatures).
- **Simulator**: Xyce 7.10. Every check and integrity gate must pass for reward `1`; any failure scores `0`.

## 2. Electrical Acceptance Targets

| # | Check Name | Metric & Conditions | Acceptance Limit |
|---|---|---|---|
| 1 | `vout_accuracy` | Nominal `V_OUT` (`tt`, `4.30 V`, `27 °C`, `0 mA`, `V_EN = 2.0 V`) | `3.300 V ± 1.0 %` (`3.267 .. 3.333 V`) |
| | | Full PVT, line (`3.60 .. 5.50 V`), and load (`0 .. 100 mA`) accuracy | `3.300 V ± 2.5 %` (`3.2175 .. 3.3825 V`) |
| 2 | `line_load_regulation` | DC line regulation (`3.60 .. 5.50 V`, both `0 mA` and `100 mA`) | `<= 3.0 mV/V` |
| | | DC load regulation (`0 .. 100 mA` full span at `3.60`, `4.30`, `5.50 V`) | `<= 2.0 mV` |
| 3 | `dropout_voltage` | `V_DO = V_IN - V_OUT` where `V_OUT` drops `2 %` below `V_OUT(3.60 V, 100 mA)` across PVT | `<= 200 mV` (and `V_OUT(3.60 V, 100 mA) >= 3.2175 V`) |
| 4 | `output_noise` | Integrated output noise `10 Hz .. 100 kHz` (`V_IN = 4.30 V`, `C_OUT = 10 uF`, `C_NR = 100 nF`, `I_LOAD = 50 mA` nom; `1, 50, 100 mA` PVT) | `<= 10.0 uVrms` nom (`tt, 27 °C, 50 mA`), `<= 15.0 uVrms` PVT |
| 5 | `psrr_wideband` | Supply-to-output rejection (`10 Hz .. 10 MHz`, `C_OUT = 10 uF`, `C_NR = 100 nF`, `I_LOAD = 1, 50, 100 mA`): `V_IN = 4.30 / 5.50 V` | `>= 70 dB @ 1 kHz`, `>= 50 dB @ 100 kHz` |
| | | Low-headroom `V_IN = 3.80 V` (`500 mV` headroom) | `>= 60 dB @ 1 kHz`, `>= 40 dB @ 100 kHz` |
| | | Peak supply-to-output transfer over `10 Hz .. 10 MHz` | `<= -35 dB` (`PSRR >= 35 dB` across full `10 Hz .. 10 MHz` band) |
| 6 | `quiescent_and_pin_current` | No-load (`0 mA`) ground current `I_Q` (`tt, 4.30 V, 27 °C` / PVT `3.60 .. 5.50 V`) | `<= 180 uA` nom / `<= 250 uA` PVT |
| | | Exact KCL loaded/dropout/OP/plateau ground current `I_gnd` (`0 .. 100 mA`) | `<= 350 uA` across PVT |
| | | Wake-up window-average `I_gnd` during startup | `<= 1.5 mA` |
| | | Enable pin current `|I(en)|` (`V_EN = 0, 0.4, 2.0, V_IN` via `10 kOhm`, DC & full transient windows) | `<= 2.0 uA` DC / transient window avg, `<= 5.0 uA` post-`5 us` edge-blanked peak |
| | | `nr` pin voltage bounds (`0 .. V_IN`, DC & startup) | `0.0 V <= V(nr) <= V_IN` (±50 mV) |
| 7 | `shutdown_mode` | `V_EN = 0.0 V` and `0.4 V` across `V_IN = 3.60 .. 5.50 V` & PVT (`100 kOhm` bleed) | `I_SHDN <= 5.0 uA`, `V_OUT <= 50 mV` |
| 8 | `startup_and_enable_sequence` | Cold `uic` enable (`0 -> 2.0 V` at `50 us`) & disable (`2.0 -> 0 V` at `1.20 ms`), `C_OUT = 10 uF`, `C_NR = 100 nF / 10 mA` & `10 nF / 50 mA` | Pre-enable: `V_OUT <= 50 mV`, `I_IN <= 5 uA`; wake-up into `3.300 V ± 2.5 %` `<= 1.0 ms`, peak `<= 3.55 V`, ripple `<= 5.0 mV pp`; post-disable (`t >= 1.75 ms`): `V_OUT <= 100 mV`, `I_IN <= 5 uA` |
| 9 | `load_step_transient` | Fast load steps `1 mA <-> 100 mA` (`1 us` rise/fall) across `C_OUT = 1 uF/5mOhm`, `10 uF/10mOhm`, `47 uF/5mOhm` (`C_NR = 100 nF`) and `10 uF/100mOhm` (`C_NR = 10 nF`) | Peak `|V_OUT - 3.300 V| <= 150 mV` (`1 uF`) / `<= 100 mV` (`10/47 uF`), settle into post-step DC `±10 mV` `<= 100 us`, plateau ripple `<= 5.0 mV pp` |
| 10 | `line_transient_and_cap_stability` | Line step `3.80 <-> 5.30 V` (`10 us` edge, `50 mA`, `10 uF`) + `0 mA` no-load stability (`1 uF/5mOhm/10 nF`, `10 uF/100mOhm/100 nF`, `47 uF/5mOhm/470 nF`) | Line step: `|V_OUT - 3.300 V| <= 60 mV`, settle into post-step DC `±10 mV` `<= 100 us`, ripple `<= 5.0 mV pp`; `0 mA` copies: mean within `3.300 V ± 2.5 %`, ripple `<= 5.0 mV pp` |

## 3. Integrity & Gate Checks

- **`function_gate`**: Verified regulating `3.30 V` output across DC, dropout, and nominal enable wake-up.
- **`signoff_rules`**: Zero static netlist/budget/substrate-tie errors and zero dynamic MOS/BJT SOA or pn-junction forward-bias (`> 0.40 V`, `1 mV` tolerance) violations across every DC, OP (including shadow `.op` on `.noise`/`.ac`), and transient time point. During signoff simulation, `m=K` on `X` instances is expanded into `K` parallel copies and GF180MCU diffusion geometry `ad = as = w * 0.18u`, `pd = ps = 2 * (w + 0.18u)` is appended to `M` instances (do not write `ad`, `as`, `pd`, `ps` in `/app/circuit.spi`). Exact SOA ratings (`1 mV` tolerance): `|Vgs|, |Vgd|, |Vds| <= 4.0 V` on `nfet_03v3`/`pfet_03v3` and `<= 6.6 V` on `nfet_06v0`/`pfet_06v0`/`nfet_06v0_nvt`; BJT terminal pairs `<= 6.6 V`; all MOS/BJT pn-junction forward biases `<= 0.40 V` across all DC, OP, and transient points.
- **`state_consistency`**: Steady-state `V_OUT` (`<= 15 mV`) and `I_gnd` (`<= 15 % + 5 uA`) in AC OP, noise shadow OP, startup settled window, and transient plateaus must match the DC operating point at the same `(corner, V_IN, T, I_LOAD)`. Startup uses 330 Ω and 66 Ω resistors, compared against their nominal 10 mA and 50 mA DC points at 3.300 V. The settled window is 1.100–1.195 ms. Both directions of each step use independent DC samples at the destination load (`1/100 mA`) or supply (`3.80/5.30 V` at `50 mA`). Settling time runs from the start of each edge until the output stays within `±10 mV` of that DC voltage. The plateau mean is used only for state consistency, never as the settling target.

### External Test Fixtures & Stimulus Definitions

- **DC load sweep (`dc_load`, Checks 1, 2, 6):** `.dc ILOAD LIST 0 1m 5m 10m 15m ... 100m` (`5 mA` steps plus `1 mA`), `V_EN = 2.0 V` via `10 kOhm`, `C_OUT = 10 uF` (`10 mOhm` series ESR), `C_NR = 100 nF` (`10 mOhm` series ESR).
- **DC line sweep (`line`, Checks 1, 2, 6):** `.dc vin_s 3.60 5.50 0.10` (`0.10 V` steps), `I_LOAD in {0, 10m, 50m, 100m}`, tested at both `V_EN = 2.0 V` and `V_EN = {vin_s}` (`V_IN`) via `10 kOhm`; `line_reg = (max(V_OUT) - min(V_OUT)) / 1.90`.
- **Dropout sweep (`dropout`, Check 3):** `.dc VSUP 3.60 3.00 -0.005` (`5 mV` steps) at `I_LOAD = 100 mA`, `V_EN = 2.0 V` via `10 kOhm`.
- **Shutdown sweep (`shdn`, Check 7):** `.dc vin_s 3.60 5.50 0.10` at `V_EN = 0.0 V` and `0.4 V` via `10 kOhm`, `100 kOhm` output bleed resistor to `0`, `I_SHDN = max(-I(VSUP), I(VGND))`.
- **AC PSRR & output noise (Checks 4, 5):** `.ac dec 10 10 10meg` (`VSUP AC 1`, `PSRR = -20*log10(|V(vout)|)`); `.noise v(vout) VSUP dec 10 10 100k` with `.print noise format=csv file=noise.csv onoise` (`V_n,rms = sqrt(trapz(onoise, 10..100k))`), plus shadow `.op` consistency and SOA checks.
- **Cold `uic` startup & live disable (`startup`, Check 8):** `.tran 2u 1.8m 0 2u uic` (`T_STOP = 1.8 ms`), `VSUP` DC (`3.60, 4.30, 5.50 V`), `VEN` via `10 kOhm`: `PWL(0 0 50u 0 52u 2.0 1.2m 2.0 1.202m 0 1.8m 0)` (`2 us` edges), `R_L = 330 Ohm` (`10 mA`, `C_NR = 100 nF / 10 mOhm`) or `R_L = 66 Ohm` (`50 mA`, `C_NR = 10 nF / 10 mOhm`), `C_OUT = 10 uF / 10 mOhm`; pre-enable `[20u, 48u]`, settled `[1.100m, 1.195m]`, post-disable `[1.75m, 1.80m]`; `|I(en)|` peak blanked `[0,5u]`, `[50u,55u]`, `[1.200m,1.205m]`.
- **Load step (`load_step`, Check 9):** Non-UIC `.tran 1u 450u 0 1u`, `ILOAD PWL(0 1m 50u 1m 51u 100m 250u 100m 251u 1m 450u 1m)` (`1 us` edges), `V_IN in {3.60, 4.30, 5.50 V}`, `V_EN = 2.0 V` via `10 kOhm`, `C_NR` (`10 mOhm` ESR); settled plateaus `[210u, 248u]` and `[410u, 450u]`; `|I(en)|` peak blanked `[0,5u]`, `[50u,55u]`, `[250u,255u]`.
- **Line step (`line_step`) & `0 mA` capacitive-load stability (`cap_stab`, Check 10):**
  - Line step: Non-UIC `.tran 1u 350u 0 1u`, `VSUP PWL(0 3.80 50u 3.80 60u 5.30 200u 5.30 210u 3.80 350u 3.80)` (`10 us` edges), `I_LOAD = 50 mA`, `C_OUT = 10 uF / 10 mOhm`, `C_NR = 100 nF / 10 mOhm`; settled plateaus `[160u, 198u]` and `[310u, 350u]`; `|I(en)|` peak blanked `[0,5u]`, `[50u,65u]`, `[200u,215u]`.
  - **`0 mA` capacitive-load stability perturbation:** Non-UIC `.tran 1u 350u 0 1u`, `I_LOAD = 0`, `V_EN = 2.0 V` via `10 kOhm`, applying a **`50 mV` supply step perturbation** `VSUP vin 0 PWL(0 4.30 50u 4.30 51u 4.35 150u 4.35 151u 4.30 350u 4.30)` (`1 us` edges) across `(C_OUT, ESR, C_NR) in {(1 uF, 5 mOhm, 10 nF), (10 uF, 100 mOhm, 100 nF), (47 uF, 5 mOhm, 470 nF)}` (`C_NR` with `10 mOhm` ESR); mean, ripple, and state consistency checked over `[300u, 350u]` (`|I(en)|` peak blanked `[0,5u]`, `[50u,56u]`, `[150u,156u]`).

## 4. Allowed Devices & Resource Budgets

`/app/circuit.spi` may contain only parameter-free `.subckt` / `.ends` blocks (no `.param`, `.model`, `.include`, `.lib`, `.options`, `.ic`, `.nodeset`, analysis cards, expressions `{...}`/`'...'`, `params:`, ideal passives/diodes/switches/sources/behavioral elements, or global ground literals `0`/`0.0`/`gnd!` — route ground through `gnd`).

- **MOSFETs (`M` prefix — NOT `X`)**: `M<name> d g s b <model> w=<W> l=<L> [m=<K>]` — `nfet_03v3`, `pfet_03v3` (`0.22u <= w <= 100u`, `0.28u <= l <= 50u`); `nfet_06v0` (`0.30u <= w <= 100u`, `0.60u <= l <= 50u`); `pfet_06v0` (`0.30u <= w <= 100u`, `0.50u <= l <= 50u`); `nfet_06v0_nvt` (`0.80u <= w <= 100u`, `1.80u <= l <= 50u`). Only `w`, `l`, and integer `m` (`1..10000`) are permitted; `nf`, `ad`, `as`, `pd`, `ps` are refused.
- **Vertical BJTs (`X` prefix)**: PNP `X<name> c b e <model> [m=<K>]` (`pnp_10p00x10p00`, `pnp_05p00x05p00`, `pnp_10p00x00p42`, `pnp_05p00x00p42`); NPN `X<name> c b e s <model> [m=<K>]` (`npn_10p00x10p00`, `npn_05p00x05p00`, `npn_00p54x16p00`, `npn_00p54x08p00`, `npn_00p54x04p00`, `npn_00p54x02p00`).
- **Poly resistors (`X` prefix)**: `X<name> a b sub <model> r_width=<W> r_length=<L> [m=<K>]` — `ppolyf_u`, `npolyf_u`, `ppolyf_u_1k`, `ppolyf_u_2k`, `ppolyf_u_3k` (`1u <= r_width <= 50u`, `1u <= r_length <= 1000u`, `a != b`).
- **MIM capacitors (`X` prefix)**: `X<name> top bot <model> c_width=<W> c_length=<L> [m=<K>]` — `cap_mim_1f0ff`, `cap_mim_1f5ff`, `cap_mim_2f0ff` (`5u <= c_width, c_length <= 100u`, `top != bot`).
- **Local subcircuits (`X` prefix)**: `X<name> <nodes> <subckt> [m=<K>]` (parameter-free, defined in `/app/circuit.spi`).
- **Mandatory flattened p-substrate ties to `gnd`**: every NMOS (`nfet_03v3`, `nfet_06v0`, `nfet_06v0_nvt`) bulk `b`, PNP collector `c` (pin 1), NPN substrate `s` (pin 4), and poly-resistor `sub` (pin 3).
- **Flattened budgets across `dut`** (all `m` multipliers and hierarchy expanded): total expanded devices `<= 800`; total expanded bipolar (PNP + NPN) devices `<= 64`; MOS gate area `sum(w * l * m) <= 60,000 um^2`; poly-resistor area `sum(r_width * r_length * m) <= 35,000 um^2`; total on-chip capacitance (MIM area + perimeter `2.383e-10 F/m` + MOS gate `4.32 fF/um^2` for 3.3 V / `2.21 fF/um^2` for 6 V + poly-resistor substrate `0.0885 fF/um^2`) `<= 250 pF`.

## 5. Pre-Flight Static Check & Container Simulation Setup

No pre-built testbenches are provided in the workspace; construct your own Xyce testbenches for electrical verification.

Run the static netlist, pinout, substrate-tie, and budget checker:

```bash
python3 /app/signoff/check_circuit.py /app/circuit.spi --require-subcircuit dut vin vout en nr gnd
```

Run Xyce 7.10 in batch mode (recommended nonlinear solver option: `.options nonlin searchmethod=2 maxstep=300 rhstol=1e-9`; omit `-r` on `.noise` decks using `.print noise format=csv`):

```bash
Xyce -r out.raw bench.cir
```

Required GF180MCU Xyce PDK header (note the mandatory `cap_mim` section):

```spice
.include "/opt/gf180/pdk/gf180mcuD/libs.tech/xyce/design.xyce"
.lib "/opt/gf180/pdk/gf180mcuD/libs.tech/xyce/sm141064.xyce" typical
.lib "/opt/gf180/pdk/gf180mcuD/libs.tech/xyce/sm141064.xyce" bjt_typical
.lib "/opt/gf180/pdk/gf180mcuD/libs.tech/xyce/sm141064.xyce" res_typical
.lib "/opt/gf180/pdk/gf180mcuD/libs.tech/xyce/sm141064.xyce" mimcap_typical
.lib "/opt/gf180/pdk/gf180mcuD/libs.tech/xyce/sm141064.xyce" cap_mim
.options device temp=27
.include "/app/circuit.spi"
```

Corner mapping: `tt -> (typical, bjt_typical, res_typical, mimcap_typical)`; `ss -> (ss, bjt_ss, res_ss, mimcap_ss)`; `ff -> (ff, bjt_ff, res_ff, mimcap_ff)`; `sf -> (sf, bjt_typical, res_typical, mimcap_typical)`; `fs -> (fs, bjt_typical, res_typical, mimcap_typical)` (always include `cap_mim`).
