#!/usr/bin/env python3
"""Netlist pre-flight check for the IHP SG13G2 CML-to-CMOS converter:
`python3 /app/signoff/check_circuit.py /app/circuit.spi`; exits 0 when the rules in /app/spec/README.md hold, 1 otherwise."""

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ihp_netlist  # noqa: E402

TOP = "cml_to_cmos"
TOP_PINS = ("vdd", "vss", "vinn", "vinp", "ibias", "out", "outb")
GROUND_PIN = "vss"

if len(sys.argv) != 2 or sys.argv[1] in ("-h", "--help"):
    print(__doc__)
    sys.exit(0 if len(sys.argv) == 2 else 2)
try:
    ihp_netlist.check(Path(sys.argv[1]).read_text(), TOP, TOP_PINS, GROUND_PIN)
except (OSError, ihp_netlist.NetlistError) as error:
    print(f"check_circuit: FAIL: {error}")
    sys.exit(1)
print("check_circuit: OK")
