# 4 Gbps CML-to-CMOS Converter (IHP SG13G2, ngspice)

This file is the complete public specification, netlist contract, and signoff reference for `/app/circuit.spi`. No pre-built electrical testbenches are shipped; build your own `ngspice` testbenches against the IHP SG13G2 PDK models in the container.

## Interface

`.subckt cml_to_cmos vdd vss vinn vinp ibias out outb`, with exactly that pin order.

- `vdd`, `vss`: supply rails, 1.2 V nominal (1.08–1.32 V across PVT). The benches tie `vss` to ground and ramp `vdd`
  linearly from 0 V to `supply`.
- `vinn`, `vinp`: differential CML inputs. Each pin is driven through a 50 ohm series source resistor from an ideal
  pulse/PWL voltage source behind a 0 V ammeter. Both input-source power and pin current/capacitance are metered, so
  `vinp`/`vinn` must remain high-impedance signal inputs and must not power the circuit.
- `ibias`: single bias current input. The bench forces 50 uA from `vdd` into `ibias` (ramping from 0 to 50 uA with
  `vdd`) in parallel with a 1 Mohm output resistance to `vdd`, so all bias current is drawn from and metered at `vdd`.
  `v(ibias)` must stay within `[0.15 V, supply - 0.20 V]` throughout every measurement window (current-source
  compliance).
- `out`, `outb`: complementary rail-to-rail CMOS outputs (`out` high when `vinp > vinn`, `outb` its complement). Each
  drives a 20 fF capacitive load to `vss` and nothing else.

Only IHP SG13G2 1.2 V lv MOS devices and PDK passives (`rsil`, `rppd`, `rhigh`, `cap_cmim`) are permitted; ideal
`R`/`C`/`L` and sources are rejected. "CML-to-CMOS converter" describes the design objective, not a topology rule: any
topology satisfying the netlist, instance/capacitance budget, and MOS SOA rules below is accepted and
graded solely on the external electrical behavior.

## Operating conditions

- **Input levels.** `vinp` and `vinn` move symmetrically in opposite directions about a common mode `Vcm` with 50 ps
  linear edges (0–100 %). The minimum differential swing is **200 mVppd** (±50 mV per pin, ±100 mV differential) and
  the overdrive swing is **600 mVppd** (±150 mV per pin, ±300 mV differential).
- **Common mode.** `Vcm` is fixed in volts (not tied to `vdd`) across **0.80–0.96 V** (nominal 0.88 V) at every supply
  from 1.08 V to 1.32 V, spanning supply-referenced CML near `vdd` at low supply (`0.96 V` at `1.08 V`) down to
  level-shifted or AC-recoupled CML at high supply (`0.80 V` at `1.32 V`).
- **Rate.** **2.0 GHz differential clock** (`T = 500 ps`) and **4.0 Gb/s NRZ data** (`UI = 250 ps`, Nyquist clock
  2.0 GHz).
- **Self-starting power-up.** Every transient starts from 0 V on every node (`uic`) with `vdd`, `ibias`, and the
  initial input DC levels ramping linearly from zero over `tramp`. The circuit must settle within the warm-up/preamble
  interval without pre-charged storage.

## Graded Test Fixtures

Grading runs two transient benches across the declared PVT grid (no pre-built testbenches are provided in `/app`):

| bench | stimulus | warm-up / measured |
|---|---|---|
| `tb_clk` | 4 copies in one transient: `0.80 V`, `0.88 V`, `0.96 V` CM at `200 mVppd`, and `0.88 V` CM at `600 mVppd`; 2.0 GHz clock (`500 ps` period, `50 ps` edges), `1.2 ns` ramp, `tstart = 2.5 ns` | 8 cycles warm-up, 16 cycles measured (`6.5–14.5 ns`) |
| `tb_prbs` | single copy at `0.88 V` CM, `200 mVppd`, 4.0 Gb/s (`250 ps` UI, `50 ps` edges), `1.2 ns` ramp, `tstart = 2.5 ns`, 10-bit preamble + unpublished-seed full 127-bit **PRBS7** (`x^7 + x^6 + 1`, up to 7 consecutive 1s and 6 consecutive 0s) + `00` | 10-bit preamble, 127 bits measured (`5.0–36.75 ns`) |

Every bench runs `.tran 2p <tstop> 0 2p uic`.

## Measurement definitions

Levels are fractions of `supply`: `vm = 0.5 * supply` for timing, `v90 = 0.9 * supply` and `v10 = 0.1 * supply` for full
swing and 10–90 % edge times. Every crossing is linearly interpolated between transient time points.

- **`clk_nerr` (`tb_clk`):** each copy applies a finite burst of `nwarm + ncyc + 1` clock pulses followed by a static
  low tail (`vinp < vinn`). Every rising zero crossing `in_r[k]` of `v(inp) - v(inn)` in `[w0, w1]` is paired with the
  next `out` rising `vm` crossing `r_o[k]` and `outb` falling `vm` crossing `f_ob[k]` (within `0.90 * T`), and the
  subsequent falling `f_o[k]` and rising `r_ob[k]`, plus the closing edge after the final burst pulse. Over the
  pulse-anchored spans `[r_o[0], r_o_next[-1]]` (for `out`) and `[f_ob[0], f_ob_next[-1]]` (for `outb`), counts of 50 %
  rises, 50 % falls, 90 % rises, and 10 % falls must each equal `ncyc`. After the closing pulse falls, zero further 50 %
  crossings may occur through `w1 + 2.4 * T` (eliminating modulo-period delay wrapping and free-running oscillators),
  and the static post-burst tail `[w1 + 1.7 * T, w1 + 2.3 * T]` must settle to `out <= 0.10` and `outb >= 0.90`
  (confirming non-inverted polarity after full warm-up). Any polarity error, extra tail crossing, missing/extra
  full-swing edge, or failed pairing sets `clk_nerr > 0` and fails closed on all clock timing/level metrics.
- **`dcd` (`tb_clk`):** worst-cycle duty-cycle distortion `|duty - 0.5| * 100 %` across all `ncyc` cycles, both `out`
  and `outb`, and all 4 copies, where `duty` is a cycle's high duration divided by its period.
- **`skew` (`tb_clk` + `tb_prbs`):** worst complementary crossing skew `max(|t_rise(out) - t_fall(outb)|, |t_fall(out) - t_rise(outb)|)` across every paired transition on both benches.
- **`tpd_max`, `trise`, `tfall` (`tb_clk`):** `tpd_max` is the worst delay from a pin differential zero crossing
  (`v(inp) - v(inn) = 0`) to the corresponding `out` or `outb` `vm` crossing across all `ncyc` cycles, both edge
  directions, both outputs, and all 4 copies. `trise` and `tfall` are the worst 10–90 % rise time and 90–10 % fall
  time across all cycles, both outputs, and all 4 copies.
- **`voh`, `vol` (`tb_clk`) and `vhi`, `vlo` (`tb_prbs`):** `v(out)` and `v(outb)` are first clamped to `[0, supply]`
  and normalized by `supply`. On `tb_clk`, `voh` (minimum) and `vol` (maximum) are the time averages of clamped rails
  over the central 40 % of every high and low phase. On `tb_prbs`, each bit is averaged over the central 20 % of a UI
  (`[ts - 0.10 * UI, ts + 0.10 * UI]`, where `ts = t_bit_center + tdel`) to form `vhi` (smallest expected-high sample)
  and `vlo` (largest expected-low sample) across all 127 bits on both `out` and `outb`. Clamping and plateau averaging
  prevent capacitive overshoot spikes from masking degraded steady-state rails.
- **`nerr`, `prbs_edge_err`, `tj`, `tdel` (`tb_prbs`):** each expected PRBS transition (determined from the ideal
  differential stimulus `sp0 - sn0`) is matched to its pin zero crossing `te_pin` and paired with the resulting `out` and
  `outb` `vm` crossings `co`, `cob`. `prbs_edge_err` checks that total 50 % transitions on `out` and `outb` over the
  PRBS span exactly equal the expected transition count (zero glitches or missing edges). `tdel` is the mean `co - te_pin`
  over all transitions; `tj` is the worst peak-to-peak crossing spread `max(off) - min(off)` across `out` and `outb`.
  `nerr` counts bit samples (out of `2 * nbits` = 254 on PRBS7) where an expected high is below `0.80` or an expected
  low is above `0.20`.
- **`power` (`tb_clk` + `tb_prbs`):** instantaneous supply power is `-v(vdd) * i(vdd)` (which includes the 50 uA `ibias`
  source and its 1 Mohm output resistor connected to `vdd`), plus non-negative average power drawn from each input source
  `max(avg(v(sp) * i(vap)), 0) + max(avg(v(sn) * i(van)), 0)`. For every copy, `power = max(p_win, p_h1, p_h2, p_all)`,
  where `p_win` averages over `[w0, w1]`, `p_h1` and `p_h2` over the two halves of `[w0, w1]`, and `p_all` divides total
  energy delivered over `[0, w1]` by `w1 - 0.5 * tramp`. Combined with `uic` startup and the 4 pF capacitance cap, this
  prevents hiding steady-state power in warm-up capacitors or late wake-up.
- **`cin`, `idc_in`, `ibias_min`, `ibias_headroom` (`tb_clk` + `tb_prbs`):** `idc_in` is the worst `|avg(i_pin)|` over
  `[w0, w1]` and each half-window across both input pins and all copies. On `tb_clk`, `cin` is the worst single-cycle
  bidirectional input capacitance `max(integ(max(i_pin, 0)), integ(max(-i_pin, 0))) / min(dv_pin, dvin_src)` sliced on
  flat input plateaus (`w0 + (m - 0.25)*T` to `+T`); if `dv_pin < 0.5 * dvin_src`, `cin` fails closed. `ibias_min` is
  `min(v(ib))` and `ibias_headroom` is `min(v(vdd) - v(ib))` over `[w0, w1]`.

## Coverage

Final grading uses a **30-point representative PVT bounding-box grid** across the declared 1.08–1.32 V, -40–125 °C
operating envelope (60 ngspice transient runs total):

1. **Nominal (1 point):** `mos_tt / res_typ / cap_typ` at `1.20 V, 27 °C`.
2. **Complete 7 × 2 × 2 bounding box (28 points):** all 7 MOS/passive process sections below crossed with both supply
   extremes (`1.08 V`, `1.32 V`) and both temperature extremes (`-40 °C`, `125 °C`):
   - `tt_typ`: `mos_tt`, `res_typ`, `cap_typ`
   - `ff_bcs`: `mos_ff`, `res_bcs`, `cap_bcs` (fast MOS + low R + low C)
   - `ss_wcs`: `mos_ss`, `res_wcs`, `cap_wcs` (slow MOS + high R + high C)
   - `fs_typ`: `mos_fs`, `res_typ`, `cap_typ` (fast NMOS / slow PMOS skew)
   - `sf_typ`: `mos_sf`, `res_typ`, `cap_typ` (slow NMOS / fast PMOS skew)
   - `tt_hl`: `mos_tt`, `res_wcs`, `cap_bcs` (high R / low C passive cross-corner)
   - `tt_lh`: `mos_tt`, `res_bcs`, `cap_wcs` (low R / high C passive cross-corner)
3. **Interior point (1 point):** one unpublished point inside the declared 1.08–1.32 V, -40–125 °C operating envelope.

Random local device mismatch (Monte Carlo), device thermal/flicker noise, and interconnect extraction beyond the PDK
compact models are not simulated.

## Scored checks

Every check is scored across all 30 PVT points and passes only when it holds at all of them:

| check | measured in | passes when |
|---|---|---|
| `clock_function` | `tb_clk` (all 4 input conditions) | `clk_nerr == 0` (exact 1:1 toggling, correct polarity, zero missing/extra full-swing edges) |
| `clock_dcd` | `tb_clk` (all 4 conditions, `out` & `outb`) | `dcd <= 5.0 %` at every point |
| `complementary_skew` | `tb_clk` + `tb_prbs` | `skew <= 25 ps` at every point |
| `clock_delay_and_slew` | `tb_clk` (all 4 conditions, `out` & `outb`, 20 fF) | `tpd_max <= 400 ps`, `trise <= 80 ps`, `tfall <= 80 ps` at every point |
| `output_levels` | `tb_clk` + `tb_prbs` (`out` & `outb`, clamped) | `voh >= 0.95` and `vol <= 0.05` (clock); `vhi >= 0.95` and `vlo <= 0.05` (PRBS7) |
| `prbs_bit_errors` | `tb_prbs` (4.0 Gb/s 127-bit PRBS7, 254 samples) | `nerr == 0` and `prbs_edge_err == 0` at every point |
| `prbs_jitter` | `tb_prbs` (4.0 Gb/s PRBS7, worse of `out`/`outb`) | `tj <= 30 ps` peak-to-peak DDJ at every point |
| `prbs_delay_and_spread` | `tb_prbs` (4.0 Gb/s PRBS7) | `tdel <= 400 ps` at every point and `max(tdel) - min(tdel) <= 160 ps` across the 30-point PVT grid |
| `power` | `tb_clk` (worst of 4 copies) + `tb_prbs` | total anti-reservoir metered power `<= 2.0 mW` at every point |
| `input_and_bias_integrity` | `tb_clk` + `tb_prbs` | `cin <= 60 fF` per input pin, `|I_in_dc| <= 5.0 uA` per input pin, `v(ibias) >= 0.15 V` and `v(vdd) - v(ibias) >= 0.20 V` |

**Reward.** Final reward is `1` if and only if all 10 checks pass with zero signoff-rule violations, and `0` otherwise.
Grading runs the nominal point of both benches first as a fast function gate: if nominal fails `clock_function`,
`prbs_bit_errors`, or a signoff rule, the remaining PVT points are skipped and reward is `0`.
`input_and_bias_integrity` is also an integrity check. `reward.json` reports strictly flat numeric fields (`reward`,
`tests_total`, `tests_passed`, and `check_<name>` as 1/0); `new-ctrf.json` records per-check messages.

## IHP SG13G2 Device Guide and Signoff Rules

All grading decks load the IHP SG13G2 PDK libraries under `$IHP_PDK_ROOT/libs.tech/ngspice/models/`
(`cornerMOSlv.lib`, `cornerRES.lib`, and `cornerCAP.lib`; `$IHP_PDK_ROOT` is `/opt/ihp/pdk/ihp-sg13g2`) with the PDK's
OSDI `.spiceinit` (copied into `/app/.spiceinit` and `/home/agent/.spiceinit`) plus `set ngbehavior=hsa`,
`set num_threads=1`, and `set filetype=binary`. Every PDK device is a subcircuit (`X` instance); values take SPICE
scale suffixes (`f`, `p`, `n`, `u`, `m`, `k`, `meg`, `g`, `t`).

| device | terminals | parameters (all others rejected) | valid geometry |
|---|---|---|---|
| `sg13_lv_nmos`, `sg13_lv_pmos` (1.2 V core CMOS) | `d g s b` | `w`, `l` (required), `ng` fingers, `m` | `l` `0.13u–10u`, `w/ng` `0.15u–10u`, `ng >= 1`, `m` `1–100` |
| `rsil` (~7 ohm/sq), `rppd` (~260 ohm/sq), `rhigh` (~1.36 kohm/sq) | `p n bn` | `w`, `l` (required), `m` | `w >= 0.5u`, `l >= 0.5u`, `m` `1–100` |
| `cap_cmim` (~1.5 fF/um² MIM capacitor) | `p n` | `w`, `l` (required), `m` | `w` and `l` `1.14u–75u`, `m` `1–100` |

Note that `w` on `sg13_lv_nmos` and `sg13_lv_pmos` is the **total** device width across all `ng` fingers, so `w/ng` is
the single-finger width (`0.15u–10u`). Example instances:

```spice
XM1 d g s vss sg13_lv_nmos w=6u l=0.13u ng=2 m=1
XM2 d g vdd vdd sg13_lv_pmos w=14u l=0.13u ng=4 m=1
XR1 vdd n1 vss rppd w=0.8u l=10u m=1
XC1 n1 n2 cap_cmim w=5u l=5u m=1
```

Breaking any rule below in any graded simulation scores `0`:

- **Netlist & silicon budget.** `/app/circuit.spi` holds only `.subckt` blocks (optional `.end` ignored). Inside
  subcircuits, only `X` instances of the allowed PDK devices above or parameter-free local subcircuits (no `m=` on
  local subcircuits, no recursion) are permitted. Ideal `R`, `C`, `L`, `K`, and all independent/controlled/behavioral
  sources are forbidden. Every parameter value is a finite numeric literal with an optional SPICE scale suffix; `ng`
  and `m` are whole numbers >= 1 (`m <= 100`). No `.param`, `.include`, `.lib`, `.model`, analyses, or other
  dot-directives; no comment line starting with `*#` or containing `ng_script`; no `{`, `}`, quotes, `;`, or `$`; no
  node named `0`, `gnd`, or `gnd!` (use `vss`). Local subcircuit names must not start with `sg13`, `rsil`, `rppd`,
  `rhigh`, or `cap_cmim`. The top subcircuit must contain `1` to `120` flattened PDK device instances, and total
  estimated on-die capacitance (`cap_cmim` at `1.5 fF/um²`, `sg13_lv` MOS gates at `13 fF/um²`, poly resistors at
  `0.1 fF/um²`, each times `m`) must not exceed **4 pF**. Every `sg13_lv_nmos` bulk (`b`) and every resistor substrate
  terminal (`bn`) must connect to `vss`.
- **Transient voltage ratings & junctions.** At every transient time point across every DUT copy, every
  `sg13_lv_nmos` and `sg13_lv_pmos` must satisfy `|Vgs|`, `|Vgd|`, `|Vds|`, and `|Vgb|` `<= 2.0 V` (+ 1 mV tolerance),
  and no MOS bulk-source or bulk-drain junction may be forward biased by more than `0.7 V` (+ 1 mV tolerance).
- **Convergence & per-run budget.** A run that fails to converge retries once with
  `.options gminsteps=50 srcsteps=50 itl1=1000 itl2=500 itl4=200` and, if still unconverged, once more with
  `method=trap`, all within a 180 s per-run wall-clock budget.

Run the static pre-flight check before finishing:

```bash
python3 /app/signoff/check_circuit.py /app/circuit.spi
```
