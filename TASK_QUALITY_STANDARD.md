# Analog Arena Task Quality Standard

This document defines the repository-wide quality bar for a formal Analog Arena task. It defines task quality, not a repair, image-publication, or Vela-launch workflow. Task-specific electrical limits and all other public requirements are stated in each task's `instruction.md` and the specification documents it points to.

## Checklist before submitting

Every item must hold. The sections below explain each one.

- [ ] The reference scores 1 and the untouched starter 0 (`harbor run --agent oracle` and `--agent nop`).
- [ ] The reward is 0 or 1: 1 only when every scored check passes. `reward.json` still reports how many checks passed.
- [ ] `tests/mutants/` holds **5 to 10** focused mutants (single-defect reference copies plus key physical shortcuts); every one scores 0, and every scored check is failed by at least one mutant. Do not bloat the suite past ~10 mutants.
- [ ] `tests/alts/` holds at least one correct design, preferably a different topology rather than only a different sizing; every one scores 1.
- [ ] The task grades at least 5 distinct checks, including at least two that pull against each other, and the plainest textbook design does not score 1.
- [ ] Limits are natural engineering targets, not the reference's worst case rounded outward, and the reference passes each with margin.
- [ ] Claimed PVT or Monte Carlo coverage is the complete declared product; a representative subset is stated as such in the spec.
- [ ] Hidden benches use conditions or stimuli the public benches do not show.
- [ ] Every external input (clock, bias, reference, signal source) has a finite source impedance, and the power it delivers is metered.
- [ ] For CMOS op-amps, OTAs, voltage buffers, and comparators, explicitly check DC input bias current (`|I_in|`) or input resistance (`R_in`) across the declared ICMR so resistive input dividers/attenuators cannot bypass high-impedance or rail-to-rail input requirements.
- [ ] For an amplifier graded open loop (op amp, OTA), open-loop gain, CMRR and PSRR benches set its operating point by DC feedback.
- [ ] Settling and recovery are measured against a target the bench fixes in advance (the commanded value, or the output of an undisturbed copy of the circuit), not against the value the design's output ends up at.
- [ ] `check_circuit.py` runs before simulation and a failure scores 0; nothing recognizes or scores topology.
- [ ] `tests/test.sh` starts with the uniform 3300 s grading-budget prologue (copied verbatim from the shipped examples' `tests/test.sh`), calls `verify.py` once, and scores an empty submission, early exit, crash or budget overrun 0.
- [ ] A routine complete grading run finishes within 15 minutes (and the reference within ~18 minutes, one third of the 3300 s budget), with `[verifier] timeout_sec = 3600`.
- [ ] `environment/starter/spec/README.md` opens with a canonical H1 title `# <Circuit Name> (<PDK>, <Simulator>)` (Title Case, no commercial part numbers, no `Specification:` / `— Engineering` suffixes); `instruction.md` is a concise, title-free ticket; interface, conditions, limits and measurement definitions are in `spec/`, each rule once.
- [ ] `task.toml` has the shape below (taxonomy-only `[metadata]`, agent user `agent`, no network) and parses with Harbor 0.25.0.
- [ ] Task files carry no repair history, PR numbers or conversion notes.
- [ ] Two to three pragmatic rounds of adversarial review by independent sub-agents or different models found no open real physical or measurement P0/P1 in the final round (see "Adversarial review").

## Core principles

A formal task must provide all four of the following:

1. **A useful scenario.** The measured behavior represents a meaningful analog, mixed-signal, RF, power, or circuit-design capability.
2. **A reasonable task.** The interface, operating conditions, named topology or abstraction, and specifications form a physically coherent design problem.
3. **A fair evaluation.** Legal implementations that meet the published contract pass on electrical behavior without reproducing or exposing the reference's private internal connectivity.
4. **Complete tests.** The final verifier measures every capability needed to support the task's claims, at the declared operating conditions.

Task review follows the maintainers' review guide. Before promotion, a
candidate must be compared with the existing tasks. A deliberate variant must
state the externally measurable capability that distinguishes it from existing
tasks.

## Adversarial review

- Before a task is submitted, it goes through **2 rounds (at most 3)** of independent adversarial review. Each reviewer is an independent sub-agent or a different model that did not write or fix the task and has not read the author's own review notes. Stop as soon as a round (from Round 2 onward) reports no open real electrical or measurement P0/P1; do not keep escalating to Round 4 or 5.
- Each round starts from the task as it stands after the previous round's fixes, because fixes can open new holes.
- A reviewer runs the reference, the starter, the mutants and the alternatives, and builds and grades realistic physical or measurement shortcut designs aimed at the verifier: hidden energy or current sources, unmetered pins, measurements a broken design can satisfy, or missing corner/mode coverage. When a genuine physical loophole is closed, add a mutant for it — keeping the total mutant count within **5 to 10** (replace a redundant mutant instead of growing to 20+).
- The task is ready when the final round reports no open real electrical or measurement P0/P1. The review reports record each round, its reviewer, the cheats tried and their scores.
- **Know when to stop (out-of-scope nitpicks):** Reviews target realistic physical, circuit, and measurement shortcuts — not CTF-style parser hacking or simulator edge-case hunting. The following are explicitly **out of scope** and must **never** be filed as P0/P1 findings or turned into mutants:
  - Netlist syntax and formatting tricks (comments, whitespace around `=`, line-continuation games, control characters, duplicate parameter tokens, or similar parser quirks): the checker stays simple, and such tricks are caught by post-evaluation trajectory audits, not by hardening the parser in advance.
  - Exotic compact-model numerical pathologies (such as exploiting BSIM4 non-reciprocal transcapacitance curl to "launder" energy) or contrived multi-layer exploits that no ordinary design agent would realistically produce.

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
- Every scored metric must measure the intended capability and distinguish a correct design from a plausible shortcut. Redundant metrics are acceptable only when they close a distinct loophole or make a distinct failure observable.
- A physically better result must not fail because it lies beyond a sweep boundary or because of incorrect interpolation, censoring, polarity, or sign handling.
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
- Every relevant dimension must be covered. Depending on the task this may include DC polarity and range, AC stability and bandwidth, both transient directions, startup and recovery, load and input range, noise, distortion, Monte Carlo, PVT, or state-sequence behavior.
- Reuse one simulation result for multiple metrics when possible. Combine analyses or benches when doing so preserves independence, numerical robustness, and fair evaluation. Do not multiply ngspice runs only to mirror the report structure.
- The verifier timeout (`[verifier] timeout_sec = 3600`) is only a watchdog. Tests should still be reduced whenever feasible; wall-clock duration is never an electrical score.
- Grading time is uniform across tasks: every task sets `[verifier] timeout_sec = 3600` (do not override it per task), and every `tests/test.sh` starts, right after the shebang, with the byte-identical grading-budget prologue between the `# >>> grading budget` and `# <<< grading budget` markers (copied verbatim from the shipped examples' `tests/test.sh`; do not edit it per task). It runs the rest of the script under a 3300 s (55 min) budget as a child subreaper: on overrun it kills the whole process tree, including simulators started in a new session, sets the reward to 0 and exits 0, so Harbor never records a FAILED run with no reward. When grading ends early (an inner timeout, an OOM kill, a crash) it keeps the reward bundle the task wrote — or writes fallback reward 0 if none exists, logging the exit status, elapsed time and a SIGKILL/OOM hint — and propagates the verifier's exit status (e.g. `137` on OOM). It honours `VERIFIER_LOG_DIR` and is safe under `sh -e`.
- The reference solution must grade within about one third of the budget (~18 min), leaving headroom for slower but legitimate submissions. A task whose reference needs more must cut its tests (fewer corners or shorter transients), not raise its timeout.
- A routine complete verifier run must finish within 15 minutes. Shorter is better when it costs no coverage; this limit is never part of electrical scoring.
- Wall-clock time is diagnostic evidence for test cost only. It must never be an electrical performance score.
- Hidden coverage is required. If the public benches are the same as the final test, agents can tune against the grader and the task has no hidden coverage; this is a coverage defect, not a style issue.
- One frequency point is enough for PSRR, noise, or a similar metric when the task does not claim a band.

## Verifier fairness and robustness

- Every hard score must come from a published electrical or simulation metric measured by a testbench. A topology name may describe the design problem, but topology recognition must never contribute to pass/fail. The sole exception is an explicitly labeled fixed-topology sizing or parameter-optimization task: it may use a separate public eligibility gate that compares against the shipped baseline, provided the fixed instances/connectivity and every editable parameter are stated publicly and gate failure yields zero before simulation.
- Public development benches must provide directly runnable examples for every scored capability and its measurement definition. They use the same published interface, metric semantics, and physical assumptions as final signoff, but select distinct, complementary diagnostic scenarios rather than reproducing the complete hidden signoff. Hidden benches provide the declared full coverage; public benches remove ambiguity about how to develop and measure.
- Every task must run `check_circuit.py` before electrical simulation. This is a mandatory submission-eligibility gate, not an optional diagnostic. A submission that fails it receives zero reward and must not proceed to ngspice.
- The checker may and should parse netlist text and leaf-device types to enforce the published submission contract: allowed SPICE syntax, PDK models and subcircuits, task-permitted primitive classes, finite and process-legal parameters, the required top-level interface, safe include paths, and the absence of forbidden control/analysis/model directives or ideal/behavioral/controlled sources unless explicitly allowed.
- The repository-wide device checker must not recognize or require a particular circuit topology, instance naming, private nodes, hierarchy, bias lineage, or internal connectivity. Exact counts, dimensions, and passive budgets may be checked only when they are explicit public submission constraints rather than a hidden preferred implementation. A fixed-topology sizing task may add its own public contract checker under the narrow exception above; that checker must not be reused as a hidden topology preference in ordinary design tasks.
- For submissions that pass `check_circuit.py`, acceptance comes from published finite electrical measurements. The mandatory legality gate and the electrical score serve different purposes and must not be conflated.
- The reward is 0 or 1: it is 1 only when every scored check passes, and 0 otherwise. A fraction of checks passed must not be the reward, because a design that cheats or does not work usually fails only one or two checks and would still earn most of the reward. `reward.json` must contain flat numeric fields only (e.g. `reward`, `tests_total`, `tests_passed`, `partial`), because Harbor rejects non-numeric values in `reward.json`; put per-check pass/fail details and diagnostics in a separate file (`new-ctrf.json`, `checks.json`, or `diagnostics.json`). An empty submission, a crash, or a failed simulation scores 0.
- Boundary, polarity, monotonicity, coverage, and representative electrically bad designs should be tested wherever those failure modes could create a false pass or false rejection. Ship these bad designs with the task. Each must score 0.
- Ship **5 to 10** focused mutants in `tests/mutants/` (target **≤ 10**; avoid bloating the suite to 20+ redundant or syntax-trick mutants, which wastes grading compute): copies of the reference with one deliberate defect each (a swapped connection, a wrong device type, a missing branch, a mis-sized bias, missing compensation, or a realistic physical shortcut). Each must score 0, and every scored check must be failed by at least one mutant. For tasks where the agent writes a testbench or checker, its deliverable must catch every mutant and still pass the reference.
- Ship at least one alternative correct design in `tests/alts/`: a design that meets the public contract with a different topology from the reference where one exists, otherwise a clearly different sizing. Each must get full reward. This proves the grader does not reward only the reference's own implementation.
- ngspice does not provide a reliable PSS/PNoise or intrinsic-MOS transient-noise flow for oscillator signoff. Oscillator phase noise, phase-noise FoM, and flicker-noise corner must not be hard-scored from transient FFT results.
- External clocks should normally use a finite 50 ohm source resistance so abnormal drive current and clock-delivery energy remain observable. Any exception must preserve an equivalent electrical guardrail.
- The same applies to external reference voltages and bias inputs: give them a finite source impedance and measure the current they deliver, so a design cannot draw unmetered power from an ideal source.
- For CMOS op-amps, OTAs, voltage buffers, and comparators, explicitly check DC input bias current (`|I_in|`) or input resistance (`R_in`) across the declared input common-mode range (for example `<= 100 nA` to `<= 1 uA` depending on topology/voltage class). Metering input signal power `P_sig` alone can miss resistive input dividers or voltage-attenuating networks when `P_sig` limits are in the microwatt range; an explicit `|I_in|` / `R_in` check closes this loophole.

## Reference physical plausibility

- Review the reference solution for finite, process-valid dimensions, sensible finger counts, current density, matching intent, parasitics, and layout plausibility.
- This is a reference-quality review, not a submission-scoring mechanism. The verifier must not parse or score submitted `L`, `W`, `nf`, multiplicity, device counts, or passive budgets.

## Contract consistency and repository content

- `instruction.md`, starter material, hidden verifier, and reference solution must describe the same current contract.
- Every released formal task uses one positive verifier entrypoint: `tests/test.sh -> check_circuit.py -> tests/verify.py -> simulator/checks -> reward.json`. `test.sh` performs artifact handoff, the mandatory legality gate, and zero-reward fallback before invoking `verify.py` once. `verify.py` owns simulation orchestration, finite-measurement handling, acceptance, and reward/report writing.
- `runner.py`, `test_runner.py`, a separate signoff/scoring executable, a raw/CSV/JSON handoff between separate verifier programs, and a private `tests/verifier.toml` are forbidden. Put task constants in the single verifier and keep publicly meaningful limits aligned with `instruction.md`. `utils.py` may contain only shared, task-agnostic execution and result-writing helpers.
- `instruction.md` is a concise, title-free English ticket (35–65 words, no `#` headings): the goal, the deliverable and its path, the exact top-level subcircuit signature, and where the specification and local checks live. A few lines, not a full datasheet.
- `environment/starter/spec/README.md` is the single source of truth for the human-readable task title: its first line must be `# <Circuit Name> (<PDK>, <Simulator>)` in Title Case, using a concise engineering name with `<PDK>` in `{Sky130, GF180MCU, IHP SG13G2}` and `<Simulator>` in `{ngspice, Xyce, VACASK}` (no commercial part numbers, task IDs, `Specification:` prefixes, or `: specification` / `— Engineering` suffixes). Do not duplicate display titles in `instruction.md` or `task.toml`.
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
- Benchmark runs use mini-swe-agent with a 2-hour agent timeout (`[agent] timeout_sec = 7200`) and a limit of 100 steps (one model call is one step), with no cost limit. Harbor's `task.toml` has no step field, so the step limit is set when the run starts, and only this command gives a comparable run. Use Harbor 0.25.0 (`uv tool install "harbor==0.25.0"`); `<provider>/<model>` is a LiteLLM model name, and the model's API key and endpoint come from `.env` (never write a key into a command or a file in the repository). Other agents and settings are not benchmark runs.

  ```bash
  harbor run \
    --agent mini-swe-agent \
    --model '<provider>/<model>' \
    --agent-kwarg 'config={"agent": {"step_limit": 100, "cost_limit": 0}}' \
    --agent-kwarg cost_limit=0 \
    --env-file .env \
    --path <task-directory>
  ```

- Every `task.toml` must parse with the pinned upstream Harbor `harbor.models.task.config.TaskConfig`; a repository-written checker does not replace that parser. The Harbor release is 0.25.0. Validation records the exact Harbor commit and version.
- Upstream schema failures and Analog Arena policy failures are reported separately as `upstream_schema_error` and `repository_policy_error`.
- `environment/` and `tests/` are independent Docker contexts and both must build on their own. The verifier must not inherit the agent image.
- Use open-source tools and PDKs that anyone can obtain. Pinning tool or base-image versions is not required. Do not depend on a site-private server, service, or locally built image. Sky130 tasks build on the public simulator image `ghcr.io/arcadia-1/circuit-bench-sky130-ngspice`, pinned by digest in each Dockerfile.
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
- task or directory naming rules;
- a red-team pass with the full package; the shipped counterexamples are enough;
- more than 10 mutants per task, or mutants that test SPICE syntax/whitespace/parser formatting tricks;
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
