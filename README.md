# Analog Design Bench: Example Tasks

Four finalized Harbor 1.3 analog IC design tasks covering Sky130, GF180MCU, and IHP SG13G2 across ngspice, Xyce, and VACASK.

Read **[`TASK_QUALITY_STANDARD.md`](TASK_QUALITY_STANDARD.md)** and the 60-item **[`TASK_PITFALLS_CHECKLIST.md`](TASK_PITFALLS_CHECKLIST.md)** before authoring or reviewing a new task.

## Tasks

| Task | PDK | Simulator | Circuit |
| --- | --- | --- | --- |
| [`sky130-tlv3691-0p9v-nanopower-comparator-pvt`](tasks/sky130-tlv3691-0p9v-nanopower-comparator-pvt) | Sky130 | ngspice 47 | 0.9 V Nanopower Comparator |
| [`gf180-dual-supply-canfd-bus-transceiver-pvt-xyce`](tasks/gf180-dual-supply-canfd-bus-transceiver-pvt-xyce) | GF180MCU | Xyce 7.10 | Dual-Supply CAN FD Transceiver |
| [`ihp-sg13g2-ths4521-lowpower-wideband-fda-pvt-vacask`](tasks/ihp-sg13g2-ths4521-lowpower-wideband-fda-pvt-vacask) | IHP SG13G2 | VACASK 0.3.4 | Low-Power Wideband FDA |
| [`ihp-sg13g2-sar-adc-7bit-300msps-pvt-mc`](tasks/ihp-sg13g2-sar-adc-7bit-300msps-pvt-mc) | IHP SG13G2 | ngspice 46 | 300 MS/s 7-bit SAR ADC |

Pinned simulator base images come from [`Arcadia-1/circuit-bench-toolchains`](https://github.com/Arcadia-1/circuit-bench-toolchains/blob/main/images.lock.json).

## Quick Start

```bash
uv tool install "harbor==0.25.0"
harbor run --agent oracle --path tasks/<task>
harbor run --agent nop --path tasks/<task>
```

## License

Copyright (c) 2026 Arcadia-1. All rights reserved. No license is granted: this
repository may be copied, run, modified or used to write new tasks only by
people Arcadia-1 has authorized, for the purposes it has authorized.
