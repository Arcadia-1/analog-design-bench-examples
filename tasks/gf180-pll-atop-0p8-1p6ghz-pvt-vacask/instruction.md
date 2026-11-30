# Design the analog top of an integer-N PLL in GF180MCU, simulated with VACASK

Design the six transistor-level blocks of an integer-N charge-pump PLL in the
GF180MCU process (3.3 V devices): bias generator, phase-frequency detector
with charge pump, on-chip loop filter, LC VCO covering 0.8 GHz to 1.6 GHz in
two bands, clock path (reference, feedback and output dividers, output
gating and drivers) and analog test block. The top level that wires the
blocks together is fixed. The blocks must meet the limits of the
specification. Some block-level checks run at process, supply (3.0 V to
3.6 V) and temperature (-40 C to 125 C) corners, as do a few full-chip runs
(band ends and VCO noise); the rest run at the typical corner. Section 6 of
the specification lists the corners of every check. The simulator is
**VACASK 0.3.4**, whose netlist language is not SPICE.

- **Deliverables:** `/app/pll_blocks.sim`, with the subcircuits `bias_gen`,
  `pfd_cp`, `loop_filter`, `vco`, `clock_path` and `analog_test` and the port
  lists given in the specification, and `/app/config.json`, with the band,
  sub-band, charge-pump and loop-filter settings you choose for each of the
  sixteen frequency points.
- **Specification:** `/app/spec/README.md` (frequencies, interface, modes,
  conditions, every check with its limit and how it is measured),
  `/app/spec/netlist-guide.md` (VACASK syntax, allowed devices and ranges) and
  `/app/spec/inductors.md` (the inductors the task supplies).
- **Development:** `/app/signoff/run_bench.py` runs any bench on your files
  the way grading does and prints every value the grader takes from it;
  `/app/signoff/pll_signoff.py` holds the benches and measurements;
  `/app/testbench/` holds example bench files; `/app/pll_atop.sim` is the
  fixed top level.

Grading is pass or fail: all checks of `/app/spec/README.md` section 6 must
pass. Only `/app/pll_blocks.sim` and `/app/config.json` are graded, exactly
as they are when your time ends; a missing or ineligible file scores 0.
