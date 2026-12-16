Design a transistor-level ultra-low-noise curvature-compensated SiGe HBT bandgap voltage reference (1.250 V) in IHP SG13G2 using **VACASK 0.3.4 (non-SPICE netlist syntax)**.

- **Deliverable:** `/app/circuit.sim` implementing `subckt voltage_ref (vin vss vout nr en)`.
- **Specification:** `/app/spec/README.md`.
- **Local pre-flight check:** `python3 /app/signoff/check_circuit.py /app/circuit.sim --require-subcircuit voltage_ref vin vss vout nr en` (write and run your own VACASK testbenches for electrical verification).
