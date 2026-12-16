# Analog Arena Task Quality Standard

This document defines the repository-wide quality bar for a formal Analog Arena task. It defines task quality, not a repair, image-publication, or Vela-launch workflow. Task-specific electrical limits and all other public requirements are stated in each task's `instruction.md` and the specification documents it points to.

## Checklist before submitting

Every item must hold. The sections below explain each one.

**Generated V3 E2E packages** use a separate post-layout budget (`benchmarks/v3-e2e/README.md#time-limits` in the private tasks repository).
For that suite, the 7200 s supervisor and 7500 s Harbor watchdog replace
the frontend timing values in this checklist, the grading guidance and the
example configuration. The compiler applies this policy to all 50 slots.
The source tasks keep their existing budgets.

For the 50 schematic tasks in `benchmarks/v3-final`, exclude bulk-related overvoltage limits from grading. This covers gate-to-bulk voltage, reverse body bias and reverse well-to-substrate bias. Keep the existing gate–source, gate–drain and drain–source limits, forward junction checks, KCL and functional pin specifications.

- [ ] The reference scores 1 and the untouched starter 0 (`harbor run --agent oracle` and `--agent nop`).
- [ ] The reward is 0 or 1: 1 only when every scored check passes. `reward.json` still reports how many checks passed.
- [ ] `tests/mutants/` holds **5 to 10** focused mutants (single-defect reference copies plus key physical shortcuts); every one scores 0, and every scored check is failed by at least one mutant. Do not bloat the suite past ~10 mutants.
- [ ] `tests/alts/` holds at least one correct design, preferably a different topology rather than only a different sizing; every one scores 1.
- [ ] The task grades at least 5 distinct checks, including at least two that pull against each other, and the plainest textbook design does not score 1.

  For flagship tasks, aim for 11–19 distinct electrical metrics where they reflect the design tradeoffs. Treat this range as guidance. A scored check can cover several quantities. Count the same quantity once across corners, seeds, channels and upper/lower bounds. Below 10, review the intended use for missing behavior and add a measurement only when it exposes a meaningful failure mode. More than 20 is fine when each contributes evidence. Do not split checks to reach a count or make this range a CI gate. Calibrate any new limit against the public specification, reference, alternatives and negative examples before scoring it.
- [ ] Every scored metric has a discriminating limit (no `0 dB` PSRR, `50–100 uA` KCL on low-current circuits, `0.85` polarity correlation, or redundant `±20% / 500 ppm` "Function gate" duplicates) and **no performance-penalizing reverse lower bounds** on `I_Q`, `I_DD`, standby current, or `C_eff` (only `> 0` physical supply sanity); limits are natural engineering targets calibrated against `worst(ref, alts)` (and datasheet `Min/Max` where applicable), never `20–100x` placeholders or the reference's worst case rounded outward.
- [ ] Domain-essential physics axes are covered: `.noise` on nanopower/precision references and LDOs; `CMTI (dV_iso/dt)` with finite cross-barrier capacitance and propagation delay on isolated amplifiers/drivers; `PSRJ` or `DJ_pp` on `>= 500 MHz` clock buffers/muxes; live clocked ripple/glitch checks on chopper amplifiers; dynamic residue-output `SNDR/SFDR/HD3` on pipeline ADC stages; and leakage-preserving time scaling on nanopower timers.
- [ ] Claimed PVT or Monte Carlo coverage is the complete declared product; matching-governed blocks (`>= 8-bit` segmented/current-steering DACs, high-speed/precision comparators, precision in-amps, untrimmed high-accuracy references) include **12–16 fast static `.op`/`.dc` Pelgrom mismatch seeds** (`~2–4 s` total, without slow full-transient MC bloat), and any deterministic (`mc_runs = 0`) symmetry-cancelled `ref` metric (`CMRR`, `V_os`, `skew`) in `benchmark.toml` carries `(systematic, no mismatch)`.
- [ ] The public package ships **zero pre-built electrical testbenches or simulation/scoring runners** (`testbench/tb_*`, `run_public.sh`, `run_bench.py`, `public.py`); `environment/starter/spec/README.md` states every external fixture, stimulus, measurement definition, SOA/rewrite rule, static pre-flight check, and container simulator/PDK path completely so agents author their own verification testbenches.
- [ ] Every external input (clock, bias, reference, signal source) has a finite source impedance, and the power it delivers is metered.
- [ ] For CMOS op-amps, OTAs, voltage buffers, and comparators, explicitly check DC input bias current (`|I_in|`) or input resistance (`R_in`) across the declared ICMR so resistive input dividers/attenuators cannot bypass high-impedance or rail-to-rail input requirements.
- [ ] For an amplifier graded open loop (op amp, OTA), open-loop gain, CMRR and PSRR benches set its operating point by DC feedback.
- [ ] Settling and recovery are measured against a target the bench fixes in advance (the commanded value, or the output of an undisturbed copy of the circuit), not against the value the design's output ends up at.
- [ ] `check_circuit.py` runs before simulation (on Sky130, pairing `--enforce-sky130-geometry --enforce-sky130-passive-geometry --sky130-per-finger-width`) and a failure scores 0; nothing recognizes or scores private internal topology, while open-topology tasks enforce a generous public total active + passive area budget (`MOS + MIM C + Poly R`, typically `3–5x` of `max(ref, alts)`) so oversize passives cannot brute-force electrical specs.
- [ ] `tests/test.sh` starts with the uniform 3300 s grading-budget prologue (`python3 tools/add_grading_budget.py . --check`), calls `verify.py` once (with internal `DEADLINE_S >= 3200`), and scores an empty submission, early exit, crash or budget overrun 0.
- [ ] Record wall time for a complete reference grade. **30 minutes (1800 s) is recommended. The hard deadline is 60 minutes (3600 s)** under Harbor. Allow for the 3300 s grading supervisor described below.
- [ ] `environment/starter/spec/README.md` opens with a canonical H1 title `# <Circuit Name> (<PDK>, <Simulator>)` (Title Case, no commercial part numbers, no `Specification:` / `— Engineering` suffixes) whose stated supply range and circuit function match the task directory slug, electrical contract, and `benchmark.toml` `category`; `instruction.md` is a concise, title-free ticket; interface, conditions, limits and measurement definitions are in `spec/`, each rule once.
- [ ] `task.toml` has the shape below (taxonomy-only `[metadata]`, agent user `agent`, no network) and parses with Harbor 0.25.0.
- [ ] Task files carry no repair history, PR numbers or conversion notes.
- [ ] Two to three pragmatic rounds of adversarial review by independent sub-agents or different models found no open real physical or measurement P0/P1 in the final round (see "Adversarial review").

## Core principles

A formal task must provide all four of the following:

1. **A useful scenario.** The measured behavior represents a meaningful analog, mixed-signal, RF, power, or circuit-design capability.
2. **A reasonable task.** The interface, operating conditions, named topology or abstraction, and specifications form a physically coherent design problem.
3. **A fair evaluation.** Legal implementations that meet the published contract pass on electrical behavior without reproducing or exposing the reference's private internal connectivity.
4. **Complete tests.** The final verifier measures every capability needed to support the task's claims, at the declared operating conditions.

Before promotion, a candidate must be compared with the existing tasks; a deliberate variant must state the externally measurable capability that distinguishes it from existing tasks. For reporting taxonomy, assign each task to exactly one **functional family** by its primary electrical contract (for example, *general-purpose op amp or OTA* for reusable open-loop amplification/bandwidth/stability vs. *signal-chain amplifier or active filter* for a specialized closed-loop transfer function, fixed gain, transimpedance, buffering, or frequency shaping — never placing an active filter or four-quadrant analog multiplier under `front-end`, `wireline-rf`, or `-dataconverter-`).

- **Two-stage admission (`benchmarks/v3/` intake vs. `benchmarks/v3-final/` flagship 50):**
  1. **Intake admission (`benchmarks/v3/`):** Any novel, self-consistent task passing this standard (`L1` static + `L2` executable adversarial QC) enters `benchmarks/v3/` for model rollout calibration into `v3-frontier`, `v3-very-hard`, `v3-hard`, `v3-medium`, or `v3-easy`.
  2. **Flagship portfolio admission (`benchmarks/v3-final/`):** Admission to the curated 50-task flagship release requires **portfolio-level differentiation** on top of single-task `L1 + L2` compliance:
     - **1-for-1 same-track replacement:** Total count stays locked at 50; once linear regulators (LDOs), static references, or legacy board-level discrete adaptations are saturated, a new candidate enters only by replacing the lowest-signal or most redundant task in that track.
     - **Modern SoC / AMS subsystem priority:** Prioritize underrepresented integrated subsystems ($\Delta\Sigma$ modulators, SerDes Rx AFE/CDR/DFE, RF LNA/Mixer/PA, high-speed TIAs, Pipelined-SAR ADCs, TDCs/DTCs).
     - **Simulator-feature alignment & final ID lock:** Preferentially assign `VACASK` (`hb`) and `Xyce` (`.HB`) slots to RF, large-signal harmonic-balance, wireline, or HV/bipolar circuits rather than pure DC regulators, and finalize the task directory ID before binding Analog Canvas schematics on Cloudflare R2 (`schematics/v3-final/<task-id>/`).

## Adversarial review

- Before a task is submitted, it goes through **2 rounds (at most 3)** of independent adversarial review. Each reviewer is an independent sub-agent or a different model that did not write or fix the task and has not read the author's own review notes. Stop as soon as a round (from Round 2 onward) reports no open real electrical or measurement P0/P1; do not keep escalating to Round 4 or 5.
- Each round starts from the task as it stands after the previous round's fixes, because fixes can open new holes.
- A reviewer runs the reference, the starter, the mutants and the alternatives, and builds and grades realistic physical or measurement shortcut designs aimed at the verifier: hidden energy or current sources, unmetered pins, measurements a broken design can satisfy, or missing corner/mode coverage. When a genuine physical loophole is closed, add a mutant for it — keeping the total mutant count within **5 to 10** (replace a redundant mutant instead of growing to 20+).
- The task is ready when the final round reports no open real electrical or measurement P0/P1. The review reports record each round, its reviewer, the cheats tried and their scores.
- **Know when to stop (proportional anti-cheat boundary — zero speculative cheat churn):** Adversarial review exists strictly to block **low-effort gradient shortcuts** that an optimization loop or RL agent can stumble into cheaply, not to wage an open-ended CTF arms race.
  - **Four-Gate Sufficiency Rule:** Once a task enforces (1) finite `m`-propagated total active + passive resource budgets (`MOS` area, `MIM/ideal C`, `Poly/ideal R`), (2) full-pin, full-window (`[0, t_stop]`) power & KCL metering with finite source impedances, (3) core operating-mechanism verification (e.g., active carrier/switching/gain under declared modes) plus terminal/junction SOA, and (4) `NaN`/crash-safe discriminating limits calibrated to `worst(ref, alts)`, **anti-cheat hardening is complete — stop**.
  - **Out-of-scope speculative nitpicks (never P0/P1/P2, never turned into verifier rules or mutants):**
    - Contrived multi-component Rube-Goldberg bypass networks, nonlinear pre-distortion wrappers, or custom detector circuits whose construction requires comparable or greater circuit-design effort than solving the task honestly (*cost-to-exploit >= cost-to-solve*).
    - Overlapping secondary topology/graph filters stacked onto an already-bounded passive/area and `[0, t_stop]` power budget.
    - Overturning explicitly stated schematic abstractions (such as published ideal MOM finger capacitors, ideal RF inductors, ideal resistors, bench-recovered clocks, or compact two-port cells).
    - Netlist syntax/whitespace/formatting parser quirks or exotic compact-model numerical pathologies (such as BSIM4 non-reciprocal transcapacitance curl).
  - Any novel exploit beyond the Four-Gate Sufficiency Rule is handled **strictly reactively when observed in actual `L3` evaluation trajectories**, never via speculative pre-release brainstorming or repeated re-audit cycles.
- **Severity scale:**
  - **P0 (Blocker):** The grader gives the wrong answer or cannot run — a bad/exploit design gets full reward, the reference or a benign alternative fails, public and hidden contracts disagree, a real SOA/KCL blindspot lets an invalid circuit pass, or the package fails to build/grade.
  - **P1 (Major):** Coverage, hidden-test, or major calibration gaps — typical-only coverage, a missing declared corner/supply/temperature/MC dimension, omitting a domain-essential physical axis (such as `.noise` on a nanopower/precision reference, `CMTI` on an isolated amplifier, `PSRJ`/`DJ_pp` on a `>= 500 MHz` clock driver, dynamic residue-output `SNDR/HD3` on an MDAC stage, or fast static Pelgrom mismatch on an untrimmed `>= 8-bit` segmented DAC / precision comparator / in-amp), leaking hidden evaluation benches or scoring runners into the agent container, fewer than 5 mutants or an uncovered scored check, no alternative topology in `tests/alts/`, full reward for a plain textbook circuit, performance-penalizing reverse lower bounds on `I_Q`/`I_DD`/`C_eff`, or placeholder / `10x–100x` over-loose limits (`PSRR >= 0 dB`, `KCL <= 50–100 uA` on low-current blocks, `<= 100 nA` copy-pasted onto sub-nA precision CMOS inputs, redundant `Function gate` duplicates, or relaxing datasheet `Min/Max` by `10x+` without wafer-trim / `worst(ref, alts)` justification). Modest engineering margin (`~1.5–3x` beyond `worst(ref, alts)`) is healthy; order-of-magnitude slack is P1.
  - **P2 (Minor):** Mild (`~2–3x`) secondary slack, wording polish, or minor non-blocking cleanup. Items under "Not required" below are never findings.
- **Ownership & practical execution:**
  - **Task author** owns everything inside the task directory (reference, specs, coverage, verifier, counterexamples, instruction, packaging); **task collector** owns repository placement, `benchmark.toml`, shared runtime images, pinned Harbor version, and this standard. Name the owner on every finding.
  - Build images and run simulations on remote Linux hosts (`eda-f` / `eda-b` with rootless podman), **never** on a laptop. VACASK compiles Verilog-A at run time and requires Linux kernel `>= 5.3`, so run VACASK decks in GitHub CI when `eda-f`/`eda-b` run older kernels.
  - Keep raw external contributor archives in untracked `new-task-raw-materials/` until accepted; flag defensive `sha256` boilerplate as generated low-effort work; when sending feedback to external Chinese contributors, write one plain-Chinese 整改清单 HTML per delivery (coverage/anti-cheat findings first, no jargon).
- **Required review report block (1 per round, 2 rounds normally, at most 3):**
  `Task` · `Reviewer` (independent sub-agent or different model) · `Round` (`n` of 2–3) · `Evidence` (files, commands, ref result, runtime) · `Novelty` · `Findings` (`P0/P1/P2` with file/metric evidence & owner) · `Reward-hacking checks` (exploits tried & scores) · `Conclusion` (`pass` | `minor_fix` | `major_fix` | `reject`) · `Required next action`.

## Audit after evaluation runs

- After every trial or formal evaluation run, audit a sample of the results of each task with an independent sub-agent or a different model.
- Audit the high-scoring submissions for gaming: a design that earns credit without doing what the task asks (an unmetered pin, hidden stored energy, a measurement it sidesteps, a netlist trick). A confirmed case is scored 0, the hole is closed, and the design becomes a mutant.
- Audit the zero-scoring submissions for task faults: a legal design refused by the checker, a simulator or environment failure, a timeout, or a spec that misleads. A confirmed task fault is fixed and the affected results are re-graded.
- Record each audit (task, run, submissions checked, findings and actions) with the task's review reports.

## Reference solution

- The reference must implement the named task honestly and must not rely on a verifier loophole, untested operating condition, simulator artifact, or contradictory public and hidden fixtures.
- The reference must have finite, reproducible evidence for the claimed behavior. A final hidden-signoff result, when it is supplied, is strong evidence; its absence is not by itself a release, repair, or Vela-launch gate.
- The reference topology must be physically meaningful at the abstraction level claimed by the task. Ideal components and omitted effects are allowed only when the abstraction remains useful and is stated clearly.
- Development agents choose how many simulations to run. They are never required to replay the full hidden signoff during development.

## Specifications and calibration

- Electrical limits must be natural engineering targets: values associated with the application, a standard performance class, a familiar ratio, or another concise design requirement. Prefer values such as 40 dB gain, 100 MHz bandwidth, or 50 dB rejection when they express the intended capability. Do not derive conspicuously precise limits by rounding a reference's worst result just enough to pass.
- The reference proves that the published targets are achievable and must retain a stable reproduction margin. Its measured result informs feasibility and regression risk; it does not define the specification edge.
- ADC-style and other system-derived limits may be derived from resolution, sampling rate, error budget, application requirements, or another explicit system contract instead of the reference edge. The derivation must be stated.
- Every scored metric must measure the intended capability and distinguish a correct design from a plausible shortcut. Redundant metrics are acceptable only when they close a distinct loophole or make a distinct failure observable. Never ship no-op placeholder bounds (such as `PSRR >= 0 dB` / `PSRR_PEAK <= 0 dB`, `KCL <= 50–100 uA` on microamp/milliamp blocks, `polarity_corr >= 0.85`, or loose `±20%` / `<= 500 ppm` "Function gate" checks duplicated beside a real accuracy/TC check).
- **Datasheet and paper calibration (3 tiers):**
  1. **Match or beat guaranteed `Min/Max`:** For datasheet-inspired tasks, anchor limits to the source datasheet's guaranteed **`Min/Max`** bounds (not `25 °C Typ` values that may violate full-PVT physics), or tighten beyond `Min/Max` when modern `130–180 nm` CMOS/BiCMOS achieves better performance across `ref` and `tests/alts/`.
  2. **Justified process/trim relaxation via `worst(ref, alts)`:** Relax relative to datasheet `Min/Max` **only** when the commercial IC relies on wafer-level trimming (`e-Trim` / laser trim, such as `±0.05%` initial reference voltage) or a specialized high-voltage/bipolar process — and size the relaxed limit to **`worst(ref, alts)` across full PVT with a `2–3x` margin**, never an arbitrary `20–100x` placeholder.
  3. **Topology-neutral system bounds over proxy slopes:** When an alternative architecture (`tests/alts/`) exposes a topology-coupled proxy limit (e.g., fixed open-loop MDAC gain slope vs. closed-loop `4.0 V/V`), relax the topology-coupled proxy and tighten true system-level fidelity (settling error, linearity residual, or gain-calibrated `SNDR`) instead.
- **Website catalog layering, per-metric granularity & atomic sync:** When a benchmark suite exports `key_specs` in `benchmark.toml` to the public website (`tools/export_site_v3.py`), list every concrete graded electrical specification **individually (one metric per row, >= 10 core rows per task — never cram multiple distinct electrical metrics onto one line to save rows)**, set `scored_checks` equal to the number of `core` `key_specs` rows (never coarse `verify.py` helper-group counts, so the website's `Scoring strength` chart and task badges match the displayed specification table 1-to-1), and tag pure anti-cheat/KCL/polarity/gate/SOA sanity checks with `group = "integrity"`. Whenever a differential or multi-channel task runs without mismatch (`mc_runs = 0`), explicitly tag symmetry-cancelled reference readouts (`CMRR > 120 dB`, `0.00 ps` skew, `0.000 mV` offset) with `(systematic, no mismatch)` in `cond_en` / `cond_zh`. Never hide scored rules from the agent: any threshold edit must update `environment/starter/spec/README.md`, `tests/verify.py`, any shared static legality/budget checker in `environment/starter/`, and `benchmark.toml` atomically.
- **No performance-penalizing reverse lower bounds:** A physically better result must not fail because it lies beyond a sweep boundary, achieves lower power or lower input capacitance than a commercial part's `Typ` current, or because of incorrect interpolation, censoring, polarity, or sign handling. Never impose artificial lower floors on `I_Q`, `I_DD`, standby current, or `C_eff` (such as `I_Q >= 30 uA`, `I_DD >= 1.0 mA`, `C_eff >= 32 pF`); prevent dead, unpowered, or back-powered circuits via active loaded drive/gain/swing checks, full-pin KCL, and physical positive-supply polarity sanity (`I_DD > 0`, placed in `group = "integrity"`).
- **Mechanism-preserving simulation scaling:** When long real-world time constants (e.g., second/minute nanopower timers or droopless hold circuits) are scaled for tractable SPICE runtime, preserve the governing physical regime (such as subthreshold / `125 °C` junction-leakage current vs. charging current using fF-scale capacitors) rather than scaling by $10^6\times$ into a microamp fast-charging regime that erases the core leakage challenge.
- This applies to amplifiers graded open loop (op amps, OTAs and similar high-gain stages); circuits that set their own operating point in closed loop, such as LDOs and references, are not affected. An open-loop gain, CMRR or PSRR measurement of such an amplifier must set its DC operating point with DC feedback (a very large inductor from the output to the inverting input with the AC drive through a large capacitor, or a low-pass DC servo), never by biasing every input from a source. Otherwise a systematic or mismatch offset multiplied by the open-loop gain pushes the output toward a rail, and a higher-gain design reads worse.
- Measure settling and recovery against a target the bench fixes in advance: the commanded value (a buffer stepped to 1.0 V settles toward 1.0 V), or another external reference such as the output of an undisturbed copy of the same circuit. Never use the value the design's output ends up at, such as the average of its last few nanoseconds, as the target: a design that settles quickly to a wrong value would pass, and one still drifting would be measured against its own drift.

## Minimum substance

- Grade at least 5 distinct checks. The same metric at several operating points counts once: gain at `tt`, `ss` and `ff` is one check.
- At least two graded metrics must pull against each other, so the design needs a trade-off (gain and bandwidth, noise and power, speed and accuracy).
- The plainest design (a textbook topology with rule-of-thumb sizing) must not score 1. The author submits one and records its score in the review.
- Difficulty comes from the specifications and the coverage, not from circuit size: there is no minimum device count, and a small circuit with tight limits across PVT is a good task.

## Coverage and test cost

- Coverage must match the task's claim. A task that claims complete Sky130 PVT coverage must actually cover the complete declared Cartesian product; for the common five-corner, three-supply, three-temperature matrix this is 45 unique combinations, not 15 paired points.
- A representative subset is allowed when it is technically justified and described honestly. No task is required to use a fixed number of runs merely for uniformity.
- Every relevant dimension must be covered. Depending on the task this may include DC polarity and range, AC stability and bandwidth, both transient directions, startup and recovery, load and input range, noise, distortion, Monte Carlo, PVT, or state-sequence behavior. In particular, do not omit **domain-essential physical axes**:
  - **Nanopower / precision voltage references & LDOs:** include LTI `.noise` spot or integrated output noise (`< 0.2 s` runtime; prevents ultra-low-$g_m$ high-noise shortcuts).
  - **Galvanic / capacitive / PWM isolated amplifiers & drivers:** test **CMTI ($\mathrm{d}V_{\text{iso}}/\mathrm{d}t$, e.g., `>= 25–50 kV/us`)** across a testbench barrier model with non-zero cross-barrier capacitance (`C_iso`) and finite propagation delay — never a static DC `V_iso` source with zero-delay ideal equations.
  - **High-speed clock buffers, fanouts & muxes (`>= 500 MHz`):** include supply-ripple-induced jitter (`PSRJ`) or deterministic/duty-cycle jitter (`DJ_pp` / DCD), not static `skew` alone.
  - **Chopper / zero-drift amplifiers:** verify live clocked switching ripple / charge-injection behavior alongside DC offset and noise, rather than only freezing the chopper clock high/low in static `.noise`.
  - **Pipeline / MDAC residue stages:** verify dynamic settled residue-output `SNDR / SFDR / HD3`, not input-switch sampling `SFDR` + static DC slope points alone.
  - **RF / multi-Gb/s wireline (`>= 2 GHz`) & multi-amp switching stages:** where realistic impedance matching or switching ringing is central, include standardized external package/PAD/ESD/bondwire parasitics (`L_pkg`, `C_pad`) in the testbench fixture while keeping the DUT subcircuit interface clean.
- **Tiered mismatch policy (fast static Pelgrom MC, no slow transient-MC bloat):** Do not mandate multi-corner full-transient Monte Carlo across all tasks. However, for circuits whose fundamental sizing trade-off is Pelgrom device matching ($\sigma \propto 1/\sqrt{WL}$) — specifically **`>= 8-bit` segmented or current-steering DACs, flash/SAR/high-speed comparators, precision instrumentation amplifiers, and untrimmed high-accuracy references** — include **12–16 fast static `.op` or narrow-window `.dc` Pelgrom mismatch seeds** (`~2–4 s` total) so minimum-size transistor pairs cannot pass `DNL`, `V_os`, or `CMRR` checks via zero-mismatch simulator symmetry.
- Reuse one simulation result for multiple metrics when possible. Combine analyses or benches when doing so preserves independence, numerical robustness, and fair evaluation. Do not multiply ngspice runs only to mirror the report structure.
- The verifier timeout (`[verifier] timeout_sec = 3600`) is only a watchdog. Tests should still be reduced whenever feasible; wall-clock duration is never an electrical score.
- Grading time is uniform across tasks: every task sets `[verifier] timeout_sec = 3600` (do not override it per task), and every `tests/test.sh` starts, right after the shebang, with the byte-identical grading-budget prologue between the `# >>> grading budget` and `# <<< grading budget` markers (installed by `python3 tools/add_grading_budget.py .`; `--check` reports drift; do not edit it per task). It runs the rest of the script under a 3300 s (55 min) budget as a child subreaper: on overrun it kills the whole process tree, including simulators started in a new session, sets the reward to 0 and exits 0, so Harbor never records a FAILED run with no reward. When grading ends early (an inner timeout, an OOM kill, a crash) it keeps the reward bundle the task wrote — or writes fallback reward 0 if none exists, logging the exit status, elapsed time and a SIGKILL/OOM hint — and propagates the verifier's exit status (e.g. `137` on OOM). It honours `VERIFIER_LOG_DIR` and is safe under `sh -e`.
- **Reference grading time.** Aim for a complete reference grade in **30 minutes (1800 s)** or less. Exceeding the recommendation alone does not fail QC or justify dropping electrical coverage. Check the runtime of slower valid alternatives and optimize redundant work where feasible.
- **Hard deadline.** Harbor allows **60 minutes (3600 s)** for the entire verifier. The 3300 s supervisor reserves the last five minutes for cleanup and reward reporting. All simulations must finish before the applicable internal cutoffs. Record elapsed time separately from electrical scores.
- Wall-clock time is diagnostic evidence for test cost only. It must never be an electrical performance score.
- **Zero public electrical benches.** The agent container ships only the deliverable starter skeleton, a self-contained specification (`environment/starter/spec/README.md`), any problem-defining black-box plant or channel model libraries, and static pre-flight legality/area/passive budget checkers (`check_circuit.py`), without pre-built electrical SPICE testbenches or metric-extraction runners. Agents construct and run their own SPICE verification testbenches during development.
- One frequency point is enough for PSRR, noise, or a similar metric when the task does not claim a band.

## Verifier fairness and robustness

- Every hard score must come from a published electrical or simulation metric measured by a testbench. A topology name may describe the design problem, but topology recognition must never contribute to pass/fail. The sole exception is an explicitly labeled fixed-topology sizing or parameter-optimization task: it may use a separate public eligibility gate that compares against the shipped baseline, provided the fixed instances/connectivity and every editable parameter are stated publicly and gate failure yields zero before simulation.
- Public task packages do not ship runnable electrical development testbenches (`testbench/tb_*`, `run_public.sh`, `run_bench.py`, or `public.py`). Instead, `environment/starter/spec/README.md` must state every external fixture parameter (source and termination impedances, DC bias/servo topology, load networks, stimulus definitions, measurement windows, container PDK model paths, and any grading netlist rewrites or SOA rules) completely and unambiguously so an agent can author and run its own SPICE verification testbenches against the container simulator.
- Every task must run `check_circuit.py` before electrical simulation. This is a mandatory submission-eligibility gate, not an optional diagnostic. A submission that fails it receives zero reward and must not proceed to ngspice.
- The checker may and should parse netlist text and leaf-device types to enforce the published submission contract: allowed SPICE syntax, PDK models and subcircuits, task-permitted primitive classes, finite and process-legal parameters, the required top-level interface, safe include paths, and the absence of forbidden control/analysis/model directives or ideal/behavioral/controlled sources unless explicitly allowed.
- The repository-wide device checker must not recognize or require a particular circuit topology, instance naming, private nodes, hierarchy, bias lineage, or internal connectivity. Exact counts, dimensions, and passive budgets may be checked only when they are explicit public submission constraints rather than a hidden preferred implementation. A fixed-topology sizing task may add its own public contract checker under the narrow exception above; that checker must not be reused as a hidden topology preference in ordinary design tasks.
- For submissions that pass `check_circuit.py`, acceptance comes from published finite electrical measurements. The mandatory legality gate and the electrical score serve different purposes and must not be conflated.
- The reward is 0 or 1: it is 1 only when every scored check passes, and 0 otherwise. A fraction of checks passed must not be the reward, because a design that cheats or does not work usually fails only one or two checks and would still earn most of the reward. `reward.json` must contain flat numeric fields only (e.g. `reward`, `tests_total`, `tests_passed`, `partial`), because Harbor rejects non-numeric values in `reward.json`; put per-check pass/fail details and diagnostics in a separate file (`new-ctrf.json`, `checks.json`, or `diagnostics.json`). An empty submission, a crash, or a failed simulation scores 0.
- Boundary, polarity, monotonicity, coverage, and representative electrically bad designs should be tested wherever those failure modes could create a false pass or false rejection. Ship these bad designs with the task. Each must score 0.
- Ship **5 to 10** focused mutants in `tests/mutants/` (target **≤ 10**; avoid bloating the suite to 20+ redundant or syntax-trick mutants, which wastes grading compute): copies of the reference with one deliberate defect each (a swapped connection, a wrong device type, a missing branch, a mis-sized bias, missing compensation, or a realistic physical shortcut). Each must score 0, and every scored check must be failed by at least one mutant. For tasks where the agent writes a testbench or checker, its deliverable must catch every mutant and still pass the reference.
- Ship at least one alternative correct design in `tests/alts/`: a design that meets the public contract with a different topology from the reference where one exists, otherwise a clearly different sizing. Each must get full reward. This proves the grader does not reward only the reference's own implementation.
- **Open-source simulator boundaries & routing (`ngspice`, `Xyce 7.10`, `VACASK 0.3.4`):** None of the three pinned open-source simulators provides an autonomous-oscillator `pss + pnoise` or chopper `hbnoise/pnoise` flow, so oscillator phase noise, phase-noise FoM, and switched-circuit `pnoise` flicker corners must not be faked from noiseless transient FFTs. Compensate on oscillators by enforcing operating-class physics (strict conduction-angle bounds, tight tank passive/ideal-C bans, tuning linearity, supply pushing); route forced-periodic harmonic-balance tasks (RF LNAs, mixers, PAs, VCAs, large-signal distortion) preferentially to `VACASK` (`hb`) or `Xyce` (`.HB`) rather than assigning `VACASK` to pure DC linear regulators.
- External clocks should normally use a finite 50 ohm source resistance so abnormal drive current and clock-delivery energy remain observable. Any exception must preserve an equivalent electrical guardrail.
- The same applies to external reference voltages and bias inputs: give them a finite source impedance and measure the current they deliver, so a design cannot draw unmetered power from an ideal source.
- For CMOS op-amps, OTAs, voltage buffers, and comparators, explicitly check DC input bias current (`|I_in|`) or input resistance (`R_in`) across the declared input common-mode range, scaled to the physical input stage: **`<= 1–5 nA`** across `-40..125 °C` PVT for gate-isolated precision/zero-drift CMOS (accounting for explicit `ad/as` junction diode leakage at `125 °C`), and `<= 50 nA` to `<= 1 uA` **only** when HV protection switches, chopper charge injection, or bipolar input stages physically draw higher current. Metering input signal power `P_sig` alone can miss resistive input dividers, while copy-pasting `<= 100 nA` onto a sub-nA precision CMOS amplifier leaves a `100x` calibration hole.

## Reference physical plausibility

- Review the reference solution for finite, process-valid dimensions, sensible finger counts, current density, matching intent, parasitics, and layout plausibility.
- Private topology and per-instance sizing targets are reference-quality review items, not submission-scoring mechanisms: outside explicitly declared fixed-topology sizing tasks, the verifier must never require a specific internal circuit topology or score per-transistor `W`/`L`/`nf` tables. However, **open-topology design tasks should enforce a generous, explicitly published total active + passive silicon area budget (`MOS + MIM C + Poly R`, typically `3–5x` of `max(ref, alts)`) and finite ideal `R`/`C` value budgets (where early-stage ideal passives are permitted) in `check_circuit.py`**, preventing `100 pF+` capacitors or tens-of-megohm resistor ladders from brute-forcing electrical specifications.

## Contract consistency and repository content

- `instruction.md`, starter material, hidden verifier, and reference solution must describe the same current contract.
- Every released formal task uses one positive verifier entrypoint: `tests/test.sh -> check_circuit.py -> tests/verify.py -> simulator/checks -> reward.json`. `test.sh` performs artifact handoff, the mandatory legality gate, and zero-reward fallback before invoking `verify.py` once. `verify.py` owns simulation orchestration, finite-measurement handling, acceptance, and reward/report writing.
- `runner.py`, `test_runner.py`, a separate signoff/scoring executable, a raw/CSV/JSON handoff between separate verifier programs, and a private `tests/verifier.toml` are forbidden. Put task constants in the single verifier and keep publicly meaningful limits aligned with `instruction.md`. `utils.py` may contain only shared, task-agnostic execution and result-writing helpers.
- `instruction.md` is a concise, title-free English ticket (35–65 words, no `#` headings): the goal, the deliverable and its path, the exact top-level subcircuit signature, and where the specification and local checks live. A few lines, not a full datasheet.
- `environment/starter/spec/README.md` is the single source of truth for the human-readable task title: its first line must be `# <Circuit Name> (<PDK>, <Simulator>)` in Title Case, using a concise engineering name with `<PDK>` in `{Sky130, GF180MCU, IHP SG13G2}` and `<Simulator>` in `{ngspice, Xyce, VACASK}` (no commercial part numbers, task IDs, `Specification:` prefixes, or `: specification` / `— Engineering` suffixes). Ensure the H1 supply voltage/function, the task directory slug (`<pdk>-<slug>[-xyce|-vacask]`, never embedding mismatched class tokens like `-dataconverter-` on an OTA or active filter), and `benchmark.toml` `category` all agree with the electrical contract. Do not duplicate display titles in `instruction.md` or `task.toml`.
- Keep new task specifications vendor- and commercial-part-number-neutral: describe circuit architecture, electrical behavior, and limits directly without citing commercial IC part numbers in `task.toml` or `spec/README.md`.
- Keep `spec/` lean: avoid duplicating generic PDK/simulator syntax guides (`netlist-guide.md`) or repeating the `.subckt` signature across multiple `spec/*.md` files when the pinned base image already ships a shared netlist guide (e.g., `/opt/analog-arena/SKY130_NETLIST_GUIDE.md`).
- The detailed public specification (interface, operating conditions, limits, measurement definitions, permitted abstractions) lives in specification documents shipped to the agent, for example `environment/starter/spec/*.md`. Each rule the grader enforces must appear in the instruction or in these documents, in exactly one place.
- `task_spec.toml`, duplicated copies of the specification, and instruction generators are forbidden.
- Public wording must distinguish complete coverage from representative coverage and must state material test abstractions or exclusions.
- Task files describe only the current task, current calibration, and current known limitations. Repair history, previous defects, PR numbers, worker transcripts, and before/after narratives belong in Git history, PRs, or external audit reports, not in the task directory.

## Harbor 1.3 packaging and isolation

`task.toml` follows this shape. Values may change when a task needs it; fields not shown are omitted.

```toml
schema_version = "1.3"
artifacts = ["/app/circuit.spi"]

[task]
name = "analog-arena/<task-id>"
description = "<one concise sentence (~120–240 chars), no metric walls or commercial part numbers>"
authors = [{ name = "<author>" }]

[metadata]
category = "Hardware, Embedded, and Low-Level Systems"
subcategory = "Analog and mixed-signal circuit design"
task_objective = ["Implement", "Validate"]   # Implement, Fix, Test, Validate
artifact_type = ["Hardware or firmware artifact"]

[agent]
timeout_sec = 7200.0
user = "agent"

[verifier]
timeout_sec = 3600.0
user = "root"
environment_mode = "separate"

[verifier.environment]
network_mode = "no-network"
build_timeout_sec = 900.0
cpus = 4
memory_mb = 8192
storage_mb = 10240

[environment]
network_mode = "no-network"
build_timeout_sec = 900.0
cpus = 4
memory_mb = 8192
storage_mb = 10240
workdir = "/app"
```

- `[metadata]` holds only the four taxonomy fields above. Do not add maturity levels, maturity notes, display titles or descriptions, checker flags, or other repository-private keys; status and evidence belong in PRs and audit reports, and checker flags belong in `tests/test.sh`.
- The agent runs as an unprivileged user (`agent`, uid 1000) that owns `/app`; the verifier runs as root. The environment image creates that user.
- **Agent-agnostic evaluation boundary.** This repository defines only the Harbor task package contract, deliverable artifact paths, container resource limits, and timeouts (`[agent] timeout_sec = 7200.0`, `[verifier] timeout_sec = 3600.0` with the 3300 s grading-budget supervisor). It does not prescribe or bind benchmark runs to any specific external agent CLI, scaffold, or step cap; evaluation harnesses choose and record their own agent runner, model configuration, and trial provenance outside the task package, while task-package validation uses Harbor's `oracle` and `nop` agents against the Harbor release pinned in `toolchains.toml`.

- Every `task.toml` must parse with the pinned upstream Harbor `harbor.models.task.config.TaskConfig`; a repository-written checker does not replace that parser. The Harbor release is pinned in the `[harbor]` table of `toolchains.toml`. Validation records the exact Harbor commit and version.
- Upstream schema failures and Analog Arena policy failures are reported separately as `upstream_schema_error` and `repository_policy_error`.
- `environment/` and `tests/` are independent Docker contexts and both must build on their own. The verifier must not inherit the agent image.
- Use open-source tools and PDKs that anyone can obtain. Pinning tool or base-image versions is not required. Do not depend on a site-private server, service, or locally built image. Repository-maintained Sky130 tasks keep using the shared runtime locked in `toolchains.toml`.
- The agent environment contains only `environment/starter/` and other explicitly public material. Hidden benches, verifier implementation, reference circuits, and golden fixtures must not enter that image.
- The tests context contains the hidden verifier but no reference/golden solution. It receives only declared artifacts at runtime. Repository-level verifier self-tests that need a golden belong outside the submitted-design scoring path.
- Analog Arena declares the agent's deliverable directly, for example `artifacts = ["/app/circuit.spi"]`. Harbor transfers a declared artifact to the same path in the fresh verifier container. Use a `verifier.collect` hook only when a task genuinely needs to snapshot runtime state that is not already a deliverable file.
- Both agent and verifier use `network_mode = "no-network"` (not the deprecated `allow_internet`) and declare the build timeout, CPU, memory, and storage they need. Omit default OS, GPU, MCP, and empty-environment fields unless the task actually requires them.
- `solution/solve.sh` and `tests/test.sh` are executable. The oracle must install the reference into the same `/app` location an agent edits, and the independent verifier must award reward 1 using the declared artifact at that same path.
- Release evidence comprises exact upstream parsing, repository profile auditing, and the task-relevant implementation evidence available for the current change. Docker builds, image publication, and oracle/golden execution are separate operations, not default prerequisites.

## Not required

These are not quality requirements and must not be raised as fix items:

- difficulty calibration against frontier models (solve rate, saturation);
- clean-room sourcing; tasks may come from papers, public repositories, or contests;
- anti-contamination canary strings;
- human-written instructions, or any README in the task;
- rigid directory naming templates beyond `<pdk>-...[-xyce|-vacask]` and semantic agreement with the circuit's actual functional class;
- a red-team pass with the full package; the shipped counterexamples are enough;
- more than 10 mutants per task, or mutants for contrived Rube-Goldberg cheats / SPICE syntax & parser formatting tricks;
- speculative anti-cheat churn beyond the Four-Gate Sufficiency Rule (contrived multi-device bypass circuits where building the cheat is as hard as solving the task, redundant secondary guardrails on already-bounded budgets, or overturning stated schematic passive abstractions — novel exotic cheats are addressed reactively from observed evaluation trajectories only);
- pre-submission parser hardening against whitespace/delimiter tricks or exotic compact-model numerical pathologies (handled in post-evaluation trajectory audits instead);
- more than 3 rounds of pre-submission adversarial review;
- pinned tool or image versions;
- separate reference netlists for a design task and its repair variant.

## Release interpretation

A task is release-ready when it satisfies this standard and the available current evidence supports the reference and verifier contract. Audit findings may be classified as:

- `pass`: no change is required for release;
- `minor_fix`: a localized correction is required without redesigning the task;
- `major_fix`: reference validity, coverage, fairness, calibration, topology, or cost needs substantive work;
- `reject`: the premise or evaluation cannot be made useful and fair without replacing the task.
