# Analog Design Bench: example tasks

Four example harbor tasks, each a model for writing a new Analog Design Bench task. 
An agent designs an analog circuit in `/app/circuit.spi` (or `/app/circuit.sim` for VACASK); a hidden verifier scores it. 
Each task directory is self-contained. 
The rules are in [`TASK_QUALITY_STANDARD.md`](TASK_QUALITY_STANDARD.md); common bugs and anti-cheat lessons are in [`TASK_PITFALLS_GUIDE.md`](TASK_PITFALLS_GUIDE.md); a copy-pasteable `L1/L2/L3` review prompt is in [`TASK_QC_PROMPT.md`](TASK_QC_PROMPT.md).

| Task | PDK | Simulator | Template / Suite Notes |
| --- | --- | --- | --- |
| `gf180-tps7a47-ultralownoise-rf-ldo-pvt-xyce` | GF180MCU | Xyce | **Canonical V3 template**: `starter/signoff/`, pure-PDK + `.op`/`.ac`/`.noise` SOA, 9 mutants |
| `ihp-sg13g2-ref70-ultralownoise-hbt-vref-pvt-vacask` | IHP SG13G2 | VACASK | **Canonical V3 template**: `starter/signoff/`, pure-PDK + HBT/MOS SOA, 10 mutants |
| `ihp-sg13g2-ctle-28g-nrz-tunable-ac-termination-pvt` | IHP SG13G2 | ngspice | `starter/signoff/`, pure-PDK + device SOA; retains larger 20-mutant electrical suite |
| `sky130-fd-opamp-cmfb-pvt` | Sky130 | ngspice | Flagship 24-check op-amp with bounded ideal R/C (`node_rules.py`, 10 MΩ / 50 MΩ, 100 pF / 200 pF) and 25 electrical mutants |

> **Guidance for new tasks:** Copy the streamlined V3 layout (`starter/signoff/`, `tests/benches/`, `5–10` focused physical mutants, pure-PDK device-level SOA) from `gf180-tps7a47-ultralownoise-rf-ldo-pvt-xyce` or `ihp-sg13g2-ref70-ultralownoise-hbt-vref-pvt-vacask`. The two older flagship tasks (`sky130-fd-opamp-cmfb-pvt` and `ihp-sg13g2-ctle-28g-nrz-tunable-ac-termination-pvt`) retain their larger electrical regression suites (with syntax-trick mutants removed) and `sky130-fd-opamp-cmfb-pvt` intentionally allows bounded ideal R/C because its 2-stage Miller alternative uses 10 MΩ CMFB sensing resistors.

## Run

With Harbor 0.25.0 (`uv tool install "harbor==0.25.0"`) and Docker. The
reference must score 1 and the untouched starter 0:

```bash
harbor run --agent oracle --path tasks/<task>
harbor run --agent nop --path tasks/<task>
```

A benchmark run: mini-swe-agent, 100 steps, no cost limit, API key and endpoint
in `.env`:

```bash
harbor run --agent mini-swe-agent --model '<provider>/<model>' \
  --agent-kwarg 'config={"agent": {"step_limit": 100, "cost_limit": 0}}' \
  --agent-kwarg cost_limit=0 --env-file .env --path tasks/<task>
```

## License

Copyright (c) 2026 Arcadia-1. All rights reserved. No license is granted: this
repository may be copied, run, modified or used to write new tasks only by
people Arcadia-1 has authorized, for the purposes it has authorized.
