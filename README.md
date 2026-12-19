# Analog Design Bench: Example Tasks

Four finalized Harbor 1.3 flagship analog IC design tasks covering all three open PDKs and all three simulators (synced verbatim from the frozen V3 release).
An agent designs a transistor-level circuit in `/app/circuit.spi` (or `/app/circuit.sim` for VACASK) from a self-contained spec, authors and runs its own local verification testbenches, and is graded by an isolated hidden verifier with unified `mm²` layout-planning area budgeting and performance-gated `[0, 1]` PPA Score (plus uncapped PPA Score `>= 1.0` on passing designs).

Read **[`TASK_QUALITY_STANDARD.md`](TASK_QUALITY_STANDARD.md)** before authoring or reviewing a new task (all quality rules, anti-cheat/SOA/verifier pitfalls, Harbor packaging rules, and a copy-paste QC prompt live in that single file).

## Canonical Templates (Pure PDK, Zero Public Benches or Checkers)

| Task | PDK | Simulator | Domain | Highlights |
| --- | --- | --- | --- | --- |
| `sky130-tlv3691-0p9v-nanopower-comparator-pvt` | Sky130 | ngspice 47 | 0.9 V Nanopower Comparator | Pure PDK, `<= 0.008 mm²` layout area (`3×` MOS / `2×` R&C), `<= 150 nA` PVT quiescent current, static hysteresis + Pelgrom MC, structured `power_metrics.json`, 1 alt + 10 mutants |
| `gf180-dual-supply-canfd-bus-transceiver-pvt-xyce` | GF180MCU | Xyce 7.10 | Dual-Supply CAN FD Transceiver | Pure PDK, 5 Mb/s CAN FD + wake filter + fault recovery, `<= 0.05 mm²` layout area, `<= 250 mW` power, structured `power_metrics.json`, 1 alt + 13 mutants |
| `ihp-sg13g2-ths4521-lowpower-wideband-fda-pvt-vacask` | IHP SG13G2 | VACASK 0.3.4 | Low-Power Wideband FDA | Pure PDK VACASK `.sim`, NRI/RRO + continuous-time VOCM + power-down, HBT/MOS SOA, `<= 0.06 mm²` layout area, `<= 1.6 mA` PVT current, structured `power_metrics.json`, 10 mutants |
| `ihp-sg13g2-sar-adc-7bit-300msps-pvt-mc` | IHP SG13G2 | ngspice 46 | 300 MS/s 7-bit SAR ADC | Pure PDK + 84-cell `sg13g2_*` standard-cell area model (`<= 0.002 mm²`), `<= 2 mW` power, coherent FFT ENOB/SFDR + Pelgrom MC, structured `power_metrics.json`, 1 alt + 9 mutants |

## Package Layout

```text
tasks/<pdk>-<circuit>-<scope>[-xyce|-vacask]/
├── instruction.md                   # title-free English work order (35–65 words)
├── task.toml                        # Harbor 1.3 contract (7200 s agent / 3600 s verifier, no-network)
├── environment/
│   ├── Dockerfile                   # offline, user `agent` (uid 1000), no apt-get / git init
│   └── starter/
│       ├── circuit.{spi,sim}        # empty top-level .subckt skeleton
│       └── spec/README.md           # title-free self-contained spec, fixtures, PDK paths, area/power budgets & Scoring section (zero public .py scripts)
├── solution/                        # reference circuit + solve.sh (scores reward=1, PPA Score=1.0)
└── tests/                           # independent verifier Dockerfile, 3300 s test.sh (with PPA Score + uncapped scorer),
                                     # pa_config.json, layout_area_v3.py, hidden check_circuit.py, verify.py (emits power_metrics.json),
                                     # hidden benches/, optional alts/ (0–1 alt, score 1.0), 5–13 mutants/ (score 0.0)
```

## Pinned Simulator Base Images

Build offline directly from one of these pinned `Arcadia-1/circuit-bench-toolchains` digests:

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
