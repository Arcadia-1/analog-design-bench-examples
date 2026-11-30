# GF180MCU integer-N charge-pump PLL, analog top: specification

You design the six analog blocks of an integer-N charge-pump PLL in the
GF180MCU process (3.3 V MOS, variant A metal stack with a 30 kÅ top metal),
simulated with VACASK 0.3.4. The top level `pll_atop` is fixed and only wires
the six blocks together ([`../pll_atop.sim`](../pll_atop.sim)); the digital
controller (registers, calibration state machine, lock detector) is outside
and drives the pins described here.

- VCO range 0.8–1.6 GHz in two bands, 32 sub-bands each
- reference 20–160 MHz, reference divider R = 1–4, feedback divider N = 10–255
- output divider P = 1 / 2 / 4 / 8, output 0.2–1.6 GHz, complementary CMOS outputs
- third-order type-II loop with an on-chip passive loop filter (resistors,
  capacitors and switches; L1 bounds the power it takes from its pins)

**Deliverables**

| File | Content |
|---|---|
| `/app/pll_blocks.sim` | the six block subcircuits `bias_gen`, `pfd_cp`, `loop_filter`, `vco`, `clock_path`, `analog_test` (and any helper subcircuits), in the netlist subset of [`netlist-guide.md`](netlist-guide.md) |
| `/app/config.json` | for each frequency point F01–F16 the settings you choose: `band`, `capb`, `icp`, `lfr` (integers), in the layout of the file supplied |

Grading is pass/fail: every check of section 6 must pass. Only the two files
above are graded, exactly as they are when your time ends.

## 1. Frequencies

FPFD = FREF / R, FVCO = FREF × N / R, FOUT = FVCO / P.

| Setting | Pins | Meaning |
|---|---|---|
| N | `ndiv7..ndiv0` | feedback ratio, every integer 10–255 |
| R | `refdiv1..0` | R = code + 1 |
| P | `postdiv1..0` | P = 2^code |
| band | `band` | 0: low band, must cover 0.80–1.20 GHz; 1: high band, must cover 1.12–1.60 GHz |
| sub-band | `capb4..0` | 0–31; at a fixed band and VCTRL the frequency falls as the code rises |
| ICP | `icp3..0` | charge-pump current 20 µA × (code + 1) |
| RLF | `lfr2..0` | loop-filter resistor Rnom × (0.7 + 0.075 × code); Rnom is yours to choose |

Frequency points. `config.json` gives your `band`, `capb`, `icp`, `lfr` for each:

| Point | FREF (MHz) | R | N | FVCO (GHz) | P | FOUT (GHz) |
|---|---:|---:|---:|---:|---:|---:|
| F01 | 40 | 1 | 32 | 1.28 | 1 | 1.28 |
| F02 | 80 | 1 | 10 | 0.80 | 1 | 0.80 |
| F03 | 40 | 1 | 25 | 1.00 | 1 | 1.00 |
| F04 | 80 | 1 | 15 | 1.20 | 1 | 1.20 |
| F05 | 40 | 1 | 35 | 1.40 | 1 | 1.40 |
| F06 | 80 | 1 | 20 | 1.60 | 1 | 1.60 |
| F07 | 40 | 1 | 32 | 1.28 | 2 | 0.64 |
| F08 | 40 | 1 | 32 | 1.28 | 4 | 0.32 |
| F09 | 80 | 1 | 10 | 0.80 | 4 | 0.20 |
| F10 | 80 | 1 | 20 | 1.60 | 8 | 0.20 |
| F11 | 20 | 1 | 64 | 1.28 | 1 | 1.28 |
| F12 | 20 | 1 | 80 | 1.60 | 1 | 1.60 |
| F13 | 160 | 1 | 10 | 1.60 | 1 | 1.60 |
| F14 | 160 | 2 | 16 | 1.28 | 1 | 1.28 |
| F15 | 120 | 3 | 32 | 1.28 | 1 | 1.28 |
| F16 | 160 | 4 | 20 | 0.80 | 1 | 0.80 |

## 2. Top level and blocks

Top-level pins of `pll_atop`: supplies `vdda vssa vddd vssd`; `fref` (CMOS
reference clock), `ibias` (10 µA flows **into** the pin from an external
source), `foutp foutn` (outputs), `atest` (analog test output), `vctrl_test`
(external tuning input); controls `rst_n pll_en pll_byp out_en`,
`ndiv7..0 refdiv1..0 postdiv1..0 icp3..0 lfr2..0 band capb4..0`,
`vcforce vctest_en atsel1..0`; monitor outputs `pfd_ref_o pfd_fb_o`. All
controls are static CMOS levels (0 V or the supply voltage); bit 0 is the LSB.

Block ports (binding, in this order; the first four pins of every block are the supplies):

```text
bias_gen    (vdda vssa vddd vssd ibias rst_n pll_en pll_byp vb0 vb1 vb2 vb3)
pfd_cp      (vdda vssa vddd vssd ckref ckfb vctrl rst_n pll_en pll_byp vcforce vctest_en
             icp3 icp2 icp1 icp0 vb0 vb1 vb2 vb3 icp_mon)
loop_filter (vdda vssa vddd vssd vctrl lfr2 lfr1 lfr0)
vco         (vdda vssa vddd vssd vctrl vcop vcon rst_n pll_en pll_byp
             band capb4 capb3 capb2 capb1 capb0 vb0 vb1 vb2 vb3 vtail_mon)
clock_path  (vdda vssa vddd vssd fref vcop vcon ckref ckfb pfd_ref_o pfd_fb_o foutp foutn
             rst_n pll_en pll_byp out_en ndiv7 ndiv6 ndiv5 ndiv4 ndiv3 ndiv2 ndiv1 ndiv0
             refdiv1 refdiv0 postdiv1 postdiv0)
analog_test (vdda vssa vddd vssd vctrl vctrl_test atest rst_n pll_en pll_byp vcforce vctest_en
             atsel1 atsel0 icp_mon vtail_mon vb0 vb1 vb2 vb3)
```

Nets between blocks:

| Net | From → to | Contract |
|---|---|---|
| `vctrl` | `pfd_cp`, `analog_test` → `loop_filter`, `vco` | loop node; operating window 0.8–2.5 V. The VCO may draw no DC current from it. `pfd_cp` drives it only with the charge pump; the mid-point force, the reset divider and the external-tuning switch belong to `analog_test` (P3 counts every current `pfd_cp` sends into `vctrl` in mid-point mode as charge-pump leakage) |
| `vcop`, `vcon` | `vco` → `clock_path` | complementary VCO output. Single-ended peak amplitude at least 0.20 V into 40 fF per side, at any common-mode level. The clock path must work with that amplitude at any common-mode level from 0.6 V to 2.4 V and may load each node with at most 40 fF and 200 µS |
| `ckref`, `ckfb` | `clock_path` → `pfd_cp` | rail-to-rail pulses at FREF/R and FVCO/N; the PFD acts on rising edges. High time and low time at least 1.0 ns each. The feedback divider taps the VCO before ÷P and before output gating. The clock path drives 20 fF on each in its benches; `pfd_cp` may load each with at most 20 fF and 10 µS |
| `vb0..vb3` | `bias_gen` → `pfd_cp`, `vco`, `analog_test` | analog bias bus; the meaning of the four wires is yours |
| `icp_mon` | `pfd_cp` → `analog_test` | a copy of the charge-pump unit current, 20 µA, sourced by `pfd_cp`. In the charge-pump benches, which have no `analog_test`, the net is left as it is in closed-loop operation: open (1 GΩ to ground) |
| `vtail_mon` | `vco` → `analog_test` | a VCO bias voltage for observation |

Modes, in priority order:

| # | Mode | Condition | Required behaviour |
|---|---|---|---|
| 1 | Reset | `rst_n = 0` | VCO, charge pump, bias and outputs off; dividers and PFD reset; FOUTP = FOUTN = low; VCTRL preset to VDDA/2 |
| 2 | Bypass | `rst_n = 1`, `pll_byp = 1` | `pll_en` ignored, PLL core off. `out_en = 1`: FOUTP = FREF (not divided), FOUTN its inverse. `out_en = 0`: both low |
| 3 | Shutdown | `rst_n = 1`, `pll_byp = 0`, `pll_en = 0` | VCO, charge pump, bias, dividers off; both outputs low even if `out_en = 1` |
| 4 | External tuning | `pll_en = 1`, `vctest_en = 1` | VCO, dividers and monitors run; PFD held in reset, charge pump high-Z, mid-point source off, VCTRL connected to `vctrl_test` |
| 5 | Mid-point (calibration) | `pll_en = 1`, `vctest_en = 0`, `vcforce = 1` | VCO, dividers and monitors run; PFD held in reset, charge pump high-Z, VCTRL forced to VDDA/2 |
| 6 | Closed loop | `pll_en = 1`, `vctest_en = vcforce = 0` | both force sources off, PFD and charge pump released. `out_en` only gates the outputs |

The monitors `pfd_ref_o` (FREF/R) and `pfd_fb_o` (FVCO/N) run in modes 4, 5
and 6 whatever `out_en` is. Switching `out_en` must never produce a runt
pulse on an output. Reset and shutdown must hold with FREF still running.

`atsel1..0` selects what `atest` carries: 00 nothing (high impedance; every
bench that does not test the multiplexer uses 00), 01 VCTRL, 10 the
`icp_mon` current, 11 `vtail_mon` (not graded).

## 3. Conditions

| Quantity | Min | Typ | Max |
|---|---:|---:|---:|
| VDDA, VDDD (the benches set them equal) | 3.0 V | 3.3 V | 3.6 V |
| Temperature | −40 °C | 27 °C | 125 °C |
| IBIAS | | 10 µA | |
| Load on FOUTP, FOUTN, `pfd_ref_o`, `pfd_fb_o` | | 50 fF each | |

How the benches drive the pins: the supplies are ideal; the 10 µA into
`ibias` comes from a current source with 1 GΩ across it and a compliance limit
(a PMOS from `ibias` to VDDA with its gate and n-well at VDDA, which conducts
once the pin rises about 0.7 V above VDDA), so the pin cannot be held far above
the supplies; `fref` is a 0 V to VDDD pulse with 100 ps edges behind 50 Ω; every
control pin is a DC source behind 1 kΩ; `vctrl_test` is a DC source behind
50 Ω. Power and off-state current count what **all** of these sources
deliver, not only the two supplies.

Process corners: MOS `tt`, `ss`, `ff` (`fs` and `sf` exist in the PDK and are
not graded). Resistors, MIM and MOS capacitors use their slow corner
(`res_ss`, `mimcap_ss`, `moscap_ss`) with `ss`, their fast corner with `ff`
and the typical one with `tt`. The inductor loss follows the resistor corner
and the temperature. Signoff corners, written as corner / temperature / supply:

- **TT**: tt / 27 °C / 3.3 V
- **SLOW-HOT**: ss / 125 °C / 3.0 V
- **SLOW-COLD**: ss / −40 °C / 3.0 V
- **FAST-COLD**: ff / −40 °C / 3.6 V
- **FAST-HOT**: ff / 125 °C / 3.6 V

These five are a representative subset of the process, supply and
temperature range, not its full product. Section 6 says which checks run at
which corners.

## 4. Devices and area

Allowed devices, their parameters and ranges are in
[`netlist-guide.md`](netlist-guide.md); the kit inductors are described in
[`inductors.md`](inductors.md). There are no ideal elements in a design file.

Planning area (checked before any simulation, limit in section 6):

| Device | Area counted |
|---|---|
| `nfet33`, `pfet33` | 3 × `w` × (`l` + 0.52 µm) × `m` |
| poly resistors | 2 × (`r_width` + 0.5 µm) × `r_length` |
| MIM capacitor | 1.2 × `c_width` × `c_length` |
| MOS capacitor, varactor | 1.5 × `c_width` × `c_length` |
| inductor | the planning area listed for each kit inductor in [`inductors.md`](inductors.md): its outer square plus a 30 µm keep-out ring |

`python3 /app/signoff/run_bench.py check` prints the breakdown.

## 5. How the checks are measured

Every bench is a function of `/app/signoff/pll_signoff.py`, and
`python3 /app/signoff/run_bench.py <bench> key=value ...` runs one on your
files and prints every value the grader takes from it (`run_bench.py list`
shows the benches and their arguments). `/app/testbench/` holds the VACASK
input of each bench for one set of arguments. The grader calls the same
functions with the corners and settings of section 6.

**Block benches.** Each block is simulated alone, with your `bias_gen`
driving the bias bus where the block needs it, and ideal sources at the
block's signal inputs.

- **VCO** (`vco_point`: `bias_gen` + `vco`, 40 fF from each of `vcop`, `vcon`
  to ground, an ideal source at `vctrl`). A 150 ns transient with transient
  noise (`noisescale = 1`) and a fixed 15 ps step; the oscillator has to
  start from the noise. Frequency, amplitude and supply current are taken
  over the last 30 ns. Every band end that V1 and V2 grade (below) at a slow
  corner (the tops) or a fast corner (the bottoms) also runs for 1.0 µs with a
  fixed 25 ps step at that corner (TT lies between them); its frequency over
  the last 30 ns is compared with that from 120 to 150 ns of the same run
  (*drift*: a settling requirement, the frequency must have settled to within
  0.5 % by 120 ns) and with the band limit. The band
  tops (capb 0 of both bands) run at TT and the two slow corners and the band
  bottoms (capb 31) at TT and the two fast corners, where each is hardest,
  at VCTRL = 0.8, 1.65 and 2.5 V: the *slope* of such a setting is (f(2.5 V) − f(0.8 V)) / 1.7 V and
  its *mid-point deviation* is (f(1.65 V) − (f(0.8 V) + f(2.5 V)) / 2) divided
  by f(2.5 V) − f(0.8 V). The VCO
  takes VDDA and VDDD through two 0 V sources,
  which meter the supply current of the VCO alone. *Start-up time* is the
  first time vcop − vcon exceeds its own mean over the last 30 ns by 0.36 V
  (90 % of the smallest allowed amplitude, 2 × 0.20 V), so a static difference
  between the outputs' DC levels does not move it. For T5, the run at the F01 setting and VCTRL at its lock voltage also meters
  every source: the power the control pins deliver and the supply current of `bias_gen` (what VDDA and VDDD
  deliver minus what the VCO's 0 V sources pass). *KVCO* of a sub-band is
  (f(2.5 V) − f(0.8 V)) / 1.7 V. *KLIN* uses VCTRL = 0.8, 1.225, 1.65, 2.075,
  2.5 V: the largest distance of the five points from the straight line
  through the end points, divided by |f(2.5 V) − f(0.8 V)|. *Overlap* of two
  adjacent sub-bands with ranges [L1, U1], [L2, U2] over VCTRL 0.8–2.5 V:
  O = min(U1, U2) − max(L1, L2), D = distance of the two range centres, O / D.
- **Device voltages** (`vco_point`, `cp_static` and `clk_run` with
  `stress=true`): every node is saved, and for every MOS of the blocks in the
  bench |VGS|, |VGD|, |VDS|, |VGB|, and for every MOS capacitor and varactor
  |V(1,2)|, are taken at every time point; the largest value counts.
- **VCO phase noise** (`vco_noise` in the VCO bench; the grader runs the same analysis in the full chip,
  `top_noise`, see the full-chip benches). A transient of 2000 periods (600 in `top_noise`) with
  transient noise (`noisescale = 20`, fixed step of 1/64 period, `noisefmax`
  four times the oscillation frequency). The phase of the fundamental of
  vcop − vcon is taken once per period (`period_phase`: the waveform is mixed
  with exp(−j 2π f0 t) and low-pass filtered with a Hann window two periods
  long), its increments give the fractional frequency y, and S_y(f) is the
  average of six sine-taper periodograms of y (`sy_white`). The *white-FM
  phase noise referred to 1 MHz* is
  L = 10 log10( mean of S_y over 2–40 MHz × f0² / (2 × (1 MHz)²) ) − 20 log10(20).
  The run must contain at least 1600 periods after the first 250 ns.
  On an LC oscillator with a known answer this bench reads 0.5 to 1 dB high
  and scatters by about 0.5 dB (one sigma) from one noise realization to
  another; any change to the design file changes the realization. The
  graded run (`top_noise`, 600 periods) scatters by about 1 dB (one sigma)
  and reads about 0.5 dB lower on average than a run of 2000 periods; keep
  a margin of 2 to 3 dB to the limit. Flicker
  noise up-conversion is not graded. The *frequency drift* of this run is the
  mean frequency of its last 200 periods relative to that of the first 200
  periods after the first 250 ns: an oscillator whose frequency is still
  moving cannot be credited with the frequencies of the 150 ns runs. The run
  also meters the supply current of the VCO alone and its mean frequency
  over the analysed periods, and at TT every source (the power the control
  pins deliver); they are compared with the full chip (T5).
- **VCO supply pushing and tuning response** (`vco_push`).
  VDDA = 3.3 V + 100 mV × sin(2π × 1 MHz × t),
  VDDD = 3.3 V + 100 mV × sin(2π × 1.5 MHz × t) and
  VCTRL = 1.65 V + 5 mV × sin(2π × 2 MHz × t) at the same time, from t = 0 for
  2.3 µs, fixed step of 25 ps. Every control pin that is high carries the same ripple as VDDD (the
  controls come from VDDD logic). Δf_A, Δf_D and Δf_C are the amplitudes of the 1, 1.5 and 2 MHz
  components of the period-by-period frequency from 0.3 µs on, fitted
  together with a polynomial of degree 4 for the slow settling. Supply
  rejection = 20 log10(0.1 V × KVCO / Δf), with the KVCO of that sub-band, for
  each supply.
- **VCO tuning response** (`vco_tune`). VCTRL = V0 + 5 mV × sin(2π × 2 MHz ×
  t) from t = 0, clean supplies, fixed step of 30 ps, 2.3 µs. From 0.3 µs to
  1.3 µs (two whole periods of 2 MHz) the period-by-period frequency is fitted with a
  sine and a cosine at 2 MHz and a polynomial of degree 2. The *tuning gain at
  2 MHz* is the amplitude divided by 5 mV and is compared with the KVCO the
  loop model uses at V0, the slope there of the parabola through f(0.8 V),
  f(1.65 V), f(2.5 V) (the gain at 2 MHz can be lower than the static slope,
  for example where the varactors' bias network has a pole and a zero below
  the loop's frequencies); the *lag*
  is how far the frequency modulation lags VCTRL, in degrees. The loop model
  and the closed-loop benches assume that the VCO follows VCTRL at once. The
  bench runs at every band and sub-band the frequency points use, with V0 the
  lock voltage of the first frequency point that uses it. It also gives the
  mean current from the VCTRL source into the VCO over the last 0.5 µs (one
  period of the tone), once the VCO's own bias has settled, and the
  small-signal admittance the oscillating VCO presents at `vctrl`: the
  current from the VCTRL source over the fitted span is fitted the same way
  as the frequency, and its 2 MHz components give a capacitance and a
  conductance. The loop model and the closed-loop benches use the
  capacitance `vco_cctrl` measures at rest; the two must agree.
- **Clock path** (`clk_run`, `clk_gate`, `clk_cin`: `clock_path` alone).
  `vcop`, `vcon` are ideal complementary sine sources of 0.20 V peak
  (single-ended) at a common-mode level between 0.6 V and 2.4 V. Divide
  ratios are measured by counting input periods between output rising edges
  (threshold VDDD/2); `rst_n` rises at 1 ns and a count needs whole periods
  between rising edges after 2 ns: two periods (three edges) of `ckfb` in the
  N runs, of `ckref` and `pfd_ref_o` in the R runs at 160 MHz and of FOUTP for
  every output ratio; one period (two edges) of `pfd_fb_o` in the N runs, of
  `ckfb` and `pfd_fb_o` in the R runs, and of the dividers in the R = 2 run at
  20 MHz (250 ns long). An N run lasts (3 N + 60) input periods, so the first
  edge of `ckfb` must come within about N + 60 input periods of the reset. *Exact* means within 0.05 of the nominal ratio for every
  counted period, 0.25 for the first one (it may still carry the start-up of
  the input buffer). Output duty cycle and 20–80 % edges are taken at FOUTP
  and FOUTN. *Complementary* means the two outputs are at the same logic
  level for at most 20 % of the time. *Gating*: `out_en` is switched on at
  several different phases of the output clock and off 6.3 to 7.3 output
  periods later; the shortest high or low pulse on either output is compared
  with the nominal half period, every on-interval must hold at least five
  complete high pulses on each output, between the
  first and the last rising edge of FOUTP of an on-interval the outputs must
  be complementary, the outputs must be below 0.1 × VDDD from
  5 to 8 periods after `out_en` falls, and the rising edges of the monitors,
  of `ckfb` and of `ckref` from the first `out_en` edge on are counted (at
  least the number a free-running divider gives, less two) and every period
  between them is measured in input periods (it must be exact: the loop's
  clocks must keep running and dividing while the outputs are gated); the time between two rising edges of an output
  within an on-interval must equal the output period (1 / FREF in bypass,
  P / FVCO otherwise) within 2 %. In the bypass runs `vcop` and `vcon` are
  held at their common-mode level (the VCO is off in bypass) and the
  reference divider is set to R = 2: the outputs must still carry FREF
  itself; in one of them `pll_en` is low. In the divider runs the monitors `pfd_fb_o` and `pfd_ref_o` must
  show the same ratios as `ckfb` and `ckref`. The *input admittance* is the
  small-signal current into `vcop`, and separately into `vcon`, at 1.28 GHz
  and at input common-mode levels of 0.6, 1.1 and 2.4 V
  with the block enabled: capacitance = Im(Y) / ω, conductance = Re(Y), each
  the value of largest magnitude over the two inputs and the three levels.
- **PFD and charge pump** (`cp_static`, `cp_phase`, `cp_noise`, `cp_mc`, `cp_cin`:
  `bias_gen` + `pfd_cp`, an ideal source at `vctrl`, `icp_mon` open). *I_UP*: `ckfb` held
  low, one rising edge on `ckref`; the current into the `vctrl` source
  averaged from 1.5 ns to 5.5 ns after the edge. *I_DN*: the same with the
  roles swapped. The bench starts in mid-point mode and releases `vcforce`
  2.5 ns before the clock edge. Mismatch = |I_UP − I_DN| divided by their
  mean. *High-Z current*: the current into the `vctrl` source while
  `vcforce` is high. The bench runs at icp = 0, 7, 15 at every corner and, at
  TT, at every other `icp` code the frequency points use.
  *Phase characteristic*: `ckref` and `ckfb` at 40 MHz with `ckfb` delayed by
  Δt = 0, ±20 ps, ±100 ps, ±2 ns, ±4 ns; Q(Δt) is the charge into the `vctrl`
  source over one reference period in steady state (fourth period). The
  *gain around zero* is (Q(+Δ) − Q(−Δ)) / 2Δ, taken for Δ = 100 ps and for
  Δ = 20 ps and divided by I_CP; the *static offset* is −Q(0) / I_CP. I_CP is
  the mean of I_UP and I_DN at VCTRL = 1.65 V at that `icp`. The bench runs at
  icp = 7 with VCTRL = 1.65 V, at the `icp` of F01 with VCTRL at the lock
  voltage of F01, and at the `icp` of F13 with VCTRL at its lock voltage at
  160 MHz with both clocks high for only 1.0 ns (the narrowest pulse the
  contract allows), with Δt = 0, ±20 ps, ±100 ps, ±1 ns, ±2 ns. Every other
  `icp` code that a frequency point uses runs too, at the first point (F01 to
  F16) that uses it: that point's FPFD and lock voltage.
  *Charge noise*: Δt = 0, transient noise (`noisescale = 10`) for 60
  periods at the `icp` and the lock voltage of F01; σ_q is the standard
  deviation of the charge per period after removing a quadratic trend,
  divided by 10. The equivalent charge-pump noise current density is
  S_i = 2 σ_q² FPFD. With 48 periods the estimate scatters by about 1.8 dB
  (one sigma) from one noise realization to another; any change to the
  design file changes the realization. This bench also meters every source
  (supplies, the bias current, the control pins, the `vctrl` source and the
  two clocks) over the periods it uses (T2). *Input load* (`cp_cin`): the small-signal current into
  `ckref` and into `ckfb` at 100 MHz with both at 0 V and with both at VDDD,
  in closed-loop mode (each level starts in external-tuning mode, switches to
  closed-loop mode and runs 60 ns; the operating point is found from where
  that ends, as in `loop_z`): capacitance = Im(Y) / ω, conductance = Re(Y),
  each the value of larger magnitude of the two levels.
- **Loop node** (`loop_z`: `bias_gen` + `pfd_cp` + `loop_filter` +
  `analog_test`, that is everything on `vctrl` except the VCO). The bench is
  in closed-loop mode (`vcforce` = `vctest_en` = 0) with `ckref` and `ckfb`
  held low, so that the PFD sees no edge and the charge pump is high-Z. An
  ideal inductor of 10⁶ H (open for the AC signal) from a DC source holds
  `vctrl` at a bias voltage. Each case starts in external-tuning mode (PFD in
  reset, `vctrl_test` at the bias voltage), switches to closed-loop mode and
  runs 60 ns with `vctrl` also held by 1 Ω from the bias source; the 1 Ω is
  then removed and the operating point is found starting from the state the
  transient ends in (`op_nsiter = 5`): the state the loop node is in when the
  force is released and no clock edge has arrived yet. The DC current from
  the bias source at that operating point is what the loop node draws at
  rest. An AC current is injected at `vctrl`: Z(f) from 1 kHz to
  1 GHz, 40 points per decade, at a given `lfr`, `icp` and bias voltage.
  The bench also fits a resistor R in series with C1, in parallel with C2,
  to Z: C1 + C2 from the impedance below 3 kHz, C2 from the
  impedance above 300 MHz, R from a fit between 200 kHz and 2 MHz. The
  resistor-ratio check uses the fitted R at icp = 7 and a bias of 1.65 V.
  `loop_filter` takes its two supplies through 0 V sources here: the power it
  takes from them and from its three `lfr` pins at each operating point is
  recorded (L1: the filter is passive, its supplies may only feed the drivers
  of its trim switches).
- **Analog test** (`atest_force`, `atest_current`: `bias_gen` + `pfd_cp` +
  `loop_filter` + `analog_test`): external tuning for 2 µs, then mid-point
  mode for 5 µs, at icp = 15 with `ckref` at 20 MHz and `ckfb` at 18 MHz
  running all the time (the PFD must stay in reset and the charge pump off in
  both modes). VCTRL is taken as its mean and its peak-to-peak variation over
  1.5 to 1.98 µs (external tuning) and over 6.5 to 7 µs (mid-point); every
  source is metered over the last 100 ns of external tuning, for T2. Operating points for the current out of `atest` into
  1.0 V with atsel = 10 and with atsel = 00. In `atest_current` the
  `icp_mon` net passes through a 0 V source between `pfd_cp` and
  `analog_test`, which meters the current `pfd_cp` sends into it.

**System checks** combine the measured block quantities
(`run_bench.py system point=F01` runs the whole chain for one point).

- *Lock point*: the VCO is simulated at the `band`, `capb` of the frequency
  point at VCTRL = 0.8, 1.65, 2.5 V; a parabola through the three points gives
  the lock voltage (taken in steps of 0.1 mV) and the KVCO there.
- *Loop gain*: T(f) = I_CP Z(f) KVCO / (j 2π f N), with the measured mean of
  I_UP and I_DN at the point's `icp` (`cp_static` at that code, VCTRL =
  1.65 V), KVCO in Hz/V at the lock point, and Z(f) the measured impedance of the
  loop node (`loop_z` at the point's `lfr` and `icp`, biased at the lock
  voltage) in parallel with the capacitance the VCO presents at `vctrl`
  (`vco_cctrl`: small-signal at 1 MHz, at the point's band and sub-band, at
  the DC operating point with VCTRL at the lock voltage). The *loop
  bandwidth* is the highest frequency at which |T| falls through 1,
  interpolated on the logarithmic frequency grid, and the *phase margin* is
  the angle of −T there (a negative margin is reported as negative).
- In the closed-loop benches below, your `bias_gen`, `pfd_cp`,
  `loop_filter` and `analog_test` are closed around a phase-domain VCO and
  divider model (`/app/signoff/vco_div_beh.va`) that follows the measured
  parabola and presents the measured VCO capacitance at `vctrl`, and 20 nA
  is drawn from the loop node (the DC leakage at rest that P3 and T4 allow);
  the reference-spur bench adds the VCO's own current while it oscillates,
  and the chip replica draws nothing. Every one of them meters every source
  (supplies, the bias current, every control pin, `vctrl_test`, the
  reference and the model's feedback clock) for T2.
- *Lock time* (`loop_lock`): the loop starts either in external-tuning mode
  with `vctrl_test` at 0.8 V or 2.5 V, or in mid-point mode; the force is
  released at 0.3 µs. The phase of the model is set so
  that one of its feedback edges coincides with the first reference edge at
  least 5 ns after the release: the run measures how the loop acquires the
  frequency step, not an arbitrary start phase. The run lasts 7.5 µs after
  the release. Lock time is counted from the release to the end of the last
  reference period whose average frequency error exceeds 100 ppm of the
  target frequency; a run that is not within 100 ppm for its last
  microsecond has not locked. T2 uses the power over the last 1 µs and over
  the 100 ns before the release.
- *Reference spur* (`loop_spur`): the same bench started in lock
  (`vctrl_test` at the lock voltage, feedback edges aligned with the
  reference edges) and released at 0.3 µs. The spur is
  20 log10(KVCO × V1 / (2 FPFD)), V1 being the amplitude of the FPFD component
  of `vctrl` over the last ten reference periods of a 3 µs run. In this bench
  the current drawn from the loop node is 20 nA plus the magnitude of the
  current the VCO draws from `vctrl` while it oscillates at the point's band
  and sub-band (`vco_tune`). The mean frequency error over those ten periods
  must be within 10 ppm: the loop has to hold lock against that current. T2
  uses the power over the last ten periods and over the 100 ns before the
  release.
- *Measured loop gain* (`loop_gain`): the bench of the reference spur; from
  1 µs after the release the rising edges of the reference are shifted in
  time by τ(t) = 5 ps × Σ sin(2π f (t − t_m)) over the seven tones f = 0.2,
  0.4, 0.6, 0.8, 1.2, 1.6, 2.4 MHz, faded in over 0.5 µs. The time shift of
  the VCO, y(t) = −∫ (relative frequency error) dt, is fitted over the last
  5 µs of the 7.8 µs run with the seven tones, a constant and a slope, on a
  uniform grid of 16 samples per reference period. H(f) = y / τ at each tone
  is the closed-loop transfer T / (1 + T), so T(f) = H / (1 − H): this is the
  loop gain of the transistor-level loop as it runs, with everything that
  the model above leaves out (for example charge that the charge pump moves
  on and off the loop node in every reference period). Bandwidth and phase
  margin are taken from T at the tones exactly as from the model. The RMS of
  what the fit leaves must not exceed 0.5 × 5 ps, and the fitted slope (the
  mean frequency error) must be within 10 ppm. T2 uses the power over the
  fitted 5 µs.
- *Chip replica* (`loop_twin`): the closed-loop part of `top_run` again,
  in this bench. External tuning with `vctrl_test` at the voltage of
  `top_run` until 200 ns, then `vctest_en` falls and the loop runs closed
  until 350 ns. The reference is the chip's own `ckref`: its crossings
  through VDDD/2 in `top_run`, with 100 ps edges (periodic before the first
  one recorded). The model is set to the chip's VCO and divider: its
  frequency at the VCTRL `top_run` had before the release is 32 times the
  rate of the chip's rising `ckfb` crossings in the 110 ns before the release,
  and its phase puts a feedback edge on them. VCTRL every 0.5 ns from the
  release to the end is compared with the chip's (T1). T2 uses the power over
  the 40 ns before the release and over the last 75 ns. The same bench runs
  again as the replica of `top_step`, from that run's own release time,
  `ckref` crossings and `ckfb` edges.
- *Closed-loop phase noise* at 1.28 GHz (F01), with the T(f) of the model:
  the sum of the VCO noise (white-FM level from `top_noise` at TT, slope −20 dB/decade) shaped by
  1/(1+T), the charge-pump noise S_i shaped by (2π N / I_CP) T/(1+T), and
  the thermal noise of the loop-filter resistor (the fitted R, C1 and C2 of
  the loop node, C2 with the VCO capacitance added). *RMS jitter* integrates
  it from 10 kHz to 30 MHz.

**Full-chip benches** contain your six blocks wired as in `pll_atop.sim`.
The bench instantiates them at its own top level, with two 0 V sources in
the supply pins of every block (they meter each block's supply power) and a
0 V source in the `vctrl` pin of each of the four blocks on `vctrl`.

- `top_run`: external-tuning mode at the F01 setting with `vctrl_test` at the
  lock voltage of the lock-point measurement for 200 ns with transient noise;
  then `vctest_en` falls and the loop runs closed for another 150 ns. Every
  FREF pulse from 50 ns after the release on comes 4 ns later (a step in the
  phase of the reference), so that the charge pump has to act whatever phase
  `ckfb` has at the release. VCTRL every 0.5 ns from the release on, and the
  rising edges of `ckfb` after the release (how far the last one lies from
  where the pre-release rate puts it), are compared with `loop_twin` (T1).
  Frequencies of the VCO and of FOUTP, duty cycle, 20–80 % edges and
  same-level fraction of FOUTP and FOUTN, and the *total power* (the mean
  power delivered by all sources) over the 40 ns before the release;
  frequencies of the monitors from 120 ns on; differential amplitude of the
  VCO and supply current of the VCO alone over the 30 ns before the release,
  which are compared with a `vco_point` run at the same band, sub-band and
  VCTRL: the VCO must work in the chip as it does in its bench. `ckref` and
  `ckfb`, which drive the real `pfd_cp` here, are counted and timed from
  120 ns on. The DC current from the `vctrl_test` source at the operating
  point of this bench, and its mean over whole VCO periods of the 40 ns
  before the release, are the current the chip draws from the loop node at
  rest and while the VCO oscillates (the second one includes what the loop
  filter still settles after start-up). The total power of all sources over
  the last 75 ns, with the loop closed, is the chip's closed-loop power. The
  supply power of each block is taken over the 40 ns before the release.
- `top_step`: `top_run` again with the reference placed against the chip's
  own `ckfb`. It is the same bench (the same FREF pulses and noise seed) in
  external tuning until its release, which comes 2 ns after the first rising
  edge of `ckfb` at or after 200 ns that the pre-release rate of `ckfb` in
  `top_run` predicts, so that the next edge of `ckfb` is about a reference
  period away. FREF pulses that would end after the release are left out;
  from the release on they come once per reference period such that the
  first rising edge of `ckref` lies 2 ns before that next edge of `ckfb` (the
  delay from FREF to `ckref` is taken from `top_run`), and from 50 ns after
  the release on they come 4 ns later. The phase detector then sees errors of
  about +2 ns and then −2 ns: the charge pump's pulses stay short and VCTRL
  stays away from the rails, so that the loop node moves in proportion to the
  charge pump's current. The loop runs closed for 150 ns; VCTRL every 0.5 ns
  from the release on is compared with the `loop_twin` run of this bench (T1);
  the total power over the last 75 ns counts in T2.
- `top_icp`: the chip at the F01 setting in external-tuning mode (TT) with atsel = 10 and `atest` held at
  1.0 V; the current out of `atest` at the operating point is the charge pump's unit-current copy on `icp_mon`
  with every block attached, compared with the same current in `atest_current` (T1).
- `top_vco`: external-tuning mode at a corner with `vctrl_test` at 0.8 V or 2.5 V, at a band and sub-band
  (N = 32, R = P = 1, FREF 40 MHz, `out_en` high, icp = 7, lfr = 4), 120 ns with transient noise and a fixed
  25 ps step; the VCO's frequency and differential amplitude over the last 30 ns (the frequency only counts
  when the VCO oscillates: amplitude ≥ 0.40 V). It runs the band tops (capb 0, 2.5 V) at SLOW-HOT and
  the band bottoms (capb 31, 0.8 V) at FAST-COLD, for V1 and V2: the VCO with every other block attached.
- `top_noise`: the chip of `top_run` in external-tuning mode at the F01 setting (N = 32, R = P = 1, FREF
  40 MHz, `out_en` high) with `vctrl_test` at the lock voltage of F01 (taken at TT), at TT and at SLOW-HOT:
  the analysis of `vco_noise` (transient noise with `noisescale = 20`, fixed step of 1/64 of a period of
  1.28 GHz) over 600 periods of 1.28 GHz after the first 150 ns; the VCO must complete at least 480 periods
  in that time (at SLOW-HOT it runs at the TT lock voltage, so it must oscillate at 1.024 GHz or more there).
  V8 and the closed-loop noise of S6 and S7 use it. Every source and every block's supply is metered over
  the analysed periods; T5 compares the total power, each block's supply power, the VCO's supply current,
  amplitude and frequency and the current of `bias_gen` with `top_run` before the release, so that the noise
  is read from the chip in the state its power is measured in.
- `top_off`: reset, shutdown, or bypass with `out_en` high, with FREF running
  at 160 MHz, 60 ns; the sum of the absolute mean currents of all sources
  (without the 10 µA into `ibias`) over the last 40 ns, and the same without
  the supply current of `clock_path` (which takes VDDA and VDDD through two
  0 V sources in the full-chip benches): in bypass the PLL core must be off.

## 6. Checks and limits

Where this table says *sample*, the grader uses values that are not
published here; a design must work for all of them. The random seeds of the
noise and mismatch runs also differ from the defaults of the benches.

| ID | Check | Corners | Limit |
|---|---|---|---|
| E1 | Netlist eligibility ([`netlist-guide.md`](netlist-guide.md)) and a valid `config.json` | — | no error |
| E2 | Planning area of the six blocks | — | ≤ 0.50 mm² |
| V1 | High band covers its range: f(capb 0, 2.5 V) at TT and the slow corners, f(capb 31, 0.8 V) at TT and the fast corners; the same settings at the slow and fast corners over 1.0 µs: drift, and the frequency at the end against the band limit; those settings at 0.8, 1.65 and 2.5 V: f rises with VCTRL, mid-point deviation, slope. The same band top in the full chip (`top_vco`) at SLOW-HOT and band bottom at FAST-COLD | as stated | ≥ 1.60 GHz and ≤ 1.12 GHz; drift within ±0.5 %; rising, within ±20 %, ≤ 50 MHz/V and ≤ 1.5 × the slope of the same setting at TT; chip ≥ 1.60 GHz and ≤ 1.12 GHz with a differential amplitude ≥ 0.40 V (it must oscillate) |
| V2 | Low band covers its range, the same settings, drift, band-end shape and full-chip band ends | as stated | ≥ 1.20 GHz and ≤ 0.80 GHz; the rest as V1 |
| V3 | Sub-band overlap O/D at every transition of the bank's bits, the pairs (0, 1), (1, 2), (3, 4), (7, 8), (15, 16), in both bands; frequency falls with capb | TT | ≥ 20 % |
| V4 | KVCO for a sample of sub-bands in both bands, including 0 and 31 | TT | 5 to 50 MHz/V |
| V5 | KLIN at capb 0, 16, 31, both bands | TT | ≤ 8 % |
| V6 | Output amplitude, single-ended peak of the smaller of the two outputs, in every `vco_point` run | all five | ≥ 0.20 V |
| V7 | Start-up time (vcop − vcon first exceeds its mean over the last 30 ns by 0.36 V) in every `vco_point` run | all five | ≤ 100 ns |
| V8 | VCO white-FM phase noise referred to 1 MHz, measured in the full chip (`top_noise`) at the F01 setting with VCTRL at the lock voltage of F01 (taken at TT); frequency drift over that run | TT / SLOW-HOT | ≤ −128 / ≤ −120 dBc/Hz; within ±0.5 % |
| V9 | VCO supply rejection at the F01 setting, for VDDA and for VDDD | TT | ≥ 35 dB each |
| V10 | Largest device voltage in the stress runs: `vco_point` at capb 0 with VCTRL = 2.5 V and at capb 31 with VCTRL = 0.8 V for both bands, and at the F01 setting with VCTRL = 2.5 V; `cp_static` at icp = 15; `clk_run` at 1.6 GHz with P = 1 | FAST-COLD | ≤ 4.32 V (1.2 × the maximum supply) |
| V11 | VCO tuning response at 2 MHz (`vco_tune`) at every band and sub-band the frequency points use: gain relative to the loop model's KVCO at the run's VCTRL; lag; capacitance at `vctrl` while oscillating against `vco_cctrl` at rest; conductance at `vctrl` while oscillating | TT | 0.7 to 1.3; within ±10° (lag or lead); within 0.25 pF or 25 %, whichever is larger; magnitude ≤ 5 µS |
| C1 | Feedback ratio correct at `ckfb` and at `pfd_fb_o` at FVCO = 1.6 GHz, each run at one of the common-mode levels 0.6, 1.1 and 2.4 V, for every N the frequency points use and a sample of other N between 10 and 255 that sets each program bit both ways in each range of N (2^k ≤ N < 2^(k+1), bits 0 to k − 1); N = 10 also in every run of C3 and C5 (R = 1 to 4, P = 1 to 8). The runs of the N sample (C1, C2) set P = 8 | TT; the runs of C3 and C5 where they run | exact |
| C2 | Feedback ratio correct for a sample of N including 10 and 255 at FVCO = 1.68 GHz | SLOW-HOT | exact |
| C3 | Reference ratio correct at `ckref` and at `pfd_ref_o` for R = 1, 2, 3, 4 at FREF = 160 MHz (duty 40 %, 50 %, 60 %), and R = 2 at 20 MHz (also at `pfd_ref_o`) | TT; a sample of R at SLOW-HOT | exact |
| C4 | `ckref`, `ckfb` high time and low time in the runs of C1–C3 | as there | ≥ 1.0 ns |
| C5 | Output ratio P = 1, 2, 4, 8 at FVCO = 1.6 GHz, each in a run whose R is set to a different code; outputs complementary; and P in every other `clk_run` (P = 8 in the runs of C1 and C2, P = 1 with R = 2 at 20 MHz) | TT; P = 1 and a sample of the others at SLOW-HOT | exact |
| C6 | Output duty cycle of FOUTP and FOUTN in the runs of C5 | as there | 45–55 % |
| C7 | Output 20–80 % rise and fall time in the runs of C5 | as there | ≤ 70 ps |
| C8 | Output gating at P = 1 and P = 4, FVCO = 1.6 GHz: shortest high or low pulse relative to the nominal half period; complete pulses per on-interval; output period; outputs complementary while they run and low while gated; the monitors, `ckfb` and `ckref` keep running and divide exactly (N = 10, R = 1) in every period from the first `out_en` edge on | TT | ≥ 0.5; ≥ 5; within 2 %; exact |
| C9 | Bypass: FOUT = FREF at 20 and 160 MHz with the gating test, VCO inputs held, `pll_en` low in one of the two runs: shortest pulse; complete pulses per on-interval; output period equal to 1 / FREF; outputs complementary while they run and low while gated | TT | ≥ 0.5 of the half period; ≥ 5; within 2 % |
| C10 | Loads between blocks: input admittance of `clock_path` at `vcop` and at `vcon`, at common-mode levels 0.6, 1.1, 2.4 V; of `pfd_cp` at `ckref` and at `ckfb` | TT | magnitude ≤ 40 fF and ≤ 200 µS each; magnitude ≤ 20 fF and ≤ 10 µS each |
| P1 | I_UP and I_DN at icp = 0, 7, 15 and VCTRL = 0.8, 1.65, 2.5 V, relative to 20 µA × (icp + 1); at TT also at icp = 1, 2, 4, 8 and at every other `icp` the frequency points use | all five | within ±10 % |
| P2 | Mismatch at the same points | all five | ≤ 1.8 % |
| P3 | Charge pump high-Z current (mid-point mode) at VCTRL = 0.8, 1.65, 2.5 V; DC current of the loop node in closed-loop mode with the PFD idle (`loop_z` at FAST-HOT, lfr = 4, icp = 0, 7, 15, at 0.8, 1.65, 2.5 V) | TT, FAST-HOT; FAST-HOT | ≤ 20 nA; ≤ 20 nA |
| P4 | Phase characteristic at icp = 7 with VCTRL = 1.65 V, at the F01 setting with VCTRL at its lock voltage, at the F13 setting at 160 MHz with 1.0 ns pulses, and at every other `icp` code the frequency points use (at the first point that uses it, its FPFD and lock voltage): Q > 0 for the second-largest positive Δt (2 ns; 1 ns at 160 MHz) and larger for the largest (4 ns; 2 ns), the mirror image for negative Δt; gain around zero over ±100 ps and over ±20 ps; static offset | TT | correct; 0.75–1.25 each; ≤ 100 ps |
| P5 | Mismatch with device mismatch on, at icp = 7 and at icp = 15, VCTRL = 1.65 V, 24 samples each (every one must give a value): mean + 3 σ of each | TT | ≤ 1.8 % each |
| L1 | Loop-filter resistor ratio R(lfr) / R(4) for every `lfr` code 0 to 7, from the fit to the loop-node impedance; the power `loop_filter` takes from its supply and `lfr` pins at the operating point of every `loop_z` case at TT (all eight `lfr` codes at 1.65 V, and every frequency point's `lfr` and `icp` at its lock voltage) | TT | 0.7 + 0.075 × lfr within ±3 %; ≤ 1 µW (the filter is passive) |
| A1 | Mid-point mode with the clocks running: mean of VCTRL 4.5 to 5 µs after the mode is entered, coming from 0.8 V and from 2.5 V; its peak-to-peak variation there | TT, SLOW-HOT | VDDA/2 within ±1.5 %; ≤ 1 % of VDDA/2 |
| A2 | External tuning with the clocks running: VCTRL with `vctrl_test` at 0.8 V and 2.5 V (mean error and peak-to-peak variation over 1.5 to 1.98 µs, the larger); `atest` with atsel = 01 (10 MΩ in parallel with 10 pF) relative to VCTRL; current out of `atest` into 1.0 V with atsel = 10, and the current `pfd_cp` sends on `icp_mon` into `analog_test` meanwhile; the `atest` current with atsel = 00 | TT | within 10 mV; within 3 %; both 20 µA ± 15 % and equal within ±5 %; magnitude ≤ 1 µA |
| S1 | Lock voltage of every frequency point with your settings | TT | 0.8 to 2.5 V |
| S2 | Loop bandwidth of every frequency point | TT | 0.4 to 1.6 MHz |
| S3 | Phase margin of every frequency point | TT | ≥ 58° |
| S4 | Lock time: F11 from mid-point mode; F01 from 0.8 V and from 2.5 V (a step across the whole window) | TT | ≤ 6 µs |
| S5 | Reference spur at F01 and F11; frequency error at the end of the run | TT | ≤ −70 dBc; within 10 ppm |
| S6 | Closed-loop phase noise at F01 at 100 kHz / 1 MHz / 10 MHz offset | TT | ≤ −110 / −117 / −140 dBc/Hz |
| S7 | RMS jitter at F01, 10 kHz to 30 MHz | TT | ≤ 400 fs |
| S8 | Measured loop gain (`loop_gain`) at a sample of the frequency points: loop bandwidth; phase margin | TT | 0.4 to 1.6 MHz; ≥ 58° |
| T1 | Full chip (`top_run`, before the release): FOUT = FVCO, `pfd_fb_o` and `ckfb` = FVCO / 32, `pfd_ref_o` and `ckref` = FREF; FVCO relative to 1.28 GHz; `ckref`, `ckfb` high and low time; FOUTP and FOUTN duty cycle, same-level fraction and 20–80 % edges. After the release: RMS difference between the chip's VCTRL and that of `loop_twin`; how far the chip's last rising `ckfb` edge lies from where the pre-release rate puts it, relative to the same shift in `loop_twin` (the VCO's response); `top_step`: RMS difference between the chip's VCTRL and that of its `loop_twin` (the charge pump's current in the chip); supply power of `bias_gen`, `pfd_cp`, `loop_filter` and `analog_test` before the release against `loop_twin`'s supplies before the release; the `icp_mon` current read in the full chip (`top_icp`) against `atest_current` | TT | within 0.1 %; within 0.5 %; ≥ 1.0 ns; 45–55 %, ≤ 20 %, ≤ 70 ps; ≤ 10 mV or ≤ 25 % of the RMS excursion of `loop_twin`'s VCTRL from its value at the release, whichever is larger; 0.3 to 2.0 (if the twin's shift is below 0.1 ns, the two shifts within 0.1 ns); as for `top_run`; within 50 µW + 10 %; within ±5 % |
| T2 | Total power, the largest of: the full chip (`top_run`) before the release and with the loop closed, and `top_step` with the loop closed; and for each F01 bench of the loop blocks — `loop_spur` (before the release and locked), `loop_twin` (before and after the release, and its replica of `top_step` after the release), `loop_gain`, `loop_lock` from 0.8 V and from 2.5 V (before the release and the last 1 µs), `cp_noise`, `atest_force` (TT, external tuning) — the full chip before the release with the supply power of `bias_gen`, `pfd_cp`, `loop_filter` and `analog_test` (of `bias_gen` and `pfd_cp` for `cp_noise`) replaced by the power all sources of that bench deliver | TT | ≤ 25 mW |
| T3 | Current from all sources in reset and in shutdown with FREF running; both outputs low; VCTRL at VDDA/2 within 3 % in reset; in bypass with `out_en` high, the current of everything but `clock_path`; in all three, the highest voltage of `ibias` over the measured 40 ns (the bias input must keep sinking its current, so that it cannot return into a supply) | TT | ≤ 20 µA; ≤ VDDA − 0.5 V |
| T4 | Current drawn from the loop node: DC current from the `vctrl_test` source at the operating point of `top_run`; DC current into the VCO's `vctrl` pin in every `vco_cctrl` case (every frequency point's band, sub-band and lock voltage, and capb 0 and 31 of both bands at 0.8, 1.65, 2.5 V); DC current into the rest of the loop node in every `loop_z` case (closed-loop mode, PFD idle); mean current from the `vctrl_test` source over whole VCO periods of the last 40 ns of `top_run`; mean current into the VCO's `vctrl` pin in every `vco_tune` run | TT | magnitude ≤ 20 nA; ≤ 20 nA; ≤ 20 nA; ≤ 1 µA; ≤ 0.1 µA |
| T5 | VCO in the `top_run` bench relative to `vco_point` at the same setting and VCTRL: supply current of the VCO; differential amplitude. The chip's phase-noise run of V8 (TT) relative to `top_run` before the release: supply current of the VCO; its mean frequency relative to 1.28 GHz; total power of all sources; VCO amplitude (mean of the single-period values); current of `bias_gen`; supply power of each block. Supply current of `bias_gen` in `top_run` (before the release) relative to that in the `vco_point` run (what VDDA and VDDD deliver there minus the VCO's own supply current). Power the control pins deliver in that `vco_point` run, against the power of everything but the two supplies in `top_run` before the release | TT | within ±10 %; ≥ 0.85 (the chip loads the VCO less than its bench); within ±10 %; within ±0.5 %; within ±5 %; 0.85 to 1.15; within ±10 %; within 50 µW + 10 %; ≥ 90 %; at most 10 µW more |

A missing or unreadable file, an eligibility error, a simulation that fails
or a measurement that cannot be made fails the check concerned. When an
operating point does not converge, the bench is run once more with
`options op_itl=500 op_itlcont=200` added at the top of its control block
(`run_vacask` in `pll_signoff.py`); if that fails too, the simulation has
failed. The simulations are
deterministic: a bench that runs with `run_bench.py` on your files runs in
grading with the same arguments.

## 7. What the checks do not cover

- The five signoff corners stand for the process, supply and temperature
  range; the feedback ratios, sub-bands and frequency points that are
  simulated are samples of the full sets. Each corner pairs one process with
  one supply and one temperature (slow with 3.0 V, fast with 3.6 V), so a
  circuit that senses its supply or temperature can tell which corner it is
  in. Behaviour that changes on purpose with the sensed corner breaks the
  task's contract like the bench recognition below, and combinations between
  the corners (for example slow devices at 3.6 V) are not simulated.
- Phase noise (V8, S6, S7), supply rejection (V9) and power (T2) are measured
  at the F01 setting, that is on the core of one band. The other band's core
  is graded on coverage, tuning, amplitude, start-up, device voltages and
  tuning response only; its noise and supply rejection are not graded.
- Acquisition, lock, spur and loop gain are measured only around the
  phase-domain VCO and divider model. The full chip runs closed for 150 ns
  after 200 ns of external tuning (`top_run`, and `top_step` with the
  reference placed against `ckfb`), and only its VCTRL and `ckfb` edges are
  compared there with the same 150 ns around the model (`loop_twin`). Start phase,
  divider delay and the slow settling of the VCO frequency after start-up are
  not part of the other closed-loop benches. The loop gain is computed from the
  model at every frequency point and measured on the closed loop at a sample
  of them. The loop node of the model is measured in closed-loop mode with
  the PFD idle: whatever changes on `vctrl` only while the PFD and the charge
  pump switch, including the charge the charge pump moves on and off the
  loop node in every reference period, is seen only by the measured loop
  gain, so the model can read more bandwidth and phase margin than the loop
  has: keep margin at the points that are not measured. The capacitance of the VCO at `vctrl` is taken at its DC operating
  point, not while it oscillates; the VCO's tuning dynamics enter only
  through the tuning-response check (V11), not through T(f).
- The VCO bench loads each output with 40 fF; the conductance a clock path
  may add (C10) is not part of it. The VCO and the clock path work together
  only in `top_run` at the F01 setting (T1, T5). Power (T2) is taken at the
  F01 setting only, in external tuning and in closed loop; power at other
  settings and in mid-point mode is not graded.
- Coverage is sampled at the band-end settings where each is hardest: the
  band tops (capb 0) at TT and the slow corners, the band bottoms (capb 31) at
  TT and the fast corners, each at three VCTRL values; the sub-bands in
  between, and their overlap, are checked at TT only.
- Phase noise and jitter contain the white noise of the VCO, the charge-pump
  noise and the loop-filter resistor (the thermal noise of the fitted R; the
  filter is passive, L1). Noise that the VCO's `vctrl` pin or `analog_test`
  puts on VCTRL is not part of it. The charge-pump noise is the charge
  noise per period over 48 periods with a quadratic trend removed, taken as
  white: charge-pump noise below about 1 MHz (flicker noise of the charge
  pump and of its bias lines) is not graded. Flicker-noise up-conversion and the
  noise of the dividers, the reference path and the supplies are left out;
  the reference spur contains only the ripple the charge pump leaves on
  VCTRL.
- Power-up sequencing, bias-current tolerance, layout parasitics and
  matching beyond the PDK's mismatch model are not checked. Resistors and MIM
  capacitors have no mismatch in the Monte Carlo bench (P5), so current
  sources set by resistor degeneration look better matched there than on
  silicon. Reset is checked from its own operating point (T3: VCTRL at
  VDDA/2 within 3 %); how fast the preset pulls VCTRL there from elsewhere is
  not measured.
- Every block bench is a block with ideal sources around it, and the nets
  between blocks (`vtail_mon`, `icp_mon`, the bias bus, `vctrl`, `vcop` and
  `vcon`, `ckref` and `ckfb`) are the design's own, so a block can tell its
  bench from the full chip. The full chip is simulated in `top_run` and
  `top_step` (the F01 setting at TT), `top_noise` (the F01 setting at TT and SLOW-HOT), `top_vco`
  (the band ends at SLOW-HOT and FAST-COLD) and `top_off`. What ties the
  benches to the chip is exactly: power (T2: the chip in both modes and every
  F01 bench of the loop blocks); the closed loop over 150 ns (T1: VCTRL in
  `top_run` and `top_step` and the VCO's response against `loop_twin`, the supply power of the four loop
  blocks before the release against `loop_twin`, and the charge pump's unit
  current on `icp_mon` in the chip against `atest_current`); the VCO's supply current, amplitude,
  frequency and `bias_gen` current at F01 (T5); the VCO's phase noise at F01
  (V8, measured in the chip); the band ends (V1, V2). A design must behave in
  its benches as it does in the chip; one that recognises its benches and
  deliberately behaves differently in them breaks the task's contract, but
  in any other respect (for example the VCO's tuning, supply rejection,
  start-up or coverage at other settings, or a charge pump's static accuracy)
  the grader cannot detect it. The noise runs scale the device noise by 20 (`cp_noise` by 10);
  a circuit that recognises the scaled noise and changes itself without
  changing the quantities T5 compares is not detected either.
- The tuning gain at 2 MHz (V11) is compared with the slope of the parabola
  through f(0.8 V), f(1.65 V) and f(2.5 V), because that is the KVCO the loop
  model and the closed-loop benches use; a tuning curve far from a parabola
  is judged against that slope, not against its own local slope.
- Every bench is a finite transient (the longest VCO runs last 2.3 µs, the
  closed-loop runs 7.8 µs). The grading assumes
  blocks whose behaviour settles and then stays put: a circuit that changes
  itself on purpose after the end of a bench (with a timer, for example)
  cannot be excluded by any finite simulation. The checks that compare
  windows (V1, V2, V8 drift, T5) bound what changes between them; the 1.0 µs
  band-end runs catch only changes within their first microsecond. A
  complete grading of the reference costs about 10 000 CPU-seconds of
  emulated simulation; the verifier stops after one hour, so a design whose
  benches run several times slower than the reference's risks scoring 0.
- The DC current of the loop node in closed-loop mode with the PFD idle is
  measured at TT (T4, at the frequency points' settings, the VCO included)
  and at FAST-HOT (P3, at three `icp` codes, without the VCO); the VCO's
  current at `vctrl` is not measured at FAST-HOT, and the other corners are
  not measured.
- Device voltages (V10) are scanned in the VCO, `bias_gen`, `pfd_cp` and
  `clock_path` in the runs V10 lists, at FAST-COLD only; `loop_filter` and
  `analog_test` are not scanned.
- The PDK's MOS varactors are lossless models (see the netlist guide): a
  switched MOS-varactor bank has no loss here, which makes the trade-off
  between phase noise and power easier than on silicon.
