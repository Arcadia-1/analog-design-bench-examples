# VACASK Netlist Guide (IHP SG13G2)

`/app/circuit.sim` is checked by `signoff/check_circuit.py` before any simulation runs. Designs that fail the checker receive a score of `0`.

## File Structure

- Only `subckt ... ends` definitions and comments (`//` line comments or `/* ... */` block comments) may appear at the top level.
- No `include`, `load`, `model`, `global`, `ground`, `parameters`, `control`, `analysis`, `sweep`, `embed`, or `save` directives are permitted inside `/app/circuit.sim` (the testbench loads the PDK corner libraries).
- No `$`, `@`, single quotes, or double quotes are permitted.
- Top-level subcircuit must be named `voltage_ref` with exact port order `(vin vss vout nr en)`.
- Subcircuit hierarchy up to depth 8 is allowed; subcircuit instances take no parameters and must not reuse any PDK or simulator reserved name.
- Node `0` is disallowed inside `/app/circuit.sim`; use the `vss` port.

## Allowed PDK Devices and Parameters

Only physical IHP SG13G2 PDK cells are permitted. Ideal passive primitives (`resistor`, `capacitor`, `inductor`), ideal controlled sources (`vcvs`, `vccs`, etc.), and behavioral sources are forbidden.

| Cell | Terminals | Allowed Parameters & Ranges |
|------|-----------|-----------------------------|
| `sg13_hv_nmos` | `(d g s b)` | `w`: `0.3u..1m` (req), `l`: `0.45u..100u` (req), `ng`: `1..1000` (int), `m`: `1..100` (int) |
| `sg13_hv_pmos` | `(d g s b)` | `w`: `0.3u..1m` (req), `l`: `0.4u..100u` (req), `ng`: `1..1000` (int), `m`: `1..100` (int) |
| `sg13_lv_nmos` | `(d g s b)` | `w`: `0.15u..1m` (req), `l`: `0.13u..100u` (req), `ng`: `1..1000` (int), `m`: `1..100` (int) |
| `sg13_lv_pmos` | `(d g s b)` | `w`: `0.15u..1m` (req), `l`: `0.13u..100u` (req), `ng`: `1..1000` (int), `m`: `1..100` (int) |
| `npn13G2` | `(c b e bn)` | `nx`: `1..10` (int) |
| `npn13G2l` | `(c b e bn)` | `nx`: `1..4` (int), `le`: `1u..2.5u` |
| `npn13G2v` | `(c b e bn)` | `nx`: `1..4` (int), `le`: `1u..5u` |
| `rppd` | `(1 2 bn)` | `w`: `0.5u..1m` (req), `l`: `0.5u..1m` (req), `b`: `0..50` (int), `m`: `1..100` (int) |
| `rsil` | `(1 2 bn)` | `w`: `0.5u..1m` (req), `l`: `0.5u..1m` (req), `m`: `1..100` (int) |
| `rhigh` | `(1 2 bn)` | `w`: `0.5u..1m` (req), `l`: `0.5u..1m` (req), `b`: `0..50` (int), `m`: `1..100` (int) |
| `cap_cmim` | `(plus minus)` | `w`: `1.14u..100u` (req), `l`: `1.14u..100u` (req), `m`: `1..100` (int) |

Parameter values must be plain numeric literals with an optional SI prefix (`a`, `f`, `p`, `n`, `u`, `m`, `k`, `meg`, `M`, `G`, `T`) or scientific exponent (not both together).

## Physical Connection and Flattened Resource Rules

Checked after flattening the full hierarchy of `voltage_ref`:

1. **P-substrate tie**: The substrate terminal (`b` on `sg13_hv_nmos` and `sg13_lv_nmos`; `bn` on `npn13G2`, `npn13G2l`, `npn13G2v`, `rppd`, `rsil`, `rhigh`) must connect directly to the top-level `vss` pin.
2. **Non-shorted passives**: Two-terminal active ports (`1` and `2` on resistors; `plus` and `minus` on `cap_cmim`) must not connect to the same node.
3. **Flattened die-area and device budgets**:
   - Total MIM capacitor area `sum(w * l * m)` ≤ `133,000 µm²` (`~200 pF`)
   - Total MOS gate area `sum(w * l * m)` ≤ `50,000 µm²`
   - Total resistor body area `sum(w * l * (b + 1) * m)` ≤ `50,000 µm²`
   - Total HBT emitter count `sum(nx)` ≤ `500`
   - Total flattened leaf device instances ≤ `1,000`
