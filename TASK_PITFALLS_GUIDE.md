# Analog Design Bench V3 — Task Authoring Pitfalls & Anti-Cheat Guide

A practical catalog of recurring bugs, verifier exploits, SOA blind spots, fairness traps, and Harbor packaging mistakes uncovered across hundreds of multi-round adversarial task reviews. Read this alongside [`TASK_QUALITY_STANDARD.md`](TASK_QUALITY_STANDARD.md) before authoring or reviewing a new task.

---

## 1. Netlist Parsing & Simulator Pitfalls

### 1.1 VACASK Comment Smuggling & Token Gluing
- **Pitfall:** Stripping `//` and `/* ... */` in two separate passes lets `// /* ... // */` hide illegal elements or subcircuits from `check_circuit.py` while VACASK still parses them. Stripping inline `/* ... */` to `""` (empty string) lets `a1/* */a2` glue tokens and blind node-name SOA checks.
- **How to test:** Add a pre-sim exploit containing `// /*` comment smuggling, `/* */` token gluing, and duplicate parameters on an instance.
- **Fix:** Always strip VACASK comments in **one left-to-right pass**, replacing inline comments with a single space, and reject any residual `/*` or `*/`:
  ```python
  cleaned = re.sub(
      r"//[^\n]*|/\*.*?\*/",
      lambda m: "\n" * m.group(0).count("\n") or " ",
      text,
      flags=re.S,
  )
  if "/*" in cleaned or "*/" in cleaned:
      violations.append("Unbalanced or residual block comment delimiters")
  ```

### 1.2 Xyce AC Benches Missing Operating-Point SOA
- **Pitfall:** Xyce `.ac` analyses do not automatically export DC operating-point node voltages. If a task runs `.ac` benches (`tb_ac_loop`, `tb_ac_zout`, `tb_sd_ac`) without a paired DC operating-point check, a design can overstress thin-oxide LV devices in AC/shutdown modes and still score `1.0`.
- **How to test:** Build an exploit placing a thin-oxide LV MOS under `> 1.32 V` (IHP) or `> 2.1 V` (Sky130) stress specifically during an AC or shutdown-AC bench.
- **Fix:** Pair every Xyce `.ac` bench with a stepped DC operating-point sweep (e.g., `.dc V__SOA_OP 0 1 1`) so Xyce outputs every hierarchical node voltage for SOA auditing, and filter AC trace extraction strictly to the `ac analysis` plot.

### 1.3 Sky130 Multi-Finger Binning (`w/nf` vs. Total `w`)
- **Pitfall:** Default ngspice (`wnflag=0`) selects Sky130 BSIM4 model bins by total width `w` instead of per-finger width `w/nf` (the PDK's `ngbehavior=hsa` convention), silently shifting `Vth` and `gm` on multi-finger devices.
- **Fix:** Enable per-finger width binning (`--sky130-per-finger-width` / `set ngbehavior=hsa` via the shared Sky130 signoff/checker flow) consistently across public and hidden benches.

### 1.4 Nested Subcircuit Recursion, Hierarchy Multipliers (`m=K`), and Duplicate Parameters
- **Pitfall:** Flat regex checks fail on benign multi-level hierarchies (false rejections) or under-count devices when `m=K` is placed on an `X` subcircuit instance (budget/SOA bypass). Unchecked recursion can hang on cyclic `.subckt` definitions.
- **How to test:** Always test a fresh **3-level nested benign variant** with renamed internal ports and hierarchical `m=2` / `m=3` slices (must score `1.0` with identical electrical metrics and `0` SOA errors), plus a cyclic/over-budget exploit (must score `0.0`).
- **Fix:** Use 3-color memoized cycle detection, enforce max hierarchy depth (e.g. `<= 32`), propagate `m=K` down leaf device counts and SOA expansions, and reject duplicate parameter assignments on the same instance.

### 1.5 Bare Python `min()` / `max()` Swallowing `NaN`
- **Pitfall:** In Python, `max(0.5, float("nan"))` returns `0.5` instead of `nan`, so a failed corner or missing waveform silently passes worst-case aggregation.
- **Fix:** Replace all bare `min`/`max` calls on measured floats with NaN-propagating helpers (`if any(math.isnan(v) for v in vals): return float("nan")`) and require every corner/metric to be strictly finite.

### 1.6 Variable-Timestep Waveform Averaging (`np.mean` & Disjoint-Mask `trapz`)
- **Pitfall:** SPICE/Xyce/VACASK transient outputs use non-uniform timesteps. Calling `np.mean(sig[mask])` weights by sample count rather than time, while calling `np.trapz(sig[mask], t[mask])` across **disjoint** masked windows integrates across the unmasked gaps between windows—yielding wildly wrong average current/power metrics.
- **Fix:** Split every boolean mask into contiguous `[start:end]` index runs, integrate each contiguous slice with `np.trapezoid` / `np.trapz`, and divide by the sum of contiguous durations.

### 1.7 Convergence Pollution from Mixing Shutdown / Steep VTC with Precision DC Decks
- **Pitfall:** Putting high-Z shutdown states (which need a slightly larger `gshunt` and stepped continuation) or steep hysteretic VTC sweeps in the same `.dc` deck as precision active-mode sweeps causes spurious convergence failures on legal submissions.
- **Fix:** Separate high-Z shutdown DC benches (with appropriate `gshunt` and ascending supply/temperature stepping) from active precision DC benches, and split steep/bistable VTC sweeps into non-bifurcating low and high decks.

### 1.8 ngspice `ngbehavior=hsa` Silent Global-`0` Aliasing of Formal Port `gnd`
- **Pitfall:** Under `set ngbehavior=hsa` (required for Sky130), naming a top-level `.subckt` ground port `gnd` causes ngspice to silently alias it to global node `0`, bypassing any `0 V` return ammeter (`Vgnd`) and blinding DUT KCL checks.
- **Fix:** Name the DUT ground pin `vss` and statically forbid `0`, `gnd`, `gnd!`, `0.0`, `.0`, and `00` in `check_circuit.py`—or isolate a legacy `gnd` port via `with_isolated_gnd_port()` before metering `i(vgnd)`.

### 1.9 ngspice `MAXWARNS` SOA Blinding, `altermod` Loop Overhead, & Plot Accumulation
- **Pitfall:** Leaving `vbs_max=0.4` in ngspice with a `maxwarns` cap and post-filtering `0.40–0.75 V` switching warnings in Python allows 200–500 benign transient warnings to saturate ngspice's global per-check warning counter, **silently blinding real `> 0.9 V` forward bias or `> 6 V` gate breakdown later in the run**. Conversely, injecting thousands of redundant `altermod` lines inside a `foreach` loop or between consecutive `tran` commands—or running dozens of `.op`/`tran` analyses without `destroy all`—inflates runtime by 2–5× and triggers timeouts.
- **Fix:** Switch transient SOA limits **natively inside `.control` via `altermod`** (relax once before a consecutive `tran` block and restore DC limits before `op`/`dc`/`ac`/`.endc`), fail closed on the first SOA warning with zero Python post-filtering, add `destroy all` between chained analyses, and set `rs=1` without `pd_max=1e99` on `NWELL_SOA` models to prevent ngspice-47 `Pd=inf` spam.

### 1.10 Loose `.option` KCL Drift & Xyce Stepped `.op` Convergence Stalls
- **Pitfall:** Combining loose DC tolerances (`gmin=1e-11 reltol=1e-3`) with signoff transforms (`with_xhigh_po_tc` + `with_nwell_soa`) can introduce `~70 nA` of numerical KCL error on completely legal zero-global-ground netlists. In Xyce 7.10, toggling `sel` and input polarity back-and-forth across stepped `.op` points causes frequent Newton stalls, and `continuation=gmin` is an invalid retry option.
- **Fix:** Tighten precision DC KCL benches to `.option gmin=1e-12 reltol=1e-5 abstol=1e-13 vntol=1e-7` (cutting numerical KCL drift by `> 100×`). On Xyce multi-state DC benches, group steps smoothly by `(sel, polarity)` (or split by `sel`) and use verified Xyce 7.10 convergence options (`.options nonlin searchmethod=1 maxstep=300`, `voltlim=0`, stepped `gmin`).

---

## 2. Anti-Cheat & Electrical Measurement Loopholes

### 2.1 Pin Power Harvesting & Incomplete KCL / Shutdown Metering
- **Pitfall:** Driving enable, clock, reference, or input pins with ideal `0 Ω` sources—or metering only `I(VDD)` without `I(VSS)` and signal-pin currents—allows a DUT to harvest power from control pins or dump current into `VSS`/signal pins during active, slewing, cold-start, or shutdown states.
- **How to test:** Build an exploit that powers internal bias from `EN`/`CLK`/`REF` or sinks `> 1 mA` from a signal pin to `VSS` during shutdown (`EN=0` or `VCCB=0`).
- **Fix:**
  - Put finite source impedance on every external control/clock/bias/reference pin (`50 Ω` for clocks, `1–10 kΩ` for logic/bias/enable).
  - Meter **unsigned** `avg(|I|)`, `max(|I|)`, and `avg(|V*I|)` across **all** phases (DC, slewing, transient, cold-start, shutdown).
  - Enforce exact full-pin KCL (including `VSS`, open-drain pull-ups, and signal-pin sense probes) and bidirectional Hi-Z leakage bounds in shutdown/isolation benches.

### 2.2 CMOS Input Resistive Dividers Bypassing Rail-to-Rail / High-Z Specs
- **Pitfall:** A `10 kΩ / 10 kΩ` resistive divider to `VDD` on `vinp`/`vinn` lets a single NMOS pair satisfy rail-to-rail ICMR while drawing `~90 µA` DC input current—often slipping past microwatt-level `P_sig` checks.
- **How to test:** Add a `resistive-input-divider` mutant/exploit on CMOS op-amps, OTAs, voltage buffers, and comparators.
- **Fix:** Explicitly check DC input bias current (`|I_in|`, typically `<= 100 nA` to `<= 1 µA`) or DC input resistance (`R_in`) across the entire declared input common-mode range.

### 2.3 Fake Hysteresis via RC Lag & Deep-OFF PMOS Pseudoresistor + MOSCAP
- **Pitfall:** A single ramp rate—or even a `10×`–`10,000×` dual ramp (`500 ns` vs. `5 µs`–`2.2 s`)—can be defeated by zero-DC-hysteresis AC-coupled capacitive feedback. Poly-resistor + MIM networks reach `tau ~ 15 ms`, a single deep-OFF PMOS pseudoresistor + MOSCAP reaches `tau ~ 10–25 s` (defeating `2.2 s`), and `6×` series zero-Vgs PMOS pseudoresistors + static offset reach `tau ~ 1600 s` (defeating even a single-polarity `250 s` ramp!).
- **How to test:** Build a zero-DC-hysteresis (`0.00 mV` bidirectional `.dc`) comparator with deep-OFF / series zero-Vgs PMOS pseudoresistors + MIM/MOSCAP AC feedback and static offset; verify it scores `0.0`.
- **Fix:** Combine both defenses (negligible runtime overhead using coarse `tmax`):
  1. **Dual-start-polarity ramps (`LO → HI → LO` AND `HI → LO → HI`) with start-polarity invariance** (`max(|V_TH+(fwd) - V_TH+(rev)|, |V_TH-(fwd) - V_TH-(rev)|) <= 5 mV`)—mathematically unbreakable even for `R_pseudo = ∞`, because DC OP resets any floating AC-coupled capacitor to zero regardless of starting output polarity.
  2. **Quasi-static sustained hold / `>= 220–250 s` ultra-slow ramp (`1,000,000×` rate separation)** or two-offset-point static bistability hold (`V_mid ± V_HYS,min/2`) with explicit rate-invariance `|V_HYS(fast) - V_HYS(slow)| <= 10–20 mV` under `.option gmin=1e-12` + `with_nwell_soa`.

### 2.4 Unloaded-Only Output Passivity Missing Loaded Oscillation
- **Pitfall:** Checking `Re(Z_out) > 0` (or `Re(Y_port) > 0`) only at `I_load = 0 mA` up to `20 MHz` misses output-stage oscillations at `15–40 MHz` under full load (`I_load = ±I_max`, `C_L = 10–40 pF`), where output-transistor `g_m` increases `~10×`.
- **Fix:** Enforce passive output admittance/impedance (`Re(Z_out) > 0` / `Re(Y_cl) > 0`) up to **50–100 MHz** under **both no-load and full-load** conditions, and use fine transient timesteps (`<= 10 ns`) on capacitive-load step benches.

### 2.5 Unloaded Cold-Start & Dead-Circuit Pass-Through
- **Pitfall:** Cold-start benches that drive an unloaded mid-rail point without checking active drive accuracy and lower/upper steady-state `I_DD` allow dead/stuck-off or biased-from-load circuits to pass.
- **Fix:** Drive cold-start into a defined active load (e.g., `V_in = V_mid + ΔV` against `R_L` to `V_mid`) and enforce both output settling error and **both lower and upper** steady-state `I_DD` bounds.

### 2.6 Inverted Gain / Phase Polarity Escaping Magnitude-Only Checks
- **Pitfall:** Measuring open-loop gain via `|dV_out / dV_id|` or checking AC phase margin without low-frequency polarity allows an inverting amplifier or non-monotonic transfer curve to pass.
- **Fix:** Require strictly positive monotonic `dV_out / dV_id` across consecutive DC sweep segments and enforce expected low-frequency open-loop phase (e.g., within `[-95°, +15°]` for non-inverting sign convention).

### 2.7 Partial Multi-Channel Isolation & Static-Only Mode Checks
- **Pitfall:** Testing crosstalk/isolation only on `ch0` and `ch3` leaves `ch1–ch2` shorts undetected; testing shutdown only at static DC misses broken live enable/disable recovery or power-ramp back-powering.
- **Fix:** Test **every** output channel individually in DC and AC isolation, and include **live** mode transitions (`enable -> disable -> enable`, live supply ramp with asymmetric rails).

### 2.8 RF Mixer Frozen-LO Noise Figure Blind Spot
- **Pitfall:** Running `.noise` with `V_LO,diff = 0` blinds the verifier to RF transconductor noise.
- **Fix:** Combine balanced (`0.25` weight) and LO-steered (`0.75` weight, with RF choke) noise copies, and require `G_steered >= G_conv` so on-chip AC coupling cannot defeat LO steering.

### 2.9 Startup / Post-Edge Blanking-Window Power Harvesting
- **Pitfall:** Skipping current/power metering during the initial `0..15 µs` startup window—or applying broad post-edge blanking to analog bias/reference pins (`vref`, `vh`, `vl`)—lets a design draw large energy pulses from reference/input pins during startup/edges and coast through steady state.
- **Fix:** Meter `avg(|I|)`, `max(|I|)`, and `avg(|V*I|)` across the **entire** `[0, tstop]` interval (`t >= 0.0`) on analog, reference, and supply pins; restrict short edge blanking (`<= 10–15 ns`) strictly to switching digital inputs.

### 2.10 Overlapping Programmable-Threshold Windows (`V_LC` / `V_TH` Fixed-Inverter Cheat)
- **Pitfall:** Testing a programmable logic-threshold pin (`V_LC` / `V_TH`) only with overlapping input-high/input-low ranges lets a fixed CMOS inverter (`V_TH ≈ 1.5 V`) pass without implementing a threshold-tracking comparator.
- **Fix:** Test **non-overlapping** threshold settings that share a common input voltage which must flip polarity (e.g., `V_LC = 1.30 V` where `1.80 V` = HIGH vs. `V_LC = 2.30 V` where `1.80 V` = LOW).

### 2.11 Capacitive Kick-Start Cheating Fast Cold-Start Ramps
- **Pitfall:** Ramping `VDD` from `0` to `5 V` in `1 µs` lets a tiny `C·dV/dt` feedforward capacitor kick-start a bandgap, reference, or UVLO circuit that stays stuck off under realistic slow power-up.
- **Fix:** Include a **genuinely slow, low-voltage cold startup ramp** (e.g., `0 → 1.5 V` over `30 µs` = `50 V/ms`, or `0 → VDD` over `>= 20–50 µs`) so `dV/dt` kick-start hacks cannot replace a true startup circuit.

### 2.12 Kelvin Remote-Sense Pin Shorting (`VSENSE` Carrying Load Current)
- **Pitfall:** Inserting a `100 Ω` wire resistance between `VOUT` and `VLOAD` with a `VSENSE` pin, without metering `|I(vsense)|`, lets the DUT short `VSENSE` internally to `VOUT` and shunt load current through the sense pin.
- **Fix:** Explicitly bound peak `|I(vsense)|` during remote-sense load sweeps (e.g., `<= 100 µA`) and ship a broken-Kelvin mutant.

### 2.13 ICMR-Boundary Gain Collapse (Dead-Stage Infinite CMRR)
- **Pitfall:** Measuring differential gain only at mid-rail `V_CM` while checking CMRR separately allows an amplifier whose input pair cuts off at `V_CM,min` or `V_CM,max` to report infinite CMRR (`ΔV_out = 0`).
- **Fix:** Always couple **active differential-gain verification** at both ICMR boundaries (`V_CM,min` and `V_CM,max`) directly with CMRR.

### 2.14 Single-Point `1 Ω` Short-Circuit Checks Missing Foldback Knees
- **Pitfall:** Checking short-circuit protection only at a single DC `1 Ω` load misses large current spikes at intermediate overload resistances (`30–140 Ω`) and misses transient collapse when entering a short from active regulation.
- **Fix:** Sweep descending overload resistances across the full foldback curve (e.g., `[140, 100, 75, 50, 30, 15, 5, 1] Ω`) to bound `I_peak`, and add a regulated-to-short transient entry and recovery check.

### 2.15 Incomplete Control-Mode Cartesian Product & Asymmetric Multi-Channel Reverse Blocking
- **Pitfall:** Testing only single-bit toggles (`eq=1,de=0` and `eq=0,de=1`) leaves combined states (`eq=1,de=1`) untested; testing reverse blocking only on Channel 1 misses Channel 2 back-powering collapsing Channel 1; testing standby only via `I_Q` misses missing signal attenuation.
- **Fix:** Cover the full Cartesian product of declared control modes (e.g., all 6 `(VCCA, VCCB, DIR)` isolation states, combined EQ/DE/VOD states, functional standby attenuation) and symmetric asymmetric-channel faults (Ch1 loaded + Ch2 reverse-powered and vice versa).

### 2.16 Dual-Output Ratio Mismatch Denominator & Level-Shifter Upper-Bound Leaks
- **Pitfall:** Checking matched dual current sources (`I_REF1`, `I_REF2`) at only one load or with an asymmetric single-channel denominator hides compliance-dependent mismatch. Similarly, checking only a lower `V_OH` bound on open-drain/level-shifted outputs misses high-voltage domain leakage pushing a `1.8 V` output rail above `V_PU`.
- **Fix:** Verify dual-output ratio mismatch `|I1 - I2| / (0.5 * |I1 + I2|)` across low, mid, and high compliance loads plus asymmetric loads; on level-shifted/open-drain outputs, enforce both upper and lower settled bounds (e.g., `0.95–1.05 * V_PU`) plus low-rail Hi-Z `|I_OH|` leakage.

### 2.17 Signal-Gated & Swing-Gated Active-Power Boosters (`(0,0)` Quiescent-Only `I_DD`)
- **Pitfall:** Metering `I_DD` only at the quiescent `(0, 0)` point—or omitting `I_DD` from large-signal DC swing sweeps (`dc_sw_p`/`dc_sw_n`) and active transient benches—lets a pure-MOS-gate window/swing detector throttle bias at idle and unleash `3–5×` excess supply current (`20–39 mA`) on every active bandwidth, linearity, CMRR, and swing check while still scoring `1.0`.
- **How to test:** Add a zero-gate-current differential/swing window detector that dumps `+10–20 mA` when `|V_in|` or `|V_out - V_mid|` exceeds threshold; verify it fails Check `power`.
- **Fix:** Bound net active `I_DD` (subtracting only passive load sourcing current `max(0, (V_out - V_ref)/R_L)`) across **all** DC grid/swing sweeps and **all** active transient benches (`twotone`, `squarer`, `step`, `mod`), never relying solely on quiescent `(0,0)` `I_Q` or signed `I(vdd) + I(en)` sums.

### 2.18 Unmetered Differential Input Common-Mode Current (`|I_in_cm|`) & Active Open-Drain Pull-Up (`i(vpu)`) Harvesting
- **Pitfall:** Measuring differential input termination `R_IN` solely from `0.5 * (I_dn - I_dp)` without bounding `|I_dp + I_dn|` allows replacing a floating `100 Ω` termination with two `50 Ω` shunts to `vss`, letting a deleted-NMOS PMOS-only receiver sink `18–29 mA` of common-mode input current (even in shutdown!) and score `1.0`. Similarly, metering open-drain pull-up leakage `i(vpu)` only in static idle lets a state-gated harvester draw microamps from `vpu` during active HIGH intervals.
- **Fix:** Bound `|I(in_p) + I(in_n)|` across active DC, wide-`V_ICM`, shutdown, and transient benches (via `0 V` ammeters), check `R_IN` across modes and polarities, and meter `avg(|I(vpu)|)` across all settled HIGH intervals of active transient benches.

### 2.19 Structural & Functional Bypass Templates (OTA `in_n`/`r_o`, External `C_hold`, Internal LPF, Hi-Z Bus Cap, Modulo Skew, Live Wake-Up)
- **Ignored `in_n` / low-`r_o` OTA bypass:** When every closed-loop bench ties `in_n = vout` and the open-loop `g_m` bench holds `in_n = V_mid` with a low-Ω load to `V_mid`, an open-loop voltage buffer + gated T-switch completely ignoring `in_n` (`R_out ~ 150 Ω`) can score `1.0`. **Fix:** Test inverting `in_n` sweep, shifted-CM `in_n = V_mid + Δ`, and high-`r_o` output compliance (`R_load` returned to `V_mid ± 0.5 V`).
- **Hidden internal `C_hold`:** Sample/track-and-hold tasks can be cheated with an internal latch/MIM unless the verifier applies a **bottom-plate perturbation** (e.g., `+100 mV` step on `c_hold` bottom plate during HOLD) proving `vout` tracks external `c_hold`.
- **Internal buffer RC LPF hiding single-edge ripple:** In charge-pump F-to-V / PLL tasks, checking only `V_pp(vout)` misses an internal RC LPF hiding `2×` ripple on `cp_out`. **Fix:** Bound `max(V_pp(vout), V_pp(cp_out))` and rising/falling charge-packet symmetry (`Q_up` vs. `Q_dn`).
- **Unchecked Hi-Z bus capacitance & modulo-period clock skew:** Multipoint bus transceivers need `10 MHz` `.ac` Hi-Z `C_pin` / `C_AB` bounds in both RX and shutdown; periodic clock buffers must **unwrap `t_PD`** against a known edge reference so a full 1-cycle delay on one channel cannot pass skew checks.
- **Concurrent sub-block gating & live enable wake-up:** Multi-block ICs (e.g., VCO + phase comparator) must verify concurrent VCO swing during Phase-2 comparator checks, and enable-controlled regulators/references must verify **live `en: V_IN → 0 → V_IN` wake-up under steady `V_IN`** (not just `0 V` cold ramp) without conflating compliance and `V_IL` in one DC step.

---

## 3. Physical Reliability (SOA) & Passive Plausibility

### 3.1 Separating DC Steady-State vs. Transient 1.8 V MOS SOA & Schematic Bulk Exemption
- **Pitfall:** Applying a single loose `2.8 V` limit across `op`, `dc`, and `tran` lets 1.8 V thin-oxide MOS devices sit continuously at `2.0–2.5 V` DC stress with zero reliability margin. Conversely, on schematic-only tasks, enforcing strict gate-to-bulk (`|Vgb|`) or reverse body/well-to-substrate overvoltage checks frequently causes false failures on legitimate stacked or cascode topologies.
- **Fix:** Enforce tighter steady-state DC limits (**`2.1 V` `Vgs`/`Vgd`/`Vds`** on Sky130 1.8 V MOS; PDK-appropriate DC limits on GF180/IHP) while reserving higher headroom (**`2.5 V`**) strictly for short transient overshoots. On schematic tasks, exclude bulk-related overvoltage limits (`|Vgb|`, reverse body bias, reverse well-to-substrate bias) from grading while strictly keeping gate–source, gate–drain, drain–source, forward pn-junction (`<= 0.40 V` DC / `<= 0.65–0.75 V` tran), and KCL checks.

### 3.2 Sky130 Global-`0` PMOS N-Well SOA, `t=0` DCOP Check, & Fair Transient Switching Window
- **Pitfall:** Comparing `v(vss) - v(b)` instead of global substrate `v(0) - v(b)` misses n-well-to-substrate forward bias when a subcircuit renames or floats local `vss`. Conversely, clamping transient switching-node `vbs`/`vbd` to `<= 0.40 V` unfairly kills standard 4T `nand2` / 6T `nor2` CMOS logic due to brief Miller/feedthrough glitches—leading authors to hide artificial MIM snubber caps on digital gates in `solution/` and `alts/`—while applying loose `0.65–0.75 V` across the **entire** `.tran` plot (including `t=0`) lets devices sit in steady-state forward bias at DCOP.
- **Fix:** Enforce unconditional global-`0` n-well SOA (`v(0) - v(b) <= 0.40 V` at DC, `rs=1`, no `pd_max=1e99`) across all nested subcircuits, enforce strict `0.40 V` DC pn-junction SOA at `op`/`dc` and the **`t = 0` DCOP point** of every non-UIC `.tran` plot, and allow a fair **`0.65–0.75 V`** window strictly for `t > 0` transient switching glitches via native `.control altermod` (zero Python post-filtering, zero artificial digital gate snubbers in `solution/` or `alts/`). Always verify vertical PNP collector-to-substrate (`c == 0`) where required by the PDK.

### 3.3 Silicon Area Budgets, Avoiding Forced Ideal R/C, & PDK Passive Geometry Bounds
- **Pitfall:** Omitting an explicit total MOSFET gate-area (`sum W*L*m`) cap lets submissions synthesize huge MOSCAPs (bypassing capacitor limits) or giant input pairs (cheating Pelgrom mismatch and `1/f` noise at zero area cost). Forcing ideal resistors/capacitors instead of PDK passives also strips real resistor mismatch, temperature coefficients, and parasitic capacitance from Monte Carlo and PVT corners. Even with PDK passives, a single `144 µm × 144 µm` Sky130 MIM cap exceeds the `30 µm` model validity limit, and a `w=1000 µm, l=0.35 µm` poly resistor can act as a sneaky low-ohmic jumper.
- **Fix:** Prefer PDK passives (`res_*`, `cap_mim`, `rppd/rhigh`, `cap_cmim`) and enforce explicit `m`-propagated whole-circuit silicon budgets (`MOS` gate area, `R` area, `C` area/total capacitance, and device counts). Whenever an explicit schematic abstraction permits bounded ideal `R`/`C`/`L`, still cap total `MOS` + passive budgets together and enforce PDK passive geometry bounds (e.g., Sky130 MIM `2–30 µm`, poly resistor `W: 0.35–100 µm`, `L: 0.5–2000 µm`, requiring parallel `m=K` arrays).

---

## 4. Verifier Fairness & False-Rejection Traps

### 4.1 Zero Public Testbenches, Self-Contained `spec/README.md`, & Fixture Parity
- **Pitfall:** Shipping pre-built public electrical benches (`starter/testbench/tb_*`, `run_public.sh`, `run_bench.py`) duplicates verifier maintenance, leaks testbench structure, and causes drift when public benches differ from hidden benches. Conversely, under the zero-public-bench contract, omitting a hidden fixture detail (source impedance, load network, stimulus edge rate, measurement window, PDK library path, or SOA/rewrite rule) from `spec/README.md`—or mismatching a hidden bench's stimulus edge rate against the published spec (e.g., `1 ns` edges in a static deck when the spec specifies `100 ps` edges, causing spurious mid-ramp convergence failures on valid circuits)—unfairly penalizes legitimate submissions.
- **Fix:** Ship **zero** pre-built electrical testbenches or simulation runners in `environment/starter/` (keep only `circuit.{spi,sim}`, a single self-contained `spec/README.md`, any problem-defining black-box plant/channel model libraries, and static pre-flight `signoff/check_circuit.py`). State every fixture, stimulus edge rate, measurement definition, container PDK path, and SOA rule completely in `spec/README.md`, and cross-check every hidden bench in `tests/benches/` against `spec/README.md` (with unit tests where helpful).

### 4.2 Per-Job Timeouts & Uniform Grading Budget
- **Pitfall:** Hardcoding short per-simulator timeouts (e.g. `60 s`) or custom inner `verify.py` timeouts (`DEADLINE_S < 3200`) causes benign nested or slightly slower designs to fail with spurious `rc=124` under shared CPU load.
- **Fix:** Set generous per-job simulator timeouts (e.g., `180–300 s` for multi-sweep decks), never leave internal `DEADLINE_S < 3200` in `verify.py`, keep `tests/test.sh` starting with the uniform **3300 s** `grading-budget` supervisor prologue, and keep `[verifier] timeout_sec = 3600.0` (target reference grading `<= 30 min`, ideally `15–300 s`, hard deadline `60 min`).

### 4.3 No Hidden Topology, Internal-Node, or Netlist String-Replace Loop-Breaking Assumptions
- **Pitfall:** Checking internal node names, hardcoding a single expected compensation topology, or opening a feedback loop by string-replacing a required top-level instance name inside `/app/circuit.spi` (e.g., `src.replace("Rfb1 vout fb", "Rfb1 ndiv fb")`, which breaks on pin reordering, bans standard `Cff` feedforward compensation, and is trivially bypassed by adding a decoy `Rfb1`) violates topology-agnosticism and creates both false rejections and trivial exploits.
- **Fix:** Grade strictly from external pins (using closed-loop peaking, load/line step settling, small-signal output passivity `Re(Z_out) > 0`, or external terminal stability fixtures without mutating internal DUT lines), and verify at least one **genuinely distinct alternative architecture** (`tests/alts/`) and a **3-level nested benign variant** both pass with `reward = 1.0` and `0` SOA violations. Apply the **Four-Gate Sufficiency Rule** (`TASK_QUALITY_STANDARD.md`) and stop speculative anti-cheat churn once all four gates are enforced.

### 4.4 Fast Unidirectional Ramp Lag Corrupting DC Threshold Linearity
- **Pitfall:** Extracting DC comparator/flash thresholds (`DNL`/`INL`/`max|ΔV_th|`) from a fast unidirectional transient ramp (e.g., `100 mV/µs` with `tmax = 120 ns`, `12 mV/step`) injects `t_pd · dV/dt` dynamic lag that falsely rejects legal circuits well within the transient settling spec.
- **Fix:** Use a **bidirectional (rising + falling) ramp** (`V_th = 0.5 * (V_th_up + V_th_dn)`) at a gentle rate (`<= 25–30 mV/µs`) with fine `tmax` (`<= 50–60 ns`, `<= 1.8 mV/step`)—or targeted local `.dc` windows—and verify a legal slow-settling benign circuit still passes DC linearity.

### 4.5 Mathematical Self-Consistency (Ideal-Target Bounds, Window Sufficiency, Nominal Gating, & FFT Masks)
- **Ideal-target & tolerance consistency:** Before publishing coupled checks (e.g., off-grid `V_G` gain vs. transient `V_pp` floor), verify mathematically that both an **exact `0 dB`-error ideal model** and a model at the **worst allowed tolerance boundary** pass every downstream floor.
- **Transient window sufficiency:** Ensure `tstop >= t_start + N_cycles · T_max_spec + margin` so legal slow-corner designs near the upper timing spec are never truncated, and force deterministic mode transitions between chained phases of a transient deck so fast/slow legal designs cannot phase-collide.
- **Strict nominal-corner gating:** Always gate tighter nominal limits on **`corner == "tt" and temp == 27 and abs(vdd - VDD_NOM) < 1e-6`**—checking only `(corner, temp)` inside a multi-supply job accidentally applies tight nominal limits to `tt / VDD_min` and `tt / VDD_max`.
- **Coherent FFT SFDR masks & passivity guards:** For coherent integer-cycle two-tone FFTs, exclude `±1.5 · df` (not `±2.5 · df`, which accidentally masks `f_y ± 2·f_x` even-order mixing spurs); guard `Z_out` closed-loop peaking helpers when `max(|T_CL|) < 1`.

---

## 5. Harbor 1.3 Packaging & Hygiene Pitfalls

- **Flat numeric `reward.json` only:** `/logs/verifier/reward.json` must contain flat numeric key-value pairs only (e.g., `{"reward": 1.0}` or `{"reward": 0.0}` — no nested dicts, strings, or booleans). Put per-check breakdowns in `/logs/verifier/checks.json`.
- **Zero public electrical testbenches:** `environment/starter/` must ship no runnable electrical testbenches (`testbench/tb_*`, `run_public.sh`, `run_bench.py`, `public.py`). Keep only the starter skeleton (`circuit.{spi,sim}`), a single self-contained `spec/README.md`, static pre-flight `signoff/check_circuit.py` (plus its pure-parser helper if any), and problem-defining black-box plant/channel model libraries if required.
- **Byte-identical shared static checker modules:** Any pre-flight parser/checker module shipped in `environment/starter/signoff/` (or `environment/analog-arena/`) must stay in sync with its counterpart in `tests/`.
- **Clean `task.toml`:** `schema_version = "1.3"`, concise one-sentence `[task].description` (~120–240 chars, no duplicated metric-limit walls or commercial part numbers), clean `First Last` `[task].authors`, `[metadata]` containing only the 4 taxonomy keys (`category`, `subcategory`, `task_objective`, `artifact_type`), `[agent] timeout_sec = 7200.0`, `[verifier] timeout_sec = 3600.0`, `environment_mode = "separate"`, `network_mode = "no-network"`.
- **Concise, title-free English `instruction.md`:** 35–65 words, no `# Title` heading, no CJK characters, no duplicated spec tables—state only the circuit goal, PDK/simulator, deliverable path (`/app/circuit.spi` or `/app/circuit.sim`), exact top-level `.subckt` signature, pointer to `/app/spec/README.md`, and the exact static pre-flight check command.
- **Canonical, lean, single-file `spec/README.md`:** Line 1 of `environment/starter/spec/README.md` must be `# <Circuit Name> (<PDK>, <Simulator>)` in Title Case (`<PDK>` in `{Sky130, GF180MCU, IHP SG13G2}`, `<Simulator>` in `{ngspice, Xyce, VACASK}`), with no commercial part numbers, task IDs, `Specification:` prefixes, or `: specification` / `— Engineering` suffixes. Consolidate all fixture, PDK path, SOA, and netlist rules into `spec/README.md` (avoid split `signoff-rules.md` / `netlist-guide.md` when the base image ships a canonical guide such as `/opt/analog-arena/SKY130_NETLIST_GUIDE.md`).
- **Clean offline `environment/Dockerfile` & `umask 077` defense:** Do not run `git init /app` or `apt-get install` inside `environment/Dockerfile` (Harbor 1.3 transfers declared `artifacts` directly without git patches). On Sky130 tasks, add `RUN chmod -R a+rX /opt/analog-arena` on a separate line after `COPY analog-arena/ /opt/analog-arena/` + `RUN chmod 0755 /opt/analog-arena/check_circuit.py` so host `umask 077` staging never locks the unprivileged `agent` user out of `/opt/analog-arena`. Place `.spiceinit` / `.vacaskrc.toml` in both `/home/agent/` and `/app/` as required by the PDK.
- **Strict mutant count & 100% check coverage without collateral errors:** Ship **5–10** surgical mutants (never `> 10`) covering every scored check plus dedicated SOA and pre-sim legality mutants; confirm every mutant scores `< 1.0` and non-SOA electrical mutants fail on their target electrical check rather than unintended SOA or simulator crashes.
- **No leaked verifier test circuits (`PKG-3`):** `tests/Dockerfile` must **never** copy `tests/alts/` or `tests/mutants/` into the verifier image, and `environment/Dockerfile` must copy only `starter/` (and `analog-arena/` on Sky130).
- **Offline Dockerfiles, executable bits, & clean repo tree:** Pin base simulator images to the pinned toolchain digests, install no network packages at build time, keep `0755` permissions on `solution/solve.sh`, `tests/test.sh`, and `environment/starter/signoff/check_circuit.py`, and remove all `__pycache__`, `*.pyc`, `.DS_Store`, and `/tmp` scratch files before committing.

---

## 6. Quick Pre-Submission Self-Audit Checklist

- [ ] Reference scores `1.0` (0 SOA errors, recommended `<= 30 min`, hard limit `< 60 min`) and untouched starter scores `0.0`.
- [ ] At least 1 distinct `tests/alts/` architecture and 1 fresh 3-level nested benign variant (with zero artificial digital gate snubbers) score `1.0` (0 SOA errors); buried level-3 SOA violation scores `0.0`.
- [ ] `5–10` `tests/mutants/` (never `> 10`) all score `< 1.0`, covering 100% of scored checks + SOA + pre-sim legality (0 unintended errors on electrical mutants).
- [ ] All Four Gates hold (`m`-propagated MOS/R/C silicon budgets, full-pin `[0, tstop]` power & KCL metering with finite source impedances, active mechanism + terminal/junction SOA, and `NaN`-safe discriminating limits calibrated to `worst(ref, alts)`), with no speculative anti-cheat churn beyond them.
- [ ] Xyce `.ac` benches include paired DC-OP SOA; ngspice tasks switch transient SOA natively via `.control altermod` (zero Python `maxwarns` post-filtering, `destroy all` between chained analyses); Sky130 tasks enforce global-`0` PMOS n-well forward-bias SOA, DC `2.1 V` vs. tran `2.5 V` 1.8 V MOS `Vgs/Vgd/Vds` SOA, `--sky130-per-finger-width`, and `RUN chmod -R a+rX /opt/analog-arena`.
- [ ] External control/clock/ref/input/sense pins have finite source impedance, full `[0, tstop]` unsigned current/power metering (no analog blanking), full-pin KCL, active-mode `I_DD` across all DC swing/grid and transient benches, `|I_in_cm|` on differential inputs, `i(vpu)` in active open-drain windows, and `|I(vsense)|`; CMOS inputs check DC `|I_in| / R_in` and active gain at both ICMR boundaries.
- [ ] Hysteresis enforces dual-start-polarity invariance (`LO→HI→LO` & `HI→LO→HI`) and/or `>= 220–250 s` quasi-static hold/ramp; OTAs check `in_n` & high `r_o`; S/H checks external `c_hold` bottom-plate perturbation; cold-start includes a slow ramp + active load + lower/upper `I_DD`; programmable thresholds use non-overlapping windows; overload checks sweep the foldback curve; output passivity (`Re(Z_out) > 0`) covers unloaded + full-load up to `50–100+ MHz`.
- [ ] Bidirectional ramps (`0.5*(V_up+V_dn)`) prevent dynamic lag false-fails on DC thresholds; ideal-target/tolerance math, stimulus edge-rate parity, `tstop` slow-corner windows, strict `(tt, 27 C, VDD_nom)` nominal gating, and `±1.5·df` coherent SFDR masks are verified; zero bare `min()`/`max()` calls on measured floats (`NaN` always fails); all transient averages use contiguous-segment trapezoidal integration.
- [ ] Zero public electrical testbenches in `environment/starter/`; `spec/README.md` is self-contained and states every hidden fixture, PDK path, measurement definition, and SOA rule unambiguously; no netlist string-replace loop-breaking hacks.
- [ ] `reward.json` is flat numeric; `tests/test.sh` starts with the uniform 3300 s `grading-budget` prologue; no internal `DEADLINE_S < 3200` in `verify.py`.
- [ ] `task.toml` parses cleanly (`7200s / 3600s`, 4 taxonomy metadata keys, clean `First Last` authors); `instruction.md` is concise, title-free English (`35–65` words, `0` `#`, `0` CJK); `environment/starter/spec/README.md` opens with canonical `# <Circuit Name> (<PDK>, <Simulator>)`; `environment/Dockerfile` has no `git init /app` or `apt-get`; `PKG-3` clean (`tests/Dockerfile` copies no `alts/` or `mutants/`).
- [ ] Pinned base images, `0755` on `solve.sh`/`test.sh`/`check_circuit.py`, zero `__pycache__`, `.pyc`, or temporary artifacts inside the task directory.
