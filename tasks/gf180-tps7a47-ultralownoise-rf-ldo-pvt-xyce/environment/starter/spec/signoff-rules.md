# Signoff Rules (GF180MCU / Xyce 7.10)

Every netlist is validated statically before simulation (`check_circuit.py`) and dynamically across every operating point, DC sweep point, and transient time point (`tps7a47_sim.py`). Any violation sets the score to `0`.

## 1. Static Netlist & Budget Rules

1. Only `.subckt` / `.ends` blocks are allowed (no `.param`, `.model`, `.include`, `.lib`, `.options`, `.ic`, `.nodeset`, or analysis cards inside `/app/circuit.spi`).
2. `.subckt` headers must contain pin names only — parameters (`=`, `params:`, `{...}`, `'...'`) are refused.
3. Only GF180MCU PDK devices listed in `netlist-guide.md` and parameter-free local subcircuits are allowed; ideal resistors, capacitors, inductors, diodes, switches, behavioral elements, and sources are refused.
4. Global ground literals (`0`, `0.0`, `gnd!`) are refused; tie ground through the `gnd` pin of `dut`.
5. Non-shorted passives: poly resistors must have `a != b` and MIM capacitors must have `top != bot`.
6. Flattened resource budgets over `dut` (all `m` multipliers and subcircuit hierarchy expanded):
   - Total expanded devices: `<= 800`
   - Total expanded bipolar (PNP + NPN) devices: `<= 64`
   - Total MOS gate area `sum(w * l * m)`: `<= 60,000 um^2`
   - Total poly-resistor area `sum(r_width * r_length * m)`: `<= 35,000 um^2`
   - Total on-chip capacitance (MIM area + perimeter `2.383e-10 F/m` + MOS gate `4.32 fF/um^2` for 3.3 V / `2.21 fF/um^2` for 6 V + poly-resistor substrate `0.0885 fF/um^2`): `<= 250 pF`

## 2. Flattened P-Substrate Tie Rules

In GF180MCU bulk p-substrate CMOS:
- Every NMOS (`nfet_03v3`, `nfet_06v0`, `nfet_06v0_nvt`) bulk pin `b` must resolve to top-level `gnd`.
- Every vertical PNP collector pin `c` (pin 1) must resolve to top-level `gnd`.
- Every vertical NPN substrate pin `s` (pin 4) must resolve to top-level `gnd`.
- Every poly-resistor substrate pin `sub` (pin 3) must resolve to top-level `gnd`.

PMOS devices reside in isolated N-wells and may tie their bulk `b` to `vin`, an internal regulated rail, or their local source node (subject to SOA and junction-bias checks).

## 3. Signoff Rewriting

Before invoking Xyce, `tps7a47_sim.py` rewrites `/app/circuit.spi`:
- Every `X`-line with `m=K` is expanded into `K` parallel copies.
- Every `M`-line receives GF180MCU xschem diffusion geometry from its `w`:
  `ad = as = w * 0.18u`, `pd = ps = 2 * (w + 0.18u)`.

## 4. Safe Operating Area (SOA) & Junction Bias Ratings

Checked on every flattened MOS and BJT instance in every DUT copy across every operating point (including shadow `.op` checks on `.noise` and `.ac` benches), DC sweep point, and every transient time point (`1 mV` numerical tolerance):

| Device Family | Max Terminal / Reverse Rating | Max `|V_gb|` | Max pn-Junction Forward Bias |
|---|---|---|---|
| `nfet_03v3`, `pfet_03v3` | `4.0 V` (`|V_gs|, |V_gd|, |V_ds|, rev V_db/V_sb`) | `5.5 V` | `0.40 V` (all DC, OP, and transient points) |
| `nfet_06v0`, `pfet_06v0`, `nfet_06v0_nvt` | `6.6 V` (`|V_gs|, |V_gd|, |V_ds|, rev V_db/V_sb`) | `7.5 V` | `0.40 V` (all DC, OP, and transient points) |
| PMOS N-well-to-substrate (`V_b` vs `gnd`) | `6.6 V` reverse (`V_b <= 6.6 V`) | — | `0.40 V` forward (`V_b >= -0.40 V`, all points) |
| Vertical `pnp_*` / `npn_*` | `6.6 V` (`|V_ce|, |V_cb|, |V_be|, rev V_cs`) | — | `0.40 V` collector/substrate forward bias (all DC, OP, and transient points) |

## 5. Exact KCL Current Metering & Timestep Discipline

- Every DUT `gnd` pin connects to ground through an ideal `0 V` ammeter (`VGND`), directly measuring exact internal ground current `I_gnd` across no-load, full-load, dropout, startup, load-step, line-step, and shutdown modes.
- Every `en` pin is driven through a finite `10 kOhm` source resistor with `|I(en)|` metered across all DC sweeps (`<= 2.0 uA`) and full transient windows (`<= 2.0 uA` window average, `<= 5.0 uA` post-`5 us` edge-blanked peak).
- Cold `uic` startup verifies zero `t=0` back-powering (`V_OUT <= 50 mV`, `I_IN <= 5 uA` while `en = 0`).
- Every `.tran` bench enforces an explicit maximum timestep `TMAX` (`1 us` on load-step & line/cap stability, `2 us` on startup/disable).
