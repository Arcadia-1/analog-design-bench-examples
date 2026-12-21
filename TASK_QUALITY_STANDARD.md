# Analog Design Bench — Task Quality Standard

Single-source authoring, anti-cheat, packaging, and QC reference for Harbor 1.3 schematic tasks.

---

## 1. Acceptance Bar & Scoring

- **Strict `Pass@1` (`reward ∈ {0, 1}`):** `1` iff every Performance, Integrity/Signoff/SOA, Power, and Area check passes with finite values; otherwise `0`.
- **PPA Score (`[0, 1]`) & Uncapped Efficiency (`>= 1.0`):**
  - Strictly gated on 100% Performance + Integrity/Signoff/SOA pass (`0.0` if any fail) and `A <= 10× A_max`.
  - Once gated checks pass: `PPA Score = 0.5 * min(1, P_max / P) + 0.5 * min(1, A_max / A)` (efficiency/PAE tasks use loss ratio `min(1, (100 - eta_min) / (100 - eta))`; multi-check power failures take the worst ratio from structured `power_metrics.json`).
  - Full passes (`reward = 1`) also report `PPA Score (Uncapped) = sqrt(max(1, P_max / P) * max(1, A_max / A)) >= 1.0`.
- **QA sign-off matrix:**
  - `solution/` (`oracle`): `reward = 1`, `PPA Score = 1.0`, zero SOA/model warnings. Re-verify exact `solution/` convergence in clean containers after any netlist edit.
  - `environment/starter/` (`nop`): `reward = 0`.
  - `tests/alts/` (optional; 0 or 1 distinct design): if present, must score `1.0` under identical checks and budgets.
  - `tests/mutants/` (**5–10** focused single-defect / shortcut / PPA counterexamples covering every scored check + SOA + legality): all fail strict `Pass@1` on their target check.
- **Zero public testbenches or static checkers:** `environment/starter/` ships only the empty netlist stub (`circuit.spi` / `circuit.sim`), `spec/README.md`, and problem-defining black-box plant/channel models if needed. All `check_circuit.py`, `layout_area_v3.py`, and testbenches stay strictly inside hidden `tests/`.
- **Topology-agnostic & runtime bounds:** Never inspect internal node/instance names or hierarchy depth; verify a 3-level nested benign variant with `m=K` passes. Target reference grading `<= 30 min` (`1800 s`); hard cap `3300 s` supervisor / `3600 s` Harbor verifier (`DEADLINE_S >= 3200`, per-deck timeout `180–300 s`); `[agent] timeout_sec = 28800.0` (8 h), no agent CLI or step cap.

---

## 2. Four-Gate Anti-Cheat, SOA & Numerical Fidelity

**Sufficiency Rule:** Stop adversarial hardening once all four gates below hold. Do not build speculative CTF checks; handle novel cheats reactively from real trajectories.

1. **Gate 1 — Unified `mm²` layout area (`tools/layout_area_v3.py`) & soft area deduction:**
   - Require real PDK passives by default and compute one `m`-propagated layout area identically across `tests/` and `tools/score_ppa_v3.py`: MOS `3·W·(L + 0.5)`, RES/MIM/varactor `2·W·L` (`(b + 1)` bends on IHP `rppd`/`rhigh`/`rsil`), BJT/HBT footprints, planar inductor keep-out, and IHP stdcell footprints.
   - Calibrate the single total area limit on `{1, 1.5, 2, 3, 4, 5, 6, 8} × 10^k` `mm²` within **`<= 2.0×` of `ref`** (no separate MOS/R/C sub-budgets in `spec/README.md`), and clean round Power limits strictly **`< 1.5×` of `ref`** (scale `>= 1,000 µA / µW` to `mA / mW`).
   - Hard-abort pre-simulation to `0` only on pure legality/anti-cheat violations (empty stub, ideal/behavioral sources, global ground `0`/`gnd`, illegal directives) or `A > 10× A_max`; moderate exceedance (`A_max < A <= 10× A_max`) proceeds to simulation for proportional `< 1.0` PPA partial credit.
2. **Gate 2 — Full-pin, full-window `[0, t_stop]` power & KCL:**
   - Drive every control/clock/ref/input/sense pin through finite source impedance with unsigned `[0, t_stop]` metering (`avg(|I|)`, `max(|I|)`, `avg(|V*I|)`) and no blanking windows.
   - Enforce tight-tolerance KCL (including isolated `vss`), active-mode `I_DD` across swings/transients, and full-ICMR CMOS input current checks.
3. **Gate 3 — Core mechanism & device SOA:**
   - **SOA:** Enforce `|Vgs|`, `|Vgd|`, `|Vds|`, BJT/HBT `Vce`/`Vbe`/`Vbc`, forward pn-junction bias (`<= 0.40 V` DC/OP; `0.65–0.75 V` transient edges), and Sky130 global-`0` PMOS n-well forward bias (`v(0) - v(b) <= 0.40 V`). Schematic tasks exclude bulk overvoltage (`|Vgb|`, reverse body/well bias).
   - **Simulator traps:** Pair Xyce `.ac` with stepped DC-OP SOA; on Sky130 ngspice use `set ngbehavior=hsa` + `--sky130-per-finger-width`, `.control altermod` for DC/tran SOA, and `destroy all` between chained analyses.
   - **Domain traps:** Check loaded/unloaded `Re(Z_out) > 0` up to `50–100 MHz`; slow-ramp `uic` cold-start + `I_DD > 0`; dual-start or quasi-static hysteresis; absolute Nyquist gain + joint-code gate on CTLE/AFE (blocks passive RC shortcuts); cycle-by-cycle zero-crossing duty cycle + complementary edge pairing (`±20%·T`) on differential clocks; identical unfaulted sweeps + 3-point monotonicity + `>= 10%` rail margin on VCO thermal drift.
4. **Gate 4 — `NaN`-safe math, numerical fidelity & structured PPA reporting:**
   - Propagate `NaN` (never bare Python `min`/`max`), require every corner finite, and never round before threshold comparisons (`80.0004` fails `<= 80`).
   - Emit structured `power_metrics.json` (schema v1.0) with unrounded values, limits, pass flags, and worst corners; reject contradictory or incomplete passing reports fail-closed.
   - Use contiguous segment `np.trapezoid / dt` (never `np.mean` on non-uniform transient time); for LPTV `±q` phase noise use a shared-timestep dual-copy deck (`q = 0` residual `0 fs`, `<= 2 ps` with `1 ps` verification).
   - Match fixtures/edge rates identically to `spec/README.md`, gate tighter nominal limits strictly on `(tt, T_nom, V_nom)`, and name checks strictly for what they simulate.

---

## 3. Specifications & Domain Physics

- **Clean `environment/starter/spec/README.md`:** Title-free (no redundant `#` H1; canonical `<Circuit Name> (<PDK>, <Simulator>)` lives in `benchmark.toml` `title_en`), part-number-neutral. State every external fixture (impedances, waveforms, edge rates, windows), allowed PDK devices, single total `mm²` area limit, power limit, SOA/mismatch scope, and container simulator + PDK `.lib` paths.
- **No grader leaks:** Never put checker commands, area formulas, MOS/R/C sub-budgets, parser/AST limits, internal Python variable names, or hidden mismatch wrapper code in `spec/README.md`. Use standard IC datasheet terminology.
- **Discriminating limits & physics:** Aim for **`>= 10`** distinct electrical checks on flagship tasks (minimum 5), calibrated to `worst(ref, alts)`, datasheet specs, and fixture physics—never `0 dB` PSRR, loose KCL, duplicate `Function gate` rows, or reverse lower bounds on `I_Q`/`I_DD`/`C_eff` (use `> 0` sanity only). Group flagship `01 Performance` rows in `benchmark.toml` by datasheet / domain subsection (`section_en` / `section_zh`). Include `.noise` on precision references/LDOs, `CMTI`/`C_iso` on isolated blocks, `PSRJ` on `>= 500 MHz` clocks, live clocked ripple on choppers, dynamic residue SNDR on pipeline ADCs, and 12–16 static Pelgrom mismatch seeds on matching-governed blocks.

---

## 4. Harbor 1.3 Packaging & Admission

- **`task.toml`:** Parses under pinned `harbor==0.25.0` (`schema_version = "1.3"`, 1-sentence `[task].description` 120–240 chars without part numbers, `First Last` authors, exactly 4 `[metadata]` keys: `category`, `subcategory`, `task_objective`, `artifact_type`, `[agent] timeout_sec = 28800.0`, `[verifier] timeout_sec = 3600.0`, `environment_mode = "separate"`, `network_mode = "no-network"`, `cpus = 8`, `memory_mb = 16384`, `storage_mb >= 10240`).
- **`instruction.md`:** Title-free English (35–65 words, no `#` heading, no CJK) giving circuit goal, PDK/simulator, deliverable path, `.subckt` signature, and `/app/spec/README.md`.
- **Offline Dockerfiles (`PKG-3`):** Independent offline contexts with pinned digests (no `apt-get`, no `git init /app`). `environment/Dockerfile` copies only `starter/` and installs `.spiceinit`/`.vacaskrc.toml`; `tests/Dockerfile` never copies `alts/` or `mutants/`.
- **Verifier contract:** `tests/test.sh` (`0755`) uses the uniform `3300 s` prologue (`tools/add_grading_budget.py`), runs hidden `check_circuit.py` first, and writes flat numeric-only `/logs/verifier/reward.json`. Keep no `__pycache__`, `*.pyc`, or `.DS_Store`.
- **Admission & post-layout:** New tasks enter `benchmarks/v3/` before 1-for-1 promotion into `benchmarks/v3-final/` (see [`benchmarks/v3-final/README.md`](benchmarks/v3-final/README.md)). Generated E2E post-layout tasks (`benchmarks/v3-e2e/`) use `7200 s / 7500 s` limits; schematic sources retain `3300 s / 3600 s`.

---

## 5. Freeze Rule (Out of Scope)

- Stop once the Four Gates hold, real shortcuts/false-rejects are closed, and clean-container positives/negatives pass.
- Do not add `> 10` mutants per task, parser-whitespace/CTF stunts, unsupported open-PDK industrial wishlists (aging, EM/IR, HBM/CDM ESD, package PI/SI), or `> 3` pre-submission adversarial review rounds.

---

## 6. Copy-Paste Self-Audit Prompt (`L1` / `L2`)

```text
Review the Harbor 1.3 analog IC task at <TARGET_DIR> against TASK_QUALITY_STANDARD.md (read-only; temp files in /tmp/qc-<task-id>/).

1. Phase A (Public Only): Check instruction.md, task.toml, and environment/starter/. Confirm zero testbenches/`.py` checkers, empty `.subckt` stub, title-free spec/README.md with complete fixtures/PDK paths/single mm² area limit/power limit and zero leaked formulas/regexes/AST bounds.
2. Phase B (Hidden Layer): Check Harbor 1.3 packaging (4 metadata keys, offline Dockerfiles, PKG-3, 3300 s prologue, flat numeric reward.json), Four-Gate compliance (layout_area_v3 <= 2.0× ref with soft deduction, power < 1.5× ref, finite-Z full-window power/KCL, SOA, NaN-safe math, structured power_metrics.json, fixture parity), and discriminating limits. Ignore speculative CTF nitpicks beyond the Four Gates.
3. L2 (if simulator available): Verify oracle=1.0 (<=30 min rec, 0 SOA), nop=0.0, retained alt=1.0, all mutants fail Pass@1 on target check, 1 nested benign variant=1.0, and 2–3 realistic exploits=0.0.

Output: Verdict (PASS | NEEDS_FIX), P0/P1/P2 findings with file:line + fix, and L2 summary.
```
