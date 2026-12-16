# Analog Design Bench: Example Tasks (V3 Zero-Bench Standard)

Four canonical Harbor 1.3 example tasks covering all three open PDKs and all three supported circuit simulators.
An agent designs a transistor-level analog circuit in `/app/circuit.spi` (or `/app/circuit.sim` for VACASK) from a self-contained specification, runs static pre-flight checks, writes its own verification testbenches against the container simulator/PDK, and is graded by an isolated hidden verifier.

Read these companion documents before authoring or reviewing a new task:

- [`TASK_QUALITY_STANDARD.md`](TASK_QUALITY_STANDARD.md) — authoritative quality checklist, Four-Gate Sufficiency anti-cheat boundary, zero-public-bench contract, and Harbor 1.3 packaging rules.
- [`TASK_PITFALLS_GUIDE.md`](TASK_PITFALLS_GUIDE.md) — concrete catalog of recurring parser, SOA, anti-cheat, fairness, and packaging bugs.
- [`TASK_QC_PROMPT.md`](TASK_QC_PROMPT.md) — copy-pasteable `L1 / L2 / L3` quality-control review prompt.

## Canonical V3 Templates

Every example below follows the current **zero-public-bench, pure-PDK V3 standard** (no pre-built electrical testbenches in `/app`, single self-contained `spec/README.md`, explicit silicon/passive budgets, device-level SOA, `10` focused mutants, and `1–2` heterogeneous alternative solutions):

| Task | PDK | Simulator | Circuit Domain | Highlights |
| --- | --- | --- | --- | --- |
| `sky130-isscc2008-current-feedback-instrumentation-ampli-pvt` | Sky130 | ngspice | Precision CFIA | Pure PDK, explicit MOS/R/C area budgets (`<= 30,000 um²`), 16-seed Pelgrom MC, wideband PSRR, `Re(Z_out) > 0`, Sky130 `chmod -R a+rX /opt/analog-arena` |
| `gf180-tps7a47-ultralownoise-rf-ldo-pvt-xyce` | GF180MCU | Xyce | Ultra-Low-Noise RF LDO | Pure PDK, paired `.op`/`.ac`/`.noise` SOA, area/cap budgets, fast-charge startup, 10 mutants |
| `ihp-sg13g2-ref70-ultralownoise-hbt-vref-pvt-vacask` | IHP SG13G2 | VACASK | Ultra-Low-Noise HBT Bandgap VREF | Pure PDK, VACASK `.sim` syntax & single-pass comment checker, HBT/MOS SOA, `C_NR` noise reduction |
| `ihp-sg13g2-cml-to-cmos-converter-pvt` | IHP SG13G2 | ngspice | 2 GHz / 4 Gb/s CML-to-CMOS | Pure PDK (zero ideal R/C/L), 30-point PVT bounding box, PRBS7 eye/DDJ, anti-reservoir power metering, 2 alts |

## Standard Package Layout

```text
tasks/<pdk>-<circuit>-<scope>[-xyce|-vacask]/
├── instruction.md                   # concise, title-free English work order (35–65 words)
├── task.toml                        # Harbor 1.3 contract (7200 s agent / 3600 s verifier, no-network)
├── environment/
│   ├── Dockerfile                   # offline image, unprivileged user `agent` (uid 1000), no `apt-get`/`git init`
│   ├── analog-arena/                # (Sky130 tasks only) shared checker + SKY130_NETLIST_GUIDE.md
│   └── starter/
│       ├── circuit.spi              # (or circuit.sim for VACASK) empty top-level .subckt skeleton
│       ├── spec/README.md           # single self-contained specification, fixtures, PDK paths & SOA rules
│       └── signoff/check_circuit.py # static pre-flight legality & silicon-budget checker only (no tb_* / run_bench.py)
├── solution/
│   ├── circuit.spi                  # (or circuit.sim) verified reference design (scores 1.0)
│   └── solve.sh                     # copies reference to /app/circuit.{spi,sim}
└── tests/
    ├── Dockerfile                   # independent verifier context (never copies alts/ or mutants/)
    ├── test.sh                      # starts with the uniform 3300 s grading-budget supervisor prologue
    ├── verify.py                    # full PVT / MC / SOA verifier -> flat numeric /logs/verifier/reward.json
    ├── benches/                     # hidden SPICE/Xyce/VACASK testbench templates
    ├── alts/                        # >= 1 heterogeneous passing design (all must score 1.0)
    └── mutants/                     # 5–10 focused failing mutants covering every scored check + SOA/pre-sim (all score 0.0)
```

## Pinned Simulator Base Images

New tasks must build offline directly from one of the pinned `Arcadia-1/circuit-bench-toolchains` images below (do not run `apt-get` or `git init` in `Dockerfile`):

| Toolchain | Task ID Convention | Pinned Base Image |
| --- | --- | --- |
| Sky130 + ngspice 47 | `sky130-*` | `ghcr.io/arcadia-1/circuit-bench-sky130-ngspice@sha256:ab4433f6ff4c26dd1730eddb663e5efe8fbb2a7832a637164d079655fa91fddc` |
| GF180MCU + ngspice 47 | `gf180-*` | `ghcr.io/arcadia-1/circuit-bench-gf180-ngspice@sha256:97eaed51395fdbcf7db592fa6ca65dbbc8b04217fb75806c80f5eff4aee3c242` |
| GF180MCU + Xyce 7.10 | `gf180-*-xyce` | `ghcr.io/arcadia-1/circuit-bench-gf180-xyce@sha256:75603bfe5b5e76b955d7bfa0c6b5916ca477541ba9310175f6a9a6767dd85aef` |
| GF180MCU + VACASK 0.3.4 | `gf180-*-vacask` | `ghcr.io/arcadia-1/circuit-bench-gf180-vacask@sha256:dc4816c33a5a84e6eec00287c31a05cda17dea42c0d16db2b1acd93b71353986` |
| IHP SG13G2 + ngspice 46 | `ihp-sg13g2-*` | `ghcr.io/arcadia-1/circuit-bench-ihp-sg13g2-ngspice@sha256:9bce514e0772a72ac5db6c59b6de7de5fad40623bcc1b3571f35838018377463` |
| IHP SG13G2 + Xyce 7.10 | `ihp-sg13g2-*-xyce` | `ghcr.io/arcadia-1/circuit-bench-ihp-sg13g2-xyce@sha256:f61ef48ed111cf7191b3752cb2d3cbc6c34c17b3d8cffc37b5c44eb85d7b0123` |
| IHP SG13G2 + VACASK 0.3.4 | `ihp-sg13g2-*-vacask` | `ghcr.io/arcadia-1/circuit-bench-ihp-sg13g2-vacask@sha256:9d65201c47f5682971b2eea90994d79739011ba32a3e7eccce5a64897df9f561` |

> **Sky130 permission note:** Always include `RUN chmod -R a+rX /opt/analog-arena` after `COPY analog-arena/ /opt/analog-arena/` so host `umask 077` packing never blocks the unprivileged `agent` user from reading `/opt/analog-arena`.

## Validate with Harbor

Install the pinned Harbor release (`uv tool install "harbor==0.25.0"`) with Docker. Every task package must pass `oracle == 1.0`, `nop == 0.0`, all `tests/alts/* == 1.0`, and all `tests/mutants/* == 0.0`:

```bash
harbor run --agent oracle --path tasks/<task>
harbor run --agent nop --path tasks/<task>
```

Evaluation harnesses are **agent-agnostic**: task packages specify only the Harbor contract, container limits, and timeouts (`7200 s` agent / `3600 s` verifier) and do not bind evaluation runs to any particular agent CLI or step cap.

## License

Copyright (c) 2026 Arcadia-1. All rights reserved. No license is granted: this
repository may be copied, run, modified or used to write new tasks only by
people Arcadia-1 has authorized, for the purposes it has authorized.
