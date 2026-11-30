# Netlist guide: GF180MCU with VACASK

The design is simulated with **VACASK 0.3.4**, whose netlist language is not
SPICE: it is closer to Spectre. `/app/pll_blocks.sim` holds only subcircuit
definitions. The benches load the models and include it like this, and the
design file must not contain these lines:

```text
include "gf180_vacask_common.lib"
include "design.lib"
include "mos_tt.lib"         // mos_ff, mos_ss, mos_fs, mos_sf
include "res_tt.lib"         // res_ff, res_ss
include "mimcap_tt.lib"      // mimcap_ff, mimcap_ss
include "moscap_tt.lib"      // moscap_ff, moscap_ss
include "pll_kit.lib"        // task kit: nfet33, pfet33
include "pll_inductors.lib"  // task kit inductors (inductors.md)
include "pll_blocks.sim"
include "pll_atop.sim"       // only for full-chip benches
```

The benches name your design file `dut.sim` (a copy of `/app/pll_blocks.sim`
in the run folder). VACASK finds the library files through `.vacaskrc.toml`
(a copy is in `/app`, `/app/testbench` and the home folder), which must be in
the folder VACASK starts in. Do not call `vacask` directly from a script: use
`signoff/run_bench.py` or `pll_signoff.run_vacask()`, which put that file in
place, reuse the compiled PDK models and handle hosts where VACASK cannot
wait for its Verilog-A compiler.

## Syntax

- One statement per line. A line ending in `\` continues on the next; a line
  break inside `( )` is also ignored.
- Comments: `//` to the end of the line, or `/* ... */`.
- Names are case-sensitive and start with a letter or `_`.
- A subcircuit:

  ```text
  subckt name (port1 port2 ...)
    instance lines
  ends
  ```

- An instance: `name (node1 node2 ...) master param=value ...`. The node list
  is in parentheses and follows the master's terminal order.
- Values are plain numbers with an optional SI prefix and no unit:
  `a f p n u m k M G T`, or `meg`, or an exponent (`1e-6`), but not both
  (`1e-6u` is refused). **`M` is mega and `m` is milli.** Write `2u`, not `2um`.
- Node `0` (global ground) may not be used: connect to the `vssa` / `vssd` ports.

## What the design file may contain

Only `subckt` ... `ends` blocks, not nested, and inside them instances of the
cells below or of subcircuits defined in the same file (helper cells are
fine; the six block subcircuits themselves are instantiated only by the fixed
top level). A subckt name may not reuse a name that the PDK libraries, the kit,
the simulator or the benches already define (the eligibility check lists them in
`LIBRARY_NAMES`; the benches define the models `v`, `i` and `vcobeh`), start with one of the name prefixes the PDK libraries use
for their own cells (`KIT_PREFIX`: `nfet_`, `pfet_`, `cap_`, `ppolyf_`,
`npolyf_`, `nplus_`, `pplus_`, `nwell`, `nwp`, `diode_`, `np_`, `pn_`, `npn_`,
`pnp_`, `efuse`, `fox_`, `ind_`, `pll_`, `gf180_`, `sp_`, and `rm` or `tm`
followed by a digit) or end in `__` and a number (binned model cards). Parameters, `$` names, expressions, `parameters`, `model`,
`include`, `load`, `@if`, `global`, `ground`, `control` and `embed` statements
are not allowed. Subcircuit instances take no parameters.

| Cell | Terminals | Parameters (all others are refused) |
|---|---|---|
| `nfet33` | `(d g s b)` | 3.3 V NMOS. `w` total width 0.23u to 5000u and `l` 0.28u to 50u (both required), `nf` fingers 1 to 1000 with a finger width `w/nf` of 0.23u to 100u (0.22u computes just below the edge of the smallest model bin and cannot be simulated), `m` parallel devices 1 to 10000. `b` is the p-substrate and must be `vssa` or `vssd` |
| `pfet33` | `(d g s b)` | 3.3 V PMOS, same parameters. `b` is its n-well: a supply, its source, or another node |
| `ppolyf_u` | `(1 2 3)` | poly resistor, about 350 ohm/square: `r_width` 0.8u to 50u, `r_length` 1u to 2000u (both required). Terminal 3 is the substrate (`vssa` or `vssd`). Its flicker noise is switched off in the task's model library (VACASK cannot evaluate the PDK's non-integer flicker exponent for a negative current); thermal noise is kept |
| `ppolyf_u_1k` | `(1 2 3)` | poly resistor, about 1 kohm/square: `r_width` 1u to 50u, `r_length` 1u to 2000u |
| `ppolyf_u_3k` | `(1 2 3)` | poly resistor, about 3 kohm/square: `r_width` 1u to 50u, `r_length` 1u to 2000u |
| `cap_mim_2f0_m2m3_noshield` | `(1 2)` | MIM capacitor, about 2 fF/um2: `c_width`, `c_length` 5u to 100u (both required) |
| `cap_nmos_03v3` | `(1 2)` | NMOS gate capacitor (inversion), about 4 fF/um2 above 0.9 V: `c_width`, `c_length` 1u to 100u. Terminal 1 is the gate, terminal 2 must be `vssa` or `vssd` |
| `cap_nmos_03v3_b` | `(1 2)` | accumulation-mode MOS varactor (NMOS in n-well): `c_width` 1u to 50u, `c_length` 0.5u to 50u. Terminal 1 is the gate, terminal 2 the well. About 4 fF/um2 at V(1,2) = +1.5 V and 1 fF/um2 at −1.5 V |
| `ind_sym_1n0`, `ind_sym_1n5`, `ind_sym_2n0`, `ind_sym_2n5`, `ind_sym_3n0`, `ind_sym_3n5`, `ind_sym_4n0`, `ind_sym_4n5`, `ind_sym_5n5`, `ind_sym_6n5`, `ind_sym_8n0` | `(a b ct sub)` | centre-tapped symmetric inductors of the task kit, 1 to 8 nH between `a` and `b`; the list, with Q and planning area, is in [`inductors.md`](inductors.md). No parameters. `sub` must be `vssa` or `vssd` |

Notes on the devices:

- `nfet33` / `pfet33` are kit wrappers around the PDK devices `nfet_03v3` /
  `pfet_03v3`. `w` is the total width of the `nf` fingers; `m` multiplies the
  whole device. The PDK model cards are binned by width (0.22-0.5, 0.5-1.2,
  1.2-10 and 10-100 um) and the kit selects the card from the finger width
  `w/nf`, so a finger may be at most 100 um wide: `w=400u nf=40` is fine,
  `w=400u` alone is refused.
- The wrappers add the source/drain junction area and perimeter of the PDK
  schematic symbol: 0.18 um of diffusion on each side of a gate, shared
  between neighbouring fingers, so the drain of an even `nf` has half the
  junction of `nf=1`. The bare PDK subcircuits default to zero junction area
  and may not be instantiated.
- With device mismatch on (the Monte Carlo bench), the threshold and gain
  mismatch of an instance follow its whole gate area, `w` x `l` x `m`.
  Separate instances vary independently. Resistors and MIM capacitors have no
  mismatch model here.
- The inductors and their models are described in
  [`inductors.md`](inductors.md). Their loss follows the resistor corner and
  the temperature of the bench.
- The MOS capacitor and varactor models are lossless and the MIM model has no
  bottom-plate parasitic; that is how the PDK models them.
- There is no ideal resistor, capacitor, inductor or source in a design file.

Example:

```text
// a helper cell and its use inside a block
subckt inv (a y vdd vss)
  xp (y a vdd vdd) pfet33 w=2.4u l=0.28u
  xn (y a vss vss) nfet33 w=1u l=0.28u
ends

subckt loop_filter (vdda vssa vddd vssd vctrl lfr2 lfr1 lfr0)
  xi (lfr0 s0 vddd vssd) inv
  xc1 (vctrl x) cap_mim_2f0_m2m3_noshield c_width=80u c_length=80u
  xr1 (x vssa vssa) ppolyf_u_1k r_width=2u r_length=60u
  ...
ends
```

Hierarchical node names in raw files join the instance path with `:`. In the
block benches the block under test is instance `xdut`, so node `x` above is
`xdut:x`; in full-chip benches the blocks are `xdut:xbias`, `xdut:xpfd`,
`xdut:xlf`, `xdut:xvco`, `xdut:xclk`, `xdut:xtst`.

The grader runs this eligibility check before any simulation; a failure scores 0:

```bash
python3 /app/signoff/check_circuit.py /app/pll_blocks.sim --area
```

## VACASK bench cheat sheet

Benches (not the design file) use these; the public benches in `/app/testbench` are complete examples.

```text
model v vsource                            // sources need a model line
model i isource
vdd (vdda 0) v dc=3.3 mag=1                // DC value, AC excitation
vin (in 0) v type="pulse" val0=0 val1=3.3 delay=1n rise=100p fall=100p width=12n period=25n
vs (in 0) v type="sine" sinedc=1.1 ampl=0.2 freq=1.28G
ib (0 ibias) i dc=10u                      // current flows from the first node to the second through the source
cl (out 0) gf180_default_mod_c c=50f       // ideal C / R, for benches only
control
  var vc=1.65                              // circuit variable, usable in instance values
  options temp=27 abstol=1e-9              // temperature; abstol=1e-9 is needed in oscillator transients
  save v(out) i(vdd) v('xdut:x')           // quote hierarchical names
  sweep vc variable="vc" values=[0.8, 1.65, 2.5]
    analysis tr tran stop=100n step=10p maxstep=10p
  analysis ac1 ac from=1k to=1G mode="dec" points=20
  analysis op1 op
endc
```

Things that cost time if you do not know them:

- An oscillator has an exactly symmetric operating point and will not start
  on its own in a noiseless simulation. The benches start it with transient
  noise: `analysis tr tran ... noisefmax=6e9 noisefmin=1e6 noisescale=1 noiseseed=1`
  together with `options tran_lteratio=1e6` and `step` equal to `maxstep`
  (a fixed time step; with the default step control transient noise is ten
  times slower).
- Without `options abstol=1e-9` an RF transient can stop with "Timestep too small".
- VACASK returns exit code 0 when an analysis aborts; read the log
  (`pll_signoff.run_vacask()` raises an error for you).
- Raw files are named after the analysis (`tr.raw`), so run one bench per folder.
- VACASK is single-threaded for circuits of this size: run several benches
  in parallel instead of giving one bench more threads.
