Design an active, fully differential 28 Gb/s NRZ continuous-time linear equalizer (CTLE) with 50 ohm input termination and 2-bit gain/peak control in IHP SG13G2 using ngspice.

- **Deliverable:** `/app/circuit.spi` implementing `.subckt ctle_28g vss vdd iref vocm vinp vinn gain_b0 gain_b1 peak_b0 peak_b1 voutp voutn`.
- **Specification:** `/app/spec/README.md`, `/app/spec/netlist-guide.md`, and `/app/spec/signoff-rules.md`.
- **Local check:** `/app/signoff/check_circuit.py`, `/app/signoff/run_bench.py`, and `/app/testbench/`.
