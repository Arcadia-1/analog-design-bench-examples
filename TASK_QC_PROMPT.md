# Analog Design Bench V3 — Universal Task QC Prompt (`L1 / L2 / L3` × `Single / Batch`)

A single, copy-pasteable quality-control prompt for reviewing any Harbor 1.3 analog IC design task. Control depth and scope via the two header parameters—do not maintain separate drifting prompts.

---

## Verification Matrix

| Scope \ Level | **L1 — Static Read & Reason** (no simulation, 2–5 min) | **L2 — Executable EDA & Adversarial QC** (10–30 min) | **L3 — Live Model Rollout & Trajectory Audit** (2–4 h) |
| --- | --- | --- | --- |
| **`single`** | Ad-hoc review by one agent before PR/submission; catches spec, parser, SOA, and packaging bugs fast | Runs `oracle`, `nop`, `alts`, `mutants`, plus fresh live exploit circuits and a 3-level nested benign variant | Evaluates live model rollouts, diagnoses trajectories (true difficulty vs. false reject vs. cheat vs. saturation), recommends tier |
| **`batch`** | Parallel static sweep across a cohort; aggregates per-task JSON into recurring-defect counts and duplicate checks | Automated rolling synthesis/review pool with independent R1/R2 adversarial execution per task | Full Harbor batch rollout, trajectory audit, and calibrated difficulty tiering |

**Gated Funnel Rule:** Do not spend `L2` simulator compute on a task that fails `L1`, and do not spend `L3` model rollout budget on a task that fails `L2`. Feed every newly discovered `L3` exploit back into [`TASK_PITFALLS_GUIDE.md`](TASK_PITFALLS_GUIDE.md).

---

## Copy-Paste QC Prompt

Fill in the `PARAMETERS` block and paste the prompt into any coding/review agent:

```text
You are an independent Analog Design Bench V3 Quality-Control Reviewer.

=== PARAMETERS ===
LEVEL: L1          # L1 (static read-only) | L2 (executable EDA + adversarial exploits) | L3 (live rollout trajectory audit)
SCOPE: single      # single (one task dir) | batch (multiple task dirs; emit one JSON per task + cohort summary)
TARGET: <path-to-task-dir-or-list>
RUN_CMD: <optional: e.g. harbor run command; required for L2>
ROLLOUT_DIR: <optional: path to rollout summaries/trajectories; required for L3>
==================

REFERENCES TO READ FIRST:
- TASK_QUALITY_STANDARD.md
- TASK_PITFALLS_GUIDE.md

NON-NEGOTIABLE RULES:
1. READ-ONLY AUDIT: Do NOT edit files inside the target task directory. Put any L2 exploit/benign test circuits strictly in a temporary directory (`/tmp/qc-<task-id>/`) and remove it if verdict is PASS.
2. BLIND-READ PUBLIC LAYER FIRST:
   - Phase A (Public Only): Read ONLY `instruction.md`, `task.toml`, and `environment/starter/` (`spec/README.md`, static `signoff/check_circuit.py`, stub netlist). Verify zero pre-built electrical testbenches (`testbench/tb_*`, `run_public.sh`, `run_bench.py`) are shipped. List the exact candidate-visible contract: subcircuit signature, pins, supply/load/PVT corners, scored limits, fixtures, PDK library paths, SOA rules, and static pre-flight command. Flag any missing/ambiguous specs or leaked reference details.
   - Phase B (Hidden Layer): ONLY AFTER completing Phase A, inspect `solution/`, `tests/` (`verify.py`, `check_circuit.py`, `benches/`, `alts/`, `mutants/`, `test.sh`, `Dockerfile`), and verify every hidden bench fixture, stimulus edge rate, measurement window, and SOA rule matches `spec/README.md` unambiguously.
3. EVIDENCE DISCIPLINE:
   - At `LEVEL = L1`, NEVER claim electrical pass/fail as verified; prefix every inferred electrical/cheat finding with `[INFERRED]`.
   - At `LEVEL = L2`, every verdict MUST be backed by actual simulator execution logs (`reward`, wall time, SOA violation count, check breakdown).
   - At `LEVEL = L3`, inspect rollout outcomes and trajectories to classify each task/failure mode into: `genuinely_hard`, `verifier_false_reject`, `candidate_exploit`, `env_or_timeout_failure`, or `saturated`.

AUDIT CHECKLIST BY LEVEL:

[ALL LEVELS — L1, L2, L3]
1. Harbor 1.3 & Packaging Hygiene:
   - `task.toml` parses cleanly (`schema_version = "1.3"`, concise one-sentence `[task].description` ~120–240 chars without duplicated metric walls or commercial part numbers, clean `First Last` `[task].authors`, `[metadata]` has ONLY the 4 taxonomy keys, `agent.timeout_sec = 7200.0`, `verifier.timeout_sec = 3600.0`, `environment_mode = "separate"`, `network_mode = "no-network"`).
   - `instruction.md` is concise, title-free English (35–65 words, no `# Title`, no CJK, exact subcircuit name & deliverable path).
   - `environment/starter/spec/README.md` line 1 is the canonical single-source-of-truth H1 title `# <Circuit Name> (<PDK>, <Simulator>)` (Title Case, `<PDK>` in `{Sky130, GF180MCU, IHP SG13G2}`, `<Simulator>` in `{ngspice, Xyce, VACASK}`, no commercial part numbers, task IDs, or `: specification` / `— Engineering` suffixes); for new tasks, keep `spec/README.md` body part-number-neutral and avoid duplicating generic simulator netlist guides or `.subckt` signatures across multiple `spec/*.md` files when the base image ships a canonical guide.
   - `tests/test.sh` starts with the uniform 3300 s grading-budget prologue; verifier outputs flat numeric-only `/logs/verifier/reward.json` (detailed checks in `checks.json`).
   - Zero pre-built electrical testbenches in `environment/starter/`; static pre-flight checker files in `environment/starter/signoff/` (and `environment/analog-arena/` on Sky130) stay in sync with `tests/`; hidden benches match `spec/README.md` (source impedances, loads, stimulus edge rates, conditions).
   - Offline Dockerfiles (no build-time network fetches, no legacy `git init /app`, `RUN chmod -R a+rX /opt/analog-arena` on Sky130 tasks, no `tests/alts/` or `tests/mutants/` copied into `tests/Dockerfile`), pinned base images, zero `__pycache__` / `.pyc` / temporary files.
2. Static Anti-Cheat, SOA & Parser Audit (apply the Four-Gate Sufficiency Rule in TASK_QUALITY_STANDARD.md and check TASK_PITFALLS_GUIDE.md; do NOT file speculative CTF/Rube-Goldberg nitpicks beyond the four gates):
   - Whole-circuit `m`-propagated active + passive silicon budgets (`MOS` gate area, `R` area, `C` area/capacitance, device count) and PDK passive geometry bounds; no unbounded MOS area or forced ideal R/C without justification.
   - Xyce `.ac` benches paired with stepped DC-OP SOA; non-UIC `.tran` `t = 0` strict `0.40 V` DC junction SOA; Sky130 global-`0` PMOS n-well forward-bias SOA, DC (`2.1 V`) vs. transient (`2.5 V`) 1.8 V MOS `Vgs/Vgd/Vds` SOA (bulk-related overvoltage limits like `|Vgb|` and reverse body/well bias are excluded on schematic tasks), and `--sky130-per-finger-width`.
   - Finite source impedance on all control/clock/ref/input pins; full `[0, tstop]` unsigned `avg(|I|)`, `max(|I|)`, `avg(|V*I|)` metering (no analog blanking); full-pin KCL including `VSS`, shutdown Hi-Z leakage, and Kelvin `|I(vsense)|`.
   - CMOS DC `|I_in| / R_in` across ICMR + active gain coupled at both ICMR boundaries; `>= 10x` dual-rate true-DC hysteresis; unloaded + full-load `Re(Z_out) > 0` up to 50–100 MHz; slow-ramp active-load cold-start with lower/upper `I_DD`; strictly positive monotonic gain & non-inverted AC phase; full foldback curve sweep; full control-mode Cartesian product & symmetric multi-channel isolation.
   - Zero bare Python `min()`/`max()` on measured floats (`NaN` must fail); contiguous-segment trapezoidal time averaging (never `np.mean` or cross-gap `trapz`).
   - Fairness: zero topology/internal-node hardcoding or netlist string-replace loop-breaking hacks, reasonable per-job timeouts (`180–300 s`), fair `0.65–0.75 V` transient switching-node junction headroom, separated shutdown/VTC vs. precision DC decks.

[LEVEL >= L2 — EXECUTABLE VERIFICATION]
3. Core Matrix Execution via `RUN_CMD`:
   - Confirm `reference = 1.0` (`0` SOA violations, recommended `<= 30 min`, hard limit `< 60 min`), `starter = 0.0`, every `tests/alts/* = 1.0` (`0` SOA), and every `tests/mutants/* < 1.0` (100% check coverage, `0` unintended SOA/sim crashes on non-SOA electrical mutants).
4. Live Adversarial & Benign-Nested Testing:
   - Write 2–3 concrete exploit circuits targeting the most plausible loopholes for this topology (e.g., pin power harvesting, comment smuggling, AC-bench LV-MOS SOA, fake hysteresis, resistive input divider, unloaded/dead cold-start, or partial-mode bypass) into `/tmp/qc-<task-id>/`.
   - Write 1 fresh 3-level nested benign variant (`benign_nested`) with renamed internal ports and hierarchical `m=2`/`m=3` slices.
   - Execute all of them through the real verifier: EVERY exploit MUST score `0.0` (or `< 1.0`, ideally `0.0`) and `benign_nested` MUST score `1.0` with `0` SOA violations.

[LEVEL == L3 — LIVE ROLLOUT & TRAJECTORY AUDIT]
5. Rollout Calibration & Trajectory Forensics (using `ROLLOUT_DIR`):
   - Inspect pass rates across frontier and baseline models, separate infra/model-truncation errors from electrical failures, inspect highest-scoring trajectories for novel cheats (ideal sources, undocumented loopholes, constraint tampering), and inspect near-miss failing trajectories for hidden fairness traps or timeout starvation.
   - Recommend calibrated difficulty tier (`v3-frontier`, `v3-very-hard`, `v3-hard`, `v3-medium`, `v3-easy`, or `legacy/v3-saturated`) or `NEEDS_FIX` if verifier defects explain the outcomes.

SEVERITY DEFINITIONS:
- P0 (Blocker): Any exploit scores `1.0`, reference fails, benign nested/alt falsely fails, hidden/public contract mismatch, missing SOA/KCL blindspot, or Harbor packaging breaks grading.
- P1 (Major): Incomplete check/mutant coverage, missing edge-case mode/channel/boundary check, overly tight timeout/fairness trap, or spec ambiguity.
- P2 (Minor): Doc polish, non-blocking hygiene cleanup.

OUTPUT FORMAT:
1. Concise Markdown summary (for humans):
   - Verdict (`PASS` | `NEEDS_FIX` | `BLOCKED`), Level, Scope, and 1-line rationale.
   - Blind-read public contract summary (3–5 bullets).
   - Findings table grouped by P0 / P1 / P2 with exact file paths, line numbers, reproduction/exploit evidence, and concrete fix.
   - If `SCOPE == batch`, add a Cross-Task Cohort Summary (pass/fail counts, top recurring defect categories, duplicate/near-duplicate flags).
2. Final fenced `json` block (for automation / batch aggregation):
```json
{
  "task_id": "<task-id>",
  "level": "L1 | L2 | L3",
  "scope": "single | batch",
  "verdict": "PASS | NEEDS_FIX | BLOCKED",
  "p0_count": 0,
  "p1_count": 0,
  "p2_count": 0,
  "findings": [
    {
      "severity": "P0 | P1 | P2",
      "category": "parser | anti_cheat | soa | fairness | packaging | rollout",
      "inferred": true,
      "location": "tests/verify.py:123",
      "summary": "...",
      "fix": "..."
    }
  ],
  "l2_evidence": {
    "ref_reward": null,
    "ref_wall_sec": null,
    "starter_reward": null,
    "alts_all_pass": null,
    "mutants_all_caught": null,
    "exploits_all_zero": null,
    "benign_nested_pass": null
  },
  "l3_evidence": {
    "diagnosis": null,
    "recommended_tier": null
  }
}
```
```
