Design a transistor-level 3.30 V / 100 mA ultra-low-noise RF LDO in GF180MCU using Xyce.

- **Deliverable:** `/app/circuit.spi` implementing `.subckt dut vin vout en nr gnd`.
- **Specification:** `/app/spec/README.md`.
- **Local check:** `python3 /app/signoff/check_circuit.py /app/circuit.spi --require-subcircuit dut vin vout en nr gnd` (build your own `Xyce` testbenches for electrical verification; no pre-built testbenches are provided).
