# GF180MCU 3.30 V / 100 mA Ultra-Low-Noise RF LDO Specification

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
| | | DC load regulation (`0 .. 100 mA` full span at `3.60`, `4.30`, `5.50 V`) | `<= 10.0 mV` |
| 3 | `dropout_voltage` | `V_DO = V_IN - V_OUT` where `V_OUT` drops `2 %` below `V_OUT(3.60 V, 100 mA)` across PVT | `<= 200 mV` (and `V_OUT(3.60 V, 100 mA) >= 3.2175 V`) |
| 4 | `output_noise` | Integrated output noise `10 Hz .. 100 kHz` (`V_IN = 4.30 V`, `C_OUT = 10 uF`, `C_NR = 100 nF`, `I_LOAD = 50 mA` nom; `1, 50, 100 mA` PVT) | `<= 10.0 uVrms` nom (`tt, 27 °C, 50 mA`), `<= 15.0 uVrms` PVT |
| 5 | `psrr_wideband` | Supply-to-output rejection (`10 Hz .. 10 MHz`, `C_OUT = 10 uF`, `C_NR = 100 nF`, `I_LOAD = 1, 50, 100 mA`): `V_IN = 4.30 / 5.50 V` | `>= 70 dB @ 1 kHz`, `>= 50 dB @ 100 kHz` |
| | | Low-headroom `V_IN = 3.80 V` (`500 mV` headroom) | `>= 60 dB @ 1 kHz`, `>= 40 dB @ 100 kHz` |
| | | Peak supply-to-output transfer over `10 Hz .. 10 MHz` | `<= 0 dB` (no gain peaking) |
| 6 | `quiescent_and_pin_current` | No-load (`0 mA`) ground current `I_Q` (`tt, 4.30 V, 27 °C` / PVT `3.60 .. 5.50 V`) | `<= 180 uA` nom / `<= 250 uA` PVT |
| | | Exact KCL loaded/dropout/OP/plateau ground current `I_gnd` (`0 .. 100 mA`) | `<= 350 uA` across PVT |
| | | Wake-up window-average `I_gnd` during startup | `<= 1.5 mA` |
| | | Enable pin current `|I(en)|` (`V_EN = 0, 0.4, 2.0, V_IN` via `10 kOhm`, DC & full transient windows) | `<= 2.0 uA` DC / transient window avg, `<= 5.0 uA` post-`5 us` edge-blanked peak |
| | | `nr` pin voltage bounds (`0 .. V_IN`, DC & startup) | `0.0 V <= V(nr) <= V_IN` (±50 mV) |
| 7 | `shutdown_mode` | `V_EN = 0.0 V` and `0.4 V` across `V_IN = 3.60 .. 5.50 V` & PVT (`100 kOhm` bleed) | `I_SHDN <= 5.0 uA`, `V_OUT <= 50 mV` |
| 8 | `startup_and_enable_sequence` | Cold `uic` enable (`0 -> 2.0 V` at `50 us`) & disable (`2.0 -> 0 V` at `1.20 ms`), `C_OUT = 10 uF`, `C_NR = 100 nF / 10 mA` & `10 nF / 50 mA` | Pre-enable: `V_OUT <= 50 mV`, `I_IN <= 5 uA`; wake-up into `3.300 V ± 2.5 %` `<= 1.0 ms`, peak `<= 3.55 V`, ripple `<= 5.0 mV pp`; post-disable (`t >= 1.75 ms`): `V_OUT <= 100 mV`, `I_IN <= 5 uA` |
| 9 | `load_step_transient` | Fast load steps `1 mA <-> 100 mA` (`1 us` rise/fall) across `C_OUT = 1 uF/5mOhm`, `10 uF/10mOhm`, `47 uF/5mOhm` (`C_NR = 100 nF`) and `10 uF/100mOhm` (`C_NR = 10 nF`) | Peak `|V_OUT - 3.300 V| <= 150 mV` (`1 uF`) / `<= 100 mV` (`10/47 uF`), settle into `±2.5 %` `<= 100 us`, plateau ripple `<= 5.0 mV pp` |
| 10 | `line_transient_and_cap_stability` | Line step `3.80 <-> 5.30 V` (`10 us` edge, `50 mA`, `10 uF`) + `0 mA` no-load stability (`1 uF/5mOhm/10 nF`, `10 uF/100mOhm/100 nF`, `47 uF/5mOhm/470 nF`) | Line step: `|V_OUT - 3.300 V| <= 60 mV`, settle `<= 100 us`, ripple `<= 5.0 mV pp`; `0 mA` copies: mean within `3.300 V ± 2.5 %`, ripple `<= 5.0 mV pp` |

## 3. Integrity & Gate Checks

- **`function_gate`**: Verified regulating `3.30 V` output across DC, dropout, and nominal enable wake-up.
- **`signoff_rules`**: Zero static netlist/budget/substrate-tie errors and zero dynamic MOS/BJT SOA or pn-junction forward-bias (`> 0.40 V`) violations across every DC, OP (including shadow `.op` on `.noise`/`.ac`), and transient time point.
- **`state_consistency`**: Steady-state `V_OUT` (`<= 15 mV`) and `I_gnd` (`<= 15 % + 5 uA`) in AC OP, noise shadow OP, startup settled window, and transient plateaus must match the DC bench operating point at the same `(corner, V_IN, T, I_LOAD)`.

## 4. Development Workflow

```bash
python3 /app/signoff/check_circuit.py /app/circuit.spi --require-subcircuit dut vin vout en nr gnd
python3 /app/signoff/run_bench.py --all
```
