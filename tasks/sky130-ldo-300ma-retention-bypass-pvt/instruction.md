# Design a 300 mA low-dropout regulator with retention and bypass modes

Design a transistor-level low-dropout regulator in Sky130 that turns a 1.8 V
supply into VOUT = 2 x VREF (1.2 V nominal) for loads from 5 mA to 300 mA on
a 5 to 50 nF load capacitor, biased from a 5 uA reference. Besides regulating
it has an OFF state, a retention mode that connects the output to a 0.9 V
retention supply, and a bypass mode that connects it to the 1.8 V supply.
At the conditions the specification lists for each check (a representative set
of process, supply and temperature points, loads and load capacitors across
their ranges, and mismatch at the nominal point), it must meet the signoff
limits on accuracy, dropout, supply and standby current, the bypass and
retention levels, pin currents, supply rejection, output impedance and its
peaking, noise and ripple, load transient, settling, start-up and a mode
sequence given in the specification. The topology is your choice.

- **Deliverable:** `/app/circuit.spi`, implementing
  `.subckt ldo vss vdd vddret vref ibias en ret byp vout`.
- **Specification:** `/app/spec/README.md` (interface, conditions, limits,
  measurement definitions, eligibility). Netlist syntax:
  `/opt/analog-arena/SKY130_NETLIST_GUIDE.md`.
- **Development:** the public benches in `/app/testbench/` run with ngspice.

Only `/app/circuit.spi` is graded, exactly as it is when your time ends; a
missing or empty file scores 0.
