Design a transistor-level 1.2 V CML-to-CMOS converter in IHP SG13G2 using ngspice for 2.0 GHz differential clock and 4.0 Gb/s PRBS7 data across PVT.

- **Deliverable:** `/app/circuit.spi` implementing `.subckt cml_to_cmos vdd vss vinn vinp ibias out outb`.
- **Specification:** `/app/spec/README.md`.
- **Local pre-flight check:** `python3 /app/signoff/check_circuit.py /app/circuit.spi` (build your own `ngspice` testbenches for electrical verification; no pre-built testbenches are provided).
