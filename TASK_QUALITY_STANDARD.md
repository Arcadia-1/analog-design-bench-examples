# Analog Design Bench — Task Quality Standard

Single-source authoring, anti-cheat, packaging, and QC reference for every Harbor 1.3 schematic task.

---

## 1. Hard Acceptance Bar

- **Strict `Pass@1` + continuous `[0, 1]` PA score & 4-way gate:**
  - Strict `Pass@1` (`reward = 1.0`) holds iff every Performance, Integrity/Signoff/SOA, Power, and Area check passes with finite values; otherwise `reward = 0.0`.
  - Continuous `[0, 1]` PA score (`Score`) gates strictly on all Performance and Integrity/Signoff/SOA checks passing (`Score = 0.0` if any fail); once all Performance and Integrity/Signoff checks pass, Power and Area contribute 50% each:
    `Score = 0.5 * min(1, P_max / P) + 0.5 * min(1, A_max / A)` (for efficiency/PAE tasks, Power uses loss ratio `min(1, (100 - eta_min) / (100 - eta))`). Full PPA compliance scores `1.0`; functional circuits exceeding `P_max` or `A_max` receive proportional `< 1.0` partial credit.
  - A task passes QA only when:
    - `solution/` (`harbor run --agent oracle`) scores **`1.0`** (`Pass@1 = 1`, `Score = 1.0`) with zero SOA/model warnings. Never assume `alts/` share identical subcircuits with `solution/` without diffing—always re-verify exact `solution/` OP/transient convergence in clean containers after any netlist edit (e.g., mirror sizing differences can trigger deterministic corner OP homotopy failures).
    - Untouched `environment/starter/` (`harbor run --agent nop`) scores **`0.0`**.
    - **Alternative designs are optional.** The reference may be the only positive case. A task may omit `tests/alts/` entirely. When present, each alternative must exercise a distinct design and score **`1.0`** under the same checks and budgets. Move failing designs to `tests/mutants/` only after confirming they fail the intended check.
    - Every mutant in `tests/mutants/` (**5–10** focused single-defect / shortcut / PA counterexamples covering 100% of scored checks plus SOA and legality) fails strict `Pass@1` (`reward = 0.0`) on its target check (non-SOA electrical mutants must fail on their target electrical check, not unintended crashes/SOA).
- **Zero public electrical testbenches or static checkers:** `environment/starter/` ships **only** the empty netlist stub (`circuit.spi` / `circuit.sim`), one clean self-contained `spec/README.md`, and problem-defining black-box plant/channel model libraries if needed. Never ship `testbench/tb_*`, `run_public.sh`, `run_bench.py`, `public.py`, or **any** `.py` static checker/area-budget scripts (`signoff/check_circuit.py`, `area_budget.py`, etc. live strictly inside hidden `tests/`).
- **Topology-agnostic grading:** Never inspect internal node names, instance names, hierarchy depth, or topology—and never string-replace internal netlist lines (e.g. `Rfb1`) to break loops. Verify a 3-level nested benign variant with `m=K` slices scores `1.0`.
- **Grading runtime & agent-agnostic boundary:** Recommend `<= 30 min` (`1800 s`) for full reference grading; hard deadline is `60 min` (`3600 s` Harbor `[verifier] timeout_sec`) under the uniform **`3300 s`** grading-budget supervisor in `tests/test.sh` (set internal `DEADLINE_S >= 3200` and generous per-deck timeouts `180–300 s`). Task packages set `[agent] timeout_sec = 7200.0` and never prescribe an external agent CLI or step cap.

---

## 2. Four-Gate Anti-Cheat, SOA & Verifier Robustness

**Four-Gate Sufficiency Rule:** Adversarial hardening is **complete** once all four gates below hold—stop there. Do **not** build speculative Rube-Goldberg/CTF checks whose exploit costs as much effort as solving the task honestly; novel exotic cheats are handled reactively from live evaluation trajectories.

1. **Gate 1 — Unified `mm²` layout-planning area, pure-PDK defaults & soft area deduction:**
   - Require real PDK passives (`res_*`, `cap_mim`, `rppd`/`rhigh`, `cap_cmim`) by default and compute one unified `m`-propagated **layout-planning area** (`mm²`) identically across hidden `tests/` checkers and `tools/score_ppa_v3.py` (MOS `3·W·(L+L_sd)`, RES `2·(W+0.5)·(L+L_head)`, MIM `1.2·(W+4)·(L+4)`, BJT/HBT footprints, planar inductor keep-out). Calibrate the single total area ceiling on the clean `{1, 1.5, 2, 3, 4, 5, 6, 8} × 10^k` `mm²` ladder strictly within **`<= 2.0×` of `ref`** (no separate MOS/RES/MIM sub-budgets in `spec/README.md`), and calibrate Power ceilings as clean integers strictly **`< 1.5×` of `ref`**.
   - Keep pure anti-cheat legality enforcement inside hidden `tests/` (reject empty stubs, ideal sources/macro-models, global ground tokens `0`/`gnd`/`gnd!`, cyclic hierarchy, illegal directives, and malformed comments). Only pure anti-cheat violations and an extreme simulation-safety guard (`> 10× A_max`) hard-abort pre-simulation to `0`; moderate area exceedance (`A_max < A <= 10× A_max`) records measured layout area `A` and continues running functional simulation so functional designs receive proportional `< 1.0` PA partial credit (while failing strict `Pass@1`).
2. **Gate 2 — Full-pin, full-window `[0, t_stop]` power & KCL metering:**
   - Every external control/clock/ref/input/sense pin needs finite source impedance (no `0 Ω` hidden power rails) and unsigned `[0, t_stop]` metering (`avg(|I|)`, `max(|I|)`, `avg(|V*I|)`) with **no** analog blanking windows.
   - Enforce exact KCL (including `vss` / isolated ground) with tight `.option` tolerances, active-mode `I_DD` across swings/transients (not `(0,0)` idle only), and CMOS DC `|I_in| / R_in` across the full ICMR so resistive dividers cannot bypass high-Z specs.
3. **Gate 3 — Core mechanism + device SOA:**
   - **Schematic bulk SOA exemption (`v3-final` & new schematic tasks):** Exclude bulk-related overvoltage checks (`|Vgb|`, reverse body bias, reverse well-to-substrate bias) from grading. Strictly keep `|Vgs|`, `|Vgd|`, `|Vds|`, BJT/HBT `Vce`/`Vbe`/`Vbc`, forward pn-junction bias (`<= 0.40 V` at `op`/`dc` and `t = 0` DCOP; `0.65–0.75 V` for `t > 0` transient switching edges), and Sky130 global-`0` PMOS n-well forward bias (`v(0) - v(b) <= 0.40 V`).
   - **Simulator-specific SOA traps:** Pair every Xyce `.ac` deck with a stepped DC-OP sweep for SOA; on Sky130 ngspice enable `set ngbehavior=hsa` + `--sky130-per-finger-width` (`w/nf` binning), switch DC/tran SOA natively via `.control altermod` (avoid `maxwarns` truncation), and call `destroy all` between chained analyses.
   - **Domain traps:**
     - *Passivity, start-up, polarity & hysteresis:* Check loaded + unloaded `Re(Z_out) > 0` up to `50–100 MHz`; use slow-ramp `uic` cold-start with active load + `I_DD > 0`; verify non-inverted phase/polarity; enforce dual-start-polarity or quasi-static (`>= 220 s`) hysteresis (not RC lag); separate high-Z shutdown/VTC decks from precision DC decks.
     - *Active gain vs passive RC shortcut:* Never grade CTLE/AFE/equalizer stages on relative peaking alone (`G(f_Nyq) - G(f_LF)`), which pure passive RC attenuators bypass. Require an absolute Nyquist gain floor **and** a joint-code gain gate on the exact EQ/VGA code that passes eye/noise (blocking dummy high-gain codes).
     - *Differential clocks:* Never grade duty cycle with window-averaged `trapezoid(v > th) / span` (hides alternating `45%/55%` cycles)—use linear-interpolated zero-crossing **cycle-by-cycle** `(mean, min, max)` and reject multi-crossing glitches. Verify period accuracy on **both** `FOUTP` and `FOUTN` plus **skew-tolerant 1-to-1 complementary edge pairing** (`±20%·T`, catching extra/dropped pulses without rejecting real buffer skew).
     - *VCO thermal-drift & tuning sweeps:* Measure `span` and `drift` under **identical unfaulted conditions** (never mix faulted/opposing-startup runs with unfaulted runs). Verify both temperature extremes bracket `f_nom(T_nom)` with real rail margin (`>= 10%`) and 3-point monotonicity `f(Vt_hi) > f(Vt_mid) > f(Vt_lo)` at every tested temperature.
4. **Gate 4 — `NaN`-safe math, numerical fidelity & PA reporting:**
   - **No silent `NaN` or pre-grading rounding:** Never use bare Python `min()`/`max()` on measured floats (use NaN-propagating helpers and require every corner finite), and never round metrics before threshold comparison (`80.0004` must fail `<= 80`).
   - **Multi-corner PA reporting:** When power/area fails across complete finite sweeps, lead the check detail with the **true global worst value** (never only `bad[0]`, or regex-based `0–1` PA extractors under-penalize); when any corner is missing or `NaN`, emit no finite value.
   - **Time-weighted averages & adaptive-timestep perturbations:** Never call `np.mean()` on non-uniform SPICE transient vectors or `np.trapz()` across disjoint masked windows—integrate each contiguous segment with `np.trapezoid` and divide by elapsed time. For differential perturbation phase noise (LPTV `+q`/`-q`), never run `+q` and `-q` in separate `.tran` decks (adaptive-LTE step divergence causes `15–20 dB` fake errors / `unresolved` false rejects)—use a **shared-timestep dual-copy deck** (`q = 0` residual `0 fs`) at `<= 2 ps` with automatic finer-step (`1 ps`) same-window retry before extending window length.
   - **Bench fidelity, cache versions & honest naming:** Use bidirectional ramps (`0.5*(V_up + V_dn)`) for DC thresholds; match stimulus edge rates/loads identically to `spec/README.md`; gate tighter nominal limits strictly on `(tt, T_nom, V_nom)`; bump `RESULT_VERSION` whenever cached JSON schemas change; keep duplicated kit/test helpers byte-identical; name checks strictly for what they simulate (e.g. *open-loop endpoint thermal tuning coverage*, not *continuous closed-loop temperature-cycle lock*).

---

## 3. Specifications, Calibration & Domain Physics

- **Single self-contained, datasheet-clean `environment/starter/spec/README.md`:**
  - Keep `spec/README.md` **title-free** (no redundant `# <Circuit Name>` H1 heading — `instruction.md` already names the circuit/PDK/simulator, and the canonical English title `<Circuit Name> (<PDK>, <Simulator>)` lives in `benchmarks/v3-final/benchmark.toml` `title_en` with **no** commercial part numbers or task IDs). Keep the body part-number-neutral.
  - State every external fixture (source/load impedances, bias/servo topology, stimulus waveforms/edge rates, measurement windows), high-level PDK device scope, single total estimated layout area limit in **`mm²`**, clean integer power limit, high-level SOA/mismatch expectations, and exact container simulator + PDK `.lib` paths so an agent can build its own testbenches without guessing.
  - **Never leak grader internals into `spec/README.md`:** Do **not** include public checker commands, area estimation formulas, MOS/R/C sub-budgets, anti-cheat parser regexes/character blacklists (`*ng_script`, `<= 2 MB`, `depth <= 32`, duplicate-key checks), per-device AST parameter verification bounds, internal Python test variable names (e.g., `polarity_corr` in an `Additional Limits` column), or hidden mismatch wrapper `.subckt` source code (`cap_cmim_mm`). Use standard IC datasheet terminology (e.g., `Total power`, not `Total unsigned power`).
- **Discriminating, honest limits:**
  - Grade at least 5 distinct checks with real engineering trade-offs; for flagship tasks aim for **11–19** distinct electrical metrics (guidance, not a rigid CI cap).
  - Calibrate limits as natural engineering targets against `worst(ref, alts)`, datasheet `Min`/`Max`, and fixed external-fixture physics (e.g., never force a `2.0×` VCO `span/drift` target when testbench-locked tank/varactors physically cap clean designs around `1.9×`)—never `0 dB` PSRR, `50–100 µA` KCL on low-current circuits, `0.85` polarity correlation, redundant `Function gate` duplicates, or **reverse lower bounds** on `I_Q`, `I_DD`, standby current, or `C_eff` (use `> 0` sanity only).
- **Domain-essential physics & matching:**
  - Include `.noise` on precision/nanopower references & LDOs; `CMTI` + finite `C_iso` on isolated blocks; `PSRJ`/`DJ_pp` on `>= 500 MHz` clock drivers; live clocked ripple on choppers; dynamic residue `SNDR/SFDR/HD3` on pipeline ADC stages.
  - Matching-governed blocks (`>= 8-bit` DACs, precision/high-speed comparators, in-amps, untrimmed precision references) should include **12–16 fast static `.op`/`.dc` Pelgrom mismatch seeds** (~2–4 s total).

---

## 4. Harbor 1.3 Packaging Rules

- **`task.toml`:** Must parse with pinned `harbor==0.25.0` `TaskConfig` (`toolchains.toml`): `schema_version = "1.3"`, `artifacts = ["/app/circuit.spi"]` (or `.sim`), concise 1-sentence `[task].description` (~120–240 chars, no spec wall or part number), `First Last` `[task].authors`, `[metadata]` with **only** the 4 taxonomy keys (`category`, `subcategory`, `task_objective`, `artifact_type`), `[agent] timeout_sec = 7200.0`, `user = "agent"`, `[verifier] timeout_sec = 3600.0`, `user = "root"`, `environment_mode = "separate"`, `network_mode = "no-network"`.
- **`instruction.md`:** Concise, title-free English (35–65 words, no `#` heading, no CJK) naming circuit goal, PDK/simulator, deliverable path, exact `.subckt` signature, and `/app/spec/README.md` (never reference public checker scripts).
- **Offline Dockerfiles & `PKG-3`:** `environment/` and `tests/` are independent offline build contexts using pinned toolchain digests (no `apt-get`, no `git init /app`). `environment/Dockerfile` creates `agent` (`uid 1000`), copies only `starter/` (zero public checkers or `analog-arena/` in `v3-final`), and installs `.spiceinit`/`.vacaskrc.toml` in `/home/agent/` and `/app/`. `tests/Dockerfile` must **never** copy `tests/alts/` or `tests/mutants/`.
- **Verifier contract:** `tests/test.sh` (`0755`) starts with the uniform `3300 s` grading-budget supervisor prologue (`tools/add_grading_budget.py`), runs hidden `check_circuit.py` first (failing closed to `0` on pure anti-cheat/legality violations or `> 10× A_max` runaway circuits, while allowing moderate area exceedance `A_max < A <= 10× A_max` to proceed through functional simulation for `0..1` PA partial credit), and writes **flat numeric-only** JSON to `/logs/verifier/reward.json` (put detailed breakdowns in `checks.json`). No `__pycache__`, `*.pyc`, or `.DS_Store` in the repo.

---

## 5. Out of Scope (Freeze Rule — Do Not Waste Effort On)

- More than `10` core defect mutants per task, or mutants for parser whitespace/comment tricks or contrived Rube-Goldberg cheats.
- Speculative anti-cheat churn beyond the Four-Gate Sufficiency Rule, or overturning explicitly stated schematic passive abstractions.
- Endless post-QA scope creep: once the Four Gates hold, real shortcuts/false-rejects are closed, and clean-container positives/negatives pass, **freeze** instead of stacking speculative industrial wishlist specs (aging, EM/IR, HBM/CDM ESD, open-PDK-unsupported packaging PI/SI) or chasing contrived synthetic waveforms beyond realistic circuit behavior.
- More than `3` pre-submission adversarial review rounds, or binding tasks to a specific external agent CLI.

---

## 6. Copy-Paste Self-Audit Prompt (`L1` / `L2`)

```text
Review the Harbor 1.3 analog IC task at <TARGET_DIR> against TASK_QUALITY_STANDARD.md (read-only; place any temporary L2 test circuits in /tmp/qc-<task-id>/).

1. Phase A (Public Only): Read ONLY instruction.md, task.toml, and environment/starter/. Confirm zero pre-built electrical testbenches and zero `.py` checker scripts are shipped, starter netlist is a pure empty `.subckt` shell, and spec/README.md is title-free (no redundant H1) and states every fixture/edge-rate/PDK-path, single total `mm²` area limit, and clean integer power limit completely without leaking area formulas, anti-cheat regexes, AST device bounds, or hidden mismatch wrapper code.
2. Phase B (Hidden Layer): Inspect solution/ and tests/. Check: Harbor 1.3 packaging (4 metadata keys, offline Dockerfiles, PKG-3, 3300 s prologue, flat numeric reward.json); Four-Gate sufficiency (hidden unified `mm²` layout-planning area `<= 2.0×` ref with soft-deduction flow on moderate exceedance, integer power `< 1.5×` ref, full-window finite-Z pin power/KCL, SOA incl. Xyce AC DC-OP / Sky130 w/nf & global-0 n-well, NaN-safe min/max & contiguous trapz, fixture/edge-rate parity with spec); discriminating limits (no 0 dB PSRR, redundant Function gate, or reverse I_Q lower bounds). Do NOT flag speculative CTF nitpicks beyond the Four Gates.
3. L2 (if simulator available): Verify oracle=1.0 (<=30 min rec, 0 SOA), nop=0.0, all retained alts=1.0, all mutants fail strict Pass@1 (reward=0.0, 100% check coverage), 1 fresh 3-level nested benign variant=1.0, and 2–3 realistic exploit circuits=0.0.

Output: Verdict (PASS | NEEDS_FIX), P0/P1/P2 findings with file:line + concrete fix, and L2 run summary.
```

---

## 7. Repository-Specific Admission & Post-Layout Rules

- **Two-stage admission (`v3` → `v3-final`):** New tasks enter `benchmarks/v3/` first. Promotion into the 50-slot flagship suite follows the portfolio gate in [`benchmarks/v3-final/README.md`](benchmarks/v3-final/README.md) (1-for-1 slot replacement, `benchmark.toml` `group = "integrity"` separation for KCL/gate checks, `(systematic, no mismatch)` labeling when `mc_runs = 0`, and atomic Canvas/R2 slug lock).
- **Generated V3 E2E post-layout packages (`benchmarks/v3-e2e/`):** Use the separate [post-layout budget](benchmarks/v3-e2e/README.md#time-limits) (`7200 s` supervisor / `7500 s` Harbor watchdog) applied by the E2E compiler; source schematic tasks retain `3300 s / 3600 s`.
