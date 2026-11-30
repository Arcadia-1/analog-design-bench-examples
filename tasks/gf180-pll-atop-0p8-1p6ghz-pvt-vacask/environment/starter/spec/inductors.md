# Kit inductors

The open GF180MCU PDK has no inductor device. The task supplies eleven fixed,
centre-tapped, symmetric octagonal spiral inductors on the 30 kÅ (3.0 µm)
aluminium top metal of the variant A stack. They are used like any other
cell: `x1 (a b ct sub) ind_sym_4n5`, with `a`, `b` the two ends, `ct` the
centre tap (it may be left on its own net) and `sub` the substrate
(`vssa` or `vssd`). They have no parameters and their geometry cannot be
changed. Each is the highest-Q layout found for its inductance within its outer
dimension.

| Cell | Turns / width / spacing / outer (µm) | L at 1.28 GHz (nH) | Q at 0.8 / 1.28 / 1.6 GHz, typical resistor corner, 27 °C | Q, slow resistor corner, 125 °C | Q, fast resistor corner, −40 °C | Self-resonance (GHz) | Planning area with keep-out (mm²) |
|---|---|---:|---|---|---|---:|---:|
| `ind_sym_1n0` | 2 / 14 / 2 / 195 | 0.99 | 5.1 / 7.4 / 8.8 | 2.9 / 4.4 / 5.2 | 8.7 / 12.2 / 14.3 | 35.9 | 0.065 |
| `ind_sym_1n5` | 2 / 22 / 2 / 292 | 1.49 | 7.5 / 10.5 / 12.3 | 4.4 / 6.3 / 7.5 | 12.4 / 17.0 / 19.5 | 21.7 | 0.124 |
| `ind_sym_2n0` | 2 / 14 / 2 / 300 | 2.01 | 6.7 / 9.7 / 11.5 | 3.7 / 5.5 / 6.7 | 11.7 / 16.4 / 19.0 | 19.3 | 0.130 |
| `ind_sym_2n5` | 3 / 8 / 2 / 199 | 2.50 | 5.0 / 7.3 / 8.7 | 2.7 / 4.1 / 5.0 | 8.6 / 12.1 / 14.1 | 17.0 | 0.067 |
| `ind_sym_3n0` | 3 / 18 / 2 / 296 | 3.00 | 7.8 / 10.6 / 12.0 | 4.7 / 6.7 / 7.7 | 12.4 / 16.3 / 18.1 | 11.5 | 0.127 |
| `ind_sym_3n5` | 3 / 24 / 4 / 371 | 3.50 | 9.1 / 12.0 / 13.2 | 5.6 / 7.7 / 8.7 | 14.0 / 17.6 / 18.9 | 10.1 | 0.186 |
| `ind_sym_4n0` | 4 / 12 / 3 / 249 | 3.99 | 6.9 / 9.4 / 10.7 | 4.0 / 5.9 / 6.9 | 10.9 / 14.4 / 16.1 | 10.7 | 0.095 |
| `ind_sym_4n5` | 4 / 16 / 3 / 298 | 4.51 | 7.9 / 10.4 / 11.5 | 4.9 / 6.8 / 7.7 | 12.0 / 15.3 / 16.7 | 8.7 | 0.128 |
| `ind_sym_5n5` | 4 / 12 / 4 / 300 | 5.50 | 7.9 / 10.8 / 12.2 | 4.5 / 6.6 / 7.6 | 12.8 / 16.8 / 18.5 | 8.5 | 0.130 |
| `ind_sym_6n5` | 4 / 18 / 4 / 380 | 6.53 | 9.6 / 12.2 / 13.0 | 5.9 / 8.0 / 8.7 | 14.7 / 17.8 / 18.3 | 6.3 | 0.194 |
| `ind_sym_8n0` | 4 / 12 / 2 / 350 | 8.05 | 8.9 / 11.8 / 12.9 | 5.1 / 7.2 / 8.2 | 14.5 / 18.4 / 19.5 | 5.3 | 0.168 |

Q is for a differential excitation between `a` and `b`.

## What the model contains

Each inductor is a lumped network of VACASK built-in inductors with mutual
coupling and PDK default resistors and capacitors:

- two half windings with mutual coupling;
- series resistance that rises with frequency (skin and proximity effect) as
  a four-section R‖L ladder in each half, fitted from 0.3 to 4 GHz;
- oxide capacitance from both ends and from the centre tap to a substrate
  R‖C, and winding-to-winding capacitance.

Every resistor generates thermal noise at its actual value. The metal
resistances follow the resistor corner of the bench and the temperature:
they scale with `rsh_tm30k` (9.5 mΩ/square typical, 14 slow, 6 fast, from the
PDK's `res_tt.lib` / `res_ss.lib` / `res_ff.lib`) and with
1 + 3.86e-3 ΔT + 1.51e-6 ΔT², ΔT measured from 25 °C. This is what moves Q
between the rows of the table: the loss of the tank roughly doubles from the
typical corner at 27 °C to the slow corner at 125 °C.

## Where the numbers come from

Inductance and frequency-dependent resistance come from a filament
(partial-inductance) field solution of the layout; capacitances from the
metal stack of the GF180MCU interconnect specification (top metal 3.0 µm
thick, 3.78 µm above the silicon, oxide permittivity 4.0); the sheet
resistance and its temperature coefficients from the PDK's own top-metal
resistor `tm30k`. The substrate resistivity is not published for this
process and is assumed to be 10 Ω·cm; between 5 and 20 Ω·cm it changes Q by
less than 4 % below 1.6 GHz.

These are models for this task, not foundry-qualified devices: no silicon
or 3-D field-solver reference exists for them. The estimated accuracy is
±5 % for the inductance and ±15 % for Q at a given sheet resistance. A
simulation with them does not replace an electromagnetic or post-layout
verification.
