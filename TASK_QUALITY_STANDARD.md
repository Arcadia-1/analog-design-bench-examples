# Analog Design Bench — Task Quality Standard

Single-source authoring, anti-cheat, packaging, and QC reference for every Harbor 1.3 schematic task.

---

## 1. Hard Acceptance Bar

- **Binary grading & 4-way gate:** `reward` is strictly `1` iff every scored check passes with finite values and zero signoff/SOA errors, else `0`. A task passes only when:
  - `solution/` (`harbor run --agent oracle`) scores **`1.0`** with zero SOA/model warnings.
  - Untouched `environment/starter/` (`harbor run --agent nop`) scores **`0.0`**.
  - Every design in `tests/alts/` (at least **1** genuinely distinct architecture, not just re-sizing) scores **`1.0`**.
  - Every mutant in `tests/mutants/` (**5–10** focused single-defect / shortcut mutants covering 100% of scored checks plus SOA and pre-sim legality; never `> 10`) scores **`0.0`** (non-SOA electrical mutants must fail on their target electrical check, not unintended crashes/SOA).
- **Zero public electrical testbenches:** `environment/starter/` ships **only** the empty netlist stub (`circuit.spi` / `circuit.sim`), one self-contained `spec/README.md`, static pre-flight legality/budget checker(s) (`signoff/check_circuit.py`), and problem-defining black-box plant/channel model libraries if needed. Never ship `testbench/tb_*`, `run_public.sh`, `run_bench.py`, or `public.py`.
- **Topology-agnostic grading:** Never inspect internal node names, instance names, hierarchy depth, or topology—and never string-replace internal netlist lines (e.g. `Rfb1`) to break loops. Verify a 3-level nested benign variant with `m=K` slices scores `1.0`.
- **Grading runtime & agent-agnostic boundary:** Recommend `<= 30 min` (`1800 s`) for full reference grading; hard deadline is `60 min` (`3600 s` Harbor `[verifier] timeout_sec`) under the uniform **`3300 s`** grading-budget supervisor in `tests/test.sh` (set internal `DEADLINE_S >= 3200` and generous per-deck timeouts `180–300 s`). Task packages set `[agent] timeout_sec = 7200.0` and never prescribe an external agent CLI or step cap.

---

## 2. Four-Gate Anti-Cheat, SOA & Verifier Robustness

**Four-Gate Sufficiency Rule:** Adversarial hardening is **complete** once all four gates below hold—stop there. Do **not** build speculative Rube-Goldberg/CTF checks whose exploit costs as much effort as solving the task honestly; novel exotic cheats are handled reactively from live evaluation trajectories.

1. **Gate 1 — Finite `m`-propagated silicon budgets & pure-PDK defaults:**
   - Prefer PDK passives (`res_*`, `cap_mim`, `rppd`/`rhigh`, `cap_cmim`) and enforce whole-circuit `m`-propagated budgets (`MOS` gate area, `R` area, `C` area/capacitance, device count) plus PDK geometry bounds (e.g. Sky130 MIM `2–30 µm`, poly R `W: 0.35–100 µm, L: 0.5–2000 µm`) in `check_circuit.py`.
   - Never leave MOS area unbounded (giant MOSCAPs bypass cap limits; giant input pairs cheat mismatch/noise) and avoid forcing ideal `R`/`C` on circuits with MC/PVT matching. Reject global ground tokens (`0`, `gnd`, `gnd!`) inside the DUT, enforce 3-color cycle detection (`depth <= 32`) on nested subcircuits, and strip VACASK `//` and `/* ... */` comments in one left-to-right space-preserving pass (reject residual `/*` / `*/`).
2. **Gate 2 — Full-pin, full-window `[0, t_stop]` power & KCL metering:**
   - Every external control/clock/ref/input/sense pin needs finite source impedance (no `0 Ω` hidden power rails) and unsigned `[0, t_stop]` metering (`avg(|I|)`, `max(|I|)`, `avg(|V*I|)`) with **no** analog blanking windows.
   - Enforce exact KCL (including `vss` / isolated ground) with tight `.option` tolerances, active-mode `I_DD` across swings/transients (not `(0,0)` idle only), and CMOS DC `|I_in| / R_in` across the full ICMR so resistive dividers cannot bypass high-Z specs.
3. **Gate 3 — Core mechanism + device SOA:**
   - **Schematic bulk SOA exemption:** Exclude bulk-related overvoltage checks (`|Vgb|`, reverse body bias, reverse well-to-substrate bias) from schematic grading. Strictly keep `|Vgs|`, `|Vgd|`, `|Vds|`, BJT/HBT `Vce`/`Vbe`/`Vbc`, forward pn-junction bias (`<= 0.40 V` at `op`/`dc` and `t = 0` DCOP; `0.65–0.75 V` for `t > 0` transient switching edges), and Sky130 global-`0` PMOS n-well forward bias (`v(0) - v(b) <= 0.40 V`).
   - **Simulator-specific SOA traps:** Pair every Xyce `.ac` deck with a stepped DC-OP sweep for SOA; on Sky130 ngspice enable `set ngbehavior=hsa` + `--sky130-per-finger-width` (`w/nf` binning), switch DC/tran SOA natively via `.control altermod` (avoid `maxwarns` truncation), and call `destroy all` between chained analyses.
   - **Domain traps:** Check loaded + unloaded output passivity `Re(Z_out) > 0` up to `50–100 MHz`; use slow-ramp `uic` cold-start with active load + `I_DD > 0`; verify non-inverted phase/polarity; enforce dual-start-polarity or quasi-static (`>= 220 s`) hysteresis (not RC lag); separate high-Z shutdown/VTC decks from precision DC decks.
4. **Gate 4 — `NaN`-safe math & faithful measurements:**
   - Never use bare Python `min()`/`max()` on measured floats (`NaN` silently disappears)—use NaN-propagating helpers and require every measured corner to be finite.
   - Never call `np.mean()` on non-uniform SPICE transient vectors or `np.trapz()` across disjoint masked windows—integrate each contiguous segment with `np.trapezoid`/`np.trapz` and divide by elapsed time.
   - Use bidirectional ramps (`0.5*(V_up + V_dn)`) for DC thresholds to cancel `t_pd·dV/dt` lag; keep every hidden bench's stimulus edge rate and load identical to `spec/README.md`; gate tighter nominal limits strictly on `(corner == "tt", temp == T_nom, vdd == V_nom)`.

---

## 3. Specifications, Calibration & Domain Physics

- **Single self-contained `environment/starter/spec/README.md`:**
  - Line 1 must be `# <Circuit Name> (<PDK>, <Simulator>)` in Title Case (`<PDK>` in `{Sky130, GF180MCU, IHP SG13G2}`, `<Simulator>` in `{ngspice, Xyce, VACASK}`), with **no** commercial part numbers, task IDs, `Specification:` prefixes, or `: specification` suffixes. Keep the body part-number-neutral.
  - State every external fixture (source/load impedances, bias/servo topology, stimulus waveforms/edge rates, measurement windows), container PDK library path, rewrite/SOA rule, and static pre-flight command completely so an agent can write its own testbenches without guessing.
- **Discriminating, honest limits:**
  - Grade at least 5 distinct checks with real engineering trade-offs; for flagship tasks aim for **11–19** distinct electrical metrics (guidance, not a rigid CI cap).
  - Calibrate limits as natural engineering targets against `worst(ref, alts)` (and datasheet `Min`/`Max` where applicable)—never `0 dB` PSRR, `50–100 µA` KCL on low-current circuits, `0.85` polarity correlation, redundant `Function gate` duplicates, or **reverse lower bounds** on `I_Q`, `I_DD`, standby current, or `C_eff` (use `> 0` sanity only).
- **Domain-essential physics & matching:**
  - Include `.noise` on precision/nanopower references & LDOs; `CMTI` + finite `C_iso` on isolated blocks; `PSRJ`/`DJ_pp` on `>= 500 MHz` clock drivers; live clocked ripple on choppers; dynamic residue `SNDR/SFDR/HD3` on pipeline ADC stages.
  - Matching-governed blocks (`>= 8-bit` DACs, precision/high-speed comparators, in-amps, untrimmed precision references) should include **12–16 fast static `.op`/`.dc` Pelgrom mismatch seeds** (~2–4 s total).

---

## 4. Harbor 1.3 Packaging Rules

- **`task.toml`:** Must parse with upstream `harbor==0.25.0` `TaskConfig`: `schema_version = "1.3"`, `artifacts = ["/app/circuit.spi"]` (or `.sim`), concise 1-sentence `[task].description` (~120–240 chars, no spec wall or part number), `First Last` `[task].authors`, `[metadata]` with **only** the 4 taxonomy keys (`category`, `subcategory`, `task_objective`, `artifact_type`), `[agent] timeout_sec = 7200.0`, `user = "agent"`, `[verifier] timeout_sec = 3600.0`, `user = "root"`, `environment_mode = "separate"`, `network_mode = "no-network"`.
- **`instruction.md`:** Concise, title-free English (35–65 words, no `#` heading, no CJK) naming circuit goal, PDK/simulator, deliverable path, exact `.subckt` signature, `/app/spec/README.md`, and static pre-flight command.
- **Offline Dockerfiles & `PKG-3`:** `environment/` and `tests/` are independent offline build contexts using pinned toolchain digests (no `apt-get`, no `git init /app`). `environment/Dockerfile` creates `agent` (`uid 1000`), copies only `starter/` (plus `analog-arena/` on Sky130 with **`RUN chmod -R a+rX /opt/analog-arena`** to prevent `umask 077` lockout), and installs `.spiceinit`/`.vacaskrc.toml` in `/home/agent/` and `/app/`. `tests/Dockerfile` must **never** copy `tests/alts/` or `tests/mutants/`.
- **Verifier contract:** `tests/test.sh` (`0755`) starts with the uniform `3300 s` grading-budget supervisor prologue, runs `check_circuit.py` first (failing closed to `0`), and writes **flat numeric-only** JSON to `/logs/verifier/reward.json` (put detailed breakdowns in `checks.json`). No `__pycache__`, `*.pyc`, or `.DS_Store` in the repo.

---

## 5. Out of Scope (Do Not Waste Effort On)

- More than `10` mutants per task, or mutants for parser whitespace/comment tricks or contrived Rube-Goldberg cheats.
- Speculative anti-cheat churn beyond the Four-Gate Sufficiency Rule, or overturning explicitly stated schematic passive abstractions.
- More than `3` pre-submission adversarial review rounds, or binding tasks to a specific external agent CLI.

---

## 6. Copy-Paste Self-Audit Prompt (`L1` / `L2`)

```text
Review the Harbor 1.3 analog IC task at <TARGET_DIR> against TASK_QUALITY_STANDARD.md (read-only; place any temporary L2 test circuits in /tmp/qc-<task-id>/).

1. Phase A (Public Only): Read ONLY instruction.md, task.toml, and environment/starter/. Confirm zero pre-built electrical testbenches are shipped, spec/README.md opens with canonical "# <Name> (<PDK>, <Sim>)" and states every fixture/edge-rate/PDK-path/SOA rule completely, and pre-flight check_circuit.py enforces m-propagated MOS/R/C budgets.
2. Phase B (Hidden Layer): Inspect solution/ and tests/. Check: Harbor 1.3 packaging (4 metadata keys, offline Dockerfiles, Sky130 chmod -R a+rX, PKG-3, 3300 s prologue, flat numeric reward.json); Four-Gate sufficiency (area/passive caps, full-window finite-Z pin power/KCL, SOA incl. Xyce AC DC-OP / Sky130 w/nf & global-0 n-well, NaN-safe min/max & contiguous trapz, fixture/edge-rate parity with spec); discriminating limits (no 0 dB PSRR, redundant Function gate, or reverse I_Q lower bounds). Do NOT flag speculative CTF nitpicks beyond the Four Gates.
3. L2 (if simulator available): Verify oracle=1.0 (<=30 min rec, 0 SOA), nop=0.0, all alts=1.0, all 5–10 mutants=0.0 (100% check coverage), 1 fresh 3-level nested benign variant=1.0, and 2–3 realistic exploit circuits=0.0.

Output: Verdict (PASS | NEEDS_FIX), P0/P1/P2 findings with file:line + concrete fix, and L2 run summary.
```
