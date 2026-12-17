# Analog Design Bench: Example Tasks

Four canonical Harbor 1.3 analog IC design tasks covering all three open PDKs and all three simulators.
An agent designs a transistor-level circuit in `/app/circuit.spi` (or `/app/circuit.sim` for VACASK) from a self-contained spec, runs static pre-flight checks, writes its own verification testbenches, and is graded by an isolated hidden verifier.

Read **[`TASK_QUALITY_STANDARD.md`](TASK_QUALITY_STANDARD.md)** before authoring or reviewing a new task (all quality rules, anti-cheat/SOA/verifier pitfalls, Harbor packaging rules, and a copy-paste QC prompt live in that single file).

> **Note on bundled templates:** The four packages under `tasks/` remain on the prior pre-freeze snapshot (shipping `signoff/check_circuit.py` and `µm²` sub-budgets). New flagship tasks must follow the latest standard in `TASK_QUALITY_STANDARD.md` (zero public `.py` checkers, title-free `spec/README.md`, single hidden `mm²` layout-planning area limit `<= 2.0×` ref, clean integer power `< 1.5×` ref, and performance-gated `[0, 1]` PA scoring).

## Canonical Templates (Pure PDK, Zero Public Benches)

| Task | PDK | Simulator | Domain | Highlights |
| --- | --- | --- | --- | --- |
| `sky130-isscc2008-current-feedback-instrumentation-ampli-pvt` | Sky130 | ngspice | Precision CFIA | Pure PDK, MOS/R/C area caps (`<= 30,000 um²`), 16-seed Pelgrom MC, wideband PSRR, `Re(Z_out) > 0`, `chmod -R a+rX /opt/analog-arena` |
| `gf180-tps7a47-ultralownoise-rf-ldo-pvt-xyce` | GF180MCU | Xyce | Ultra-Low-Noise RF LDO | Pure PDK, paired `.op`/`.ac`/`.noise` SOA, area/cap caps, fast-charge startup |
| `ihp-sg13g2-ref70-ultralownoise-hbt-vref-pvt-vacask` | IHP SG13G2 | VACASK | HBT Bandgap VREF | Pure PDK, VACASK `.sim` single-pass comment checker, HBT/MOS SOA, `C_NR` noise reduction |
| `ihp-sg13g2-cml-to-cmos-converter-pvt` | IHP SG13G2 | ngspice | 4 Gb/s CML-to-CMOS | Pure PDK, 30-point PVT bounding box, PRBS7 eye/DDJ, anti-reservoir power metering, 2 alts |

## Package Layout

```text
tasks/<pdk>-<circuit>-<scope>[-xyce|-vacask]/
├── instruction.md                   # title-free English work order (35–65 words)
├── task.toml                        # Harbor 1.3 contract (7200 s agent / 3600 s verifier, no-network)
├── environment/
│   ├── Dockerfile                   # offline, user `agent` (uid 1000), no apt-get / git init
│   ├── analog-arena/                # (Sky130 only) shared checker + SKY130_NETLIST_GUIDE.md
│   └── starter/
│       ├── circuit.{spi,sim}        # empty top-level .subckt skeleton
│       ├── spec/README.md           # single self-contained spec, fixtures, PDK paths & SOA rules
│       └── signoff/check_circuit.py # static legality/budget checker only (no tb_* / run_bench.py)
├── solution/                        # reference circuit + solve.sh (scores 1.0)
└── tests/                           # independent verifier Dockerfile, 3300 s test.sh, verify.py,
                                     # hidden benches/, >=1 alts/ (score 1.0), 5–10 mutants/ (score 0.0)
```

## Pinned Simulator Base Images

Build offline directly from one of these pinned `Arcadia-1/circuit-bench-toolchains` digests (Sky130 tasks must add `RUN chmod -R a+rX /opt/analog-arena`):

| Toolchain | Task ID | Pinned Digest |
| --- | --- | --- |
| Sky130 / ngspice 47 | `sky130-*` | `ghcr.io/arcadia-1/circuit-bench-sky130-ngspice@sha256:ab4433f6ff4c26dd1730eddb663e5efe8fbb2a7832a637164d079655fa91fddc` |
| GF180MCU / ngspice 47 | `gf180-*` | `ghcr.io/arcadia-1/circuit-bench-gf180-ngspice@sha256:97eaed51395fdbcf7db592fa6ca65dbbc8b04217fb75806c80f5eff4aee3c242` |
| GF180MCU / Xyce 7.10 | `gf180-*-xyce` | `ghcr.io/arcadia-1/circuit-bench-gf180-xyce@sha256:75603bfe5b5e76b955d7bfa0c6b5916ca477541ba9310175f6a9a6767dd85aef` |
| GF180MCU / VACASK 0.3.4 | `gf180-*-vacask` | `ghcr.io/arcadia-1/circuit-bench-gf180-vacask@sha256:dc4816c33a5a84e6eec00287c31a05cda17dea42c0d16db2b1acd93b71353986` |
| IHP SG13G2 / ngspice 46 | `ihp-sg13g2-*` | `ghcr.io/arcadia-1/circuit-bench-ihp-sg13g2-ngspice@sha256:9bce514e0772a72ac5db6c59b6de7de5fad40623bcc1b3571f35838018377463` |
| IHP SG13G2 / Xyce 7.10 | `ihp-sg13g2-*-xyce` | `ghcr.io/arcadia-1/circuit-bench-ihp-sg13g2-xyce@sha256:f61ef48ed111cf7191b3752cb2d3cbc6c34c17b3d8cffc37b5c44eb85d7b0123` |
| IHP SG13G2 / VACASK 0.3.4 | `ihp-sg13g2-*-vacask` | `ghcr.io/arcadia-1/circuit-bench-ihp-sg13g2-vacask@sha256:9d65201c47f5682971b2eea90994d79739011ba32a3e7eccce5a64897df9f561` |

## Validate with Harbor

Install `harbor==0.25.0` (`uv tool install "harbor==0.25.0"`). Every task must pass `oracle == 1.0`, `nop == 0.0`, all `tests/alts/* == 1.0`, and all `tests/mutants/* == 0.0`:

```bash
harbor run --agent oracle --path tasks/<task>
harbor run --agent nop --path tasks/<task>
```

Task packages are **agent-agnostic**: they define only the Harbor contract, resource limits, and timeouts (`7200 s` agent / `3600 s` verifier), never a specific agent CLI or step cap.

## License

Copyright (c) 2026 Arcadia-1. All rights reserved. No license is granted: this
repository may be copied, run, modified or used to write new tasks only by
people Arcadia-1 has authorized, for the purposes it has authorized.
