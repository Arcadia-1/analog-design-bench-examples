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

### 2.3 Fake Hysteresis via Asymmetric RC Lag
- **Pitfall:** Testing comparator/supervisor hysteresis with a single ramp rate (e.g., `0.005 mV/ns`) can be cheated by an asymmetric `~15 µs` RC delay network with `< 0.1 mV` of real DC hysteresis.
- **Fix:** Measure hysteresis at **two ramp rates separated by at least `10×`** (e.g., `0.005 mV/ns` and `0.0005 mV/ns`, or `500 ns` and `5–10 µs`) directly at the DUT pins, requiring both rates to stay within the declared hysteresis band.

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

---

## 3. Physical Reliability (SOA) & Passive Plausibility

### 3.1 Separating DC Steady-State vs. Transient 1.8 V MOS SOA
- **Pitfall:** Applying a single loose `2.8 V` limit across `op`, `dc`, and `tran` lets 1.8 V thin-oxide MOS devices sit continuously at `2.0–2.5 V` DC stress with zero reliability margin.
- **Fix:** Enforce tighter steady-state DC limits (**`2.1 V` `Vgs`/`Vgd`/`Vds`, `2.5 V` `Vgb`** on Sky130 1.8 V MOS; PDK-appropriate DC limits on GF180/IHP) while reserving higher headroom (**`2.5 V` / `3.5 V`**) strictly for short transient overshoots.

### 3.2 Sky130 Global-`0` PMOS N-Well SOA, `t=0` DCOP Check, & Fair Transient Switching Window
- **Pitfall:** Comparing `v(vss) - v(b)` instead of global substrate `v(0) - v(b)` misses n-well-to-substrate forward bias when a subcircuit renames or floats local `vss`. Conversely, clamping transient switching-node `vbs`/`vbd` to `<= 0.40 V` unfairly kills standard 4T `nand2` / 6T `nor2` CMOS logic due to brief Miller/feedthrough glitches—while applying loose `0.65–0.75 V` across the **entire** `.tran` plot (including `t=0`) lets devices sit in steady-state forward bias at DCOP.
- **Fix:** Enforce unconditional global-`0` n-well SOA (`v(0) - v(b) <= 0.40 V` at DC) across all nested subcircuits, enforce strict `0.40 V` DC pn-junction SOA specifically at the **`t = 0` DCOP point** of every non-UIC `.tran` plot, and allow a fair **`0.65–0.75 V`** window strictly for `t > 0` transient switching glitches. Always verify vertical PNP collector-to-substrate (`c == 0`) where required by the PDK.

### 3.3 Ideal R/C Budgets & PDK Passive Geometry Bounds
- **Pitfall:** Unbounded ideal capacitors (`35 pF+` decoupling/Miller caps) or resistor dividers (`180 kΩ / 20 kΩ` across `VDD–VSS`) let designs cheat area/bandwidth trade-offs. Even with PDK passives, a single `144 µm × 144 µm` Sky130 MIM cap exceeds the `30 µm` model validity limit, and a `w=1000 µm, l=0.35 µm` poly resistor can act as a sneaky low-ohmic jumper.
- **Fix:** Enforce explicit total R/C budgets (`passive_rules`) whenever ideal passives are permitted, and enforce PDK passive geometry bounds (e.g., Sky130 MIM `2–30 µm`, poly resistor `W: 0.35–100 µm`, `L: 0.5–2000 µm`, requiring parallel `m=K` arrays instead of out-of-range single instances).

---

## 4. Verifier Fairness & False-Rejection Traps

### 4.1 Public vs. Hidden Testbench Parity
- **Pitfall:** Public `starter/testbench/` uses `0 Ω` supplies or simplified loads while hidden `tests/benches/` adds `RSUP = 1 Ω` or different `C_load` / `R_in`—causing legitimate designs validated locally to fail hidden grading unexpectedly.
- **Fix:** Render public nominal-TT testbenches directly from the exact same hidden bench templates (byte-identical at `tt / 27 °C`), and document every hidden corner, stimulus, and source impedance in `spec/README.md` and `spec/signoff-rules.md`.

### 4.2 Per-Job Timeouts & Uniform Grading Budget
- **Pitfall:** Hardcoding short per-simulator timeouts (e.g. `60 s`) or custom inner `verify.py` timeouts (`1800 s`) causes benign nested or slightly slower designs to fail with spurious `rc=124` under shared CPU load.
- **Fix:** Set generous per-job simulator timeouts (e.g., `180–300 s` for multi-sweep decks), keep `tests/test.sh` starting with the uniform **3300 s** `grading-budget` supervisor prologue, and keep `[verifier] timeout_sec = 3600.0` (with reference grading comfortably under ~15 min, ideally `15–180 s`).

### 4.3 No Hidden Topology or Internal Node Assumptions
- **Pitfall:** Checking internal node names, hardcoding a single expected compensation topology, or tightening parasitic limits (e.g., `C_io` / transient `P_in` / enable blanking window) so tightly that only the reference passes.
- **Fix:** Verify at least one **genuinely distinct alternative architecture** (`tests/alts/`) and a **3-level nested benign variant** both pass with `reward = 1.0` and `0` SOA violations.

---

## 5. Harbor 1.3 Packaging & Hygiene Pitfalls

- **Flat numeric `reward.json` only:** `/logs/verifier/reward.json` must contain flat numeric key-value pairs only (e.g., `{"reward": 1.0}` or `{"reward": 0.0}` — no nested dicts, strings, or booleans). Put per-check breakdowns in `/logs/verifier/checks.json`.
- **Byte-identical shared signoff modules:** Every checker/signoff helper shipped in `environment/starter/signoff/` must be byte-identical to its counterpart in `tests/`.
- **Clean `task.toml`:** `schema_version = "1.3"`, `[metadata]` containing only the 4 taxonomy keys (`category`, `subcategory`, `task_objective`, `artifact_type`), `[agent] timeout_sec = 7200.0`, `[verifier] timeout_sec = 3600.0`, `environment_mode = "separate"`, `network_mode = "no-network"`.
- **Concise, title-free English `instruction.md`:** 35–65 words, no `# Title` heading, no duplicated spec tables—state only the circuit goal, PDK/simulator, deliverable path (`/app/circuit.spi` or `/app/circuit.sim`), exact top-level `.subckt` signature, and pointers to `/app/spec/` and local checks.
- **100% mutant check coverage without collateral errors:** Ship 8–10 surgical mutants covering every scored check plus dedicated SOA and pre-sim legality mutants; confirm every mutant scores `< 1.0` and non-SOA electrical mutants fail on their target electrical check rather than unintended SOA or simulator crashes.
- **Offline Dockerfiles & clean repo tree:** Pin base simulator images consistently, install no network packages at build time, keep `tests/test.sh` executable, and remove all `__pycache__`, `*.pyc`, `.DS_Store`, and `/tmp` scratch files before committing.

---

## 6. Quick Pre-Submission Self-Audit Checklist

- [ ] Reference scores `1.0` (0 SOA errors, target `15–180 s`, max `< 15 min`); untouched starter scores `0.0`.
- [ ] At least 1 distinct `tests/alts/` architecture and 1 fresh 3-level nested benign variant score `1.0` (0 SOA errors).
- [ ] All `tests/mutants/` score `< 1.0`, covering 100% of scored checks + SOA + pre-sim legality (0 unintended errors on electrical mutants).
- [ ] All VACASK/SPICE parser exploits (comment smuggling, token gluing, duplicate params, cyclic/nested `m=K`) score `0.0`.
- [ ] Xyce `.ac` benches include paired DC-OP SOA; non-UIC `.tran` checks enforce `0.40 V` DC junction SOA at `t = 0`; Sky130 tasks enforce global-`0` PMOS n-well SOA, DC/tran 1.8 V MOS SOA, and `w/nf` binning.
- [ ] External control/clock/ref/input/sense pins have finite source impedance, full `[0, tstop]` unsigned current/power metering (no analog blanking), full-pin KCL, and `|I(vsense)|` checks; CMOS inputs check DC `|I_in| / R_in` and active gain at both ICMR boundaries.
- [ ] Hysteresis uses `>= 10×` dual ramp rates; cold-start includes a slow ramp + active load + lower/upper `I_DD`; programmable thresholds use non-overlapping windows; overload checks sweep the foldback curve; output passivity (`Re(Z_out) > 0`) covers unloaded + full-load up to `50–100 MHz`.
- [ ] Zero bare `min()`/`max()` calls on measured floats (`NaN` always fails), and all transient averages use contiguous-segment trapezoidal time integration (never `np.mean` or cross-gap `trapz`).
- [ ] `starter/signoff/` is byte-identical to `tests/`; public `starter/testbench/` matches rendered hidden benches at TT / 27 °C.
- [ ] `reward.json` is flat numeric; `tests/test.sh` starts with the uniform 3300 s `grading-budget` prologue.
- [ ] `task.toml` parses cleanly (`7200s / 3600s`, 4 taxonomy metadata keys); `instruction.md` is concise, title-free English.
- [ ] Zero `__pycache__`, `.pyc`, or temporary artifacts inside the task directory.
