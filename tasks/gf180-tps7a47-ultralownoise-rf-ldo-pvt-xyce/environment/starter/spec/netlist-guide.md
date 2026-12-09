# GF180MCU Xyce Netlist Guide

Write `/app/circuit.spi` using plain SPICE syntax compatible with **Xyce 7.10** and the GF180MCU PDK (`sm141064.xyce`).

## Required Top-Level Subcircuit

```spice
.subckt dut vin vout en nr gnd
...
.ends dut
```

## Allowed Devices & Syntax

### 1. MOSFETs (`M` lines — NOT `X` lines)

```spice
M<name> d g s b <model> w=<W> l=<L> [m=<K>]
```

| Model | `w` Range | `l` Range | Notes |
|---|---|---|---|
| `nfet_03v3` | `0.22u .. 100u` | `0.28u .. 50u` | 3.3 V NMOS (`b` must tie to `gnd`; `<= 4.0 V` SOA) |
| `pfet_03v3` | `0.22u .. 100u` | `0.28u .. 50u` | 3.3 V PMOS (`<= 4.0 V` SOA) |
| `nfet_06v0` | `0.30u .. 100u` | `0.60u .. 50u` | 5 V/6 V NMOS (`b` must tie to `gnd`; `<= 6.6 V` SOA) |
| `pfet_06v0` | `0.30u .. 100u` | `0.50u .. 50u` | 5 V/6 V PMOS (`<= 6.6 V` SOA) |
| `nfet_06v0_nvt` | `0.80u .. 100u` | `1.80u .. 50u` | 5 V/6 V native zero-Vt NMOS (`b` must tie to `gnd`) |

Only `w`, `l`, and integer `m` (`1..10000`) are allowed on `M` lines. Do not specify `nf`, `ad`, `as`, `pd`, or `ps`.

### 2. Vertical Bipolar Transistors (`X` lines)

```spice
X<name> c b e <pnp_model> [m=<K>]
X<name> c b e s <npn_model> [m=<K>]
```

- PNP models (`c` pin 1 must tie to `gnd`): `pnp_10p00x10p00`, `pnp_05p00x05p00`, `pnp_10p00x00p42`, `pnp_05p00x00p42`
- NPN models (`s` pin 4 must tie to `gnd`): `npn_10p00x10p00`, `npn_05p00x05p00`, `npn_00p54x16p00`, `npn_00p54x08p00`, `npn_00p54x04p00`, `npn_00p54x02p00`

### 3. Poly Resistors (`X` lines)

```spice
X<name> a b sub <res_model> r_width=<W> r_length=<L> [m=<K>]
```

- Models: `ppolyf_u`, `npolyf_u`, `ppolyf_u_1k`, `ppolyf_u_2k`, `ppolyf_u_3k`
- Bounds: `1u <= r_width <= 50u`, `1u <= r_length <= 1000u`, `a != b`, `sub` must tie to `gnd`.

### 4. MIM Capacitors (`X` lines)

```spice
X<name> top bot <mim_model> c_width=<W> c_length=<L> [m=<K>]
```

- Models: `cap_mim_1f0ff` (`1.0 fF/um^2`), `cap_mim_1f5ff` (`1.5 fF/um^2`), `cap_mim_2f0ff` (`2.0 fF/um^2`)
- Bounds: `5u <= c_width, c_length <= 100u`, `top != bot`.

### 5. Local Subcircuits

Parameter-free helper `.subckt` blocks may be defined in `/app/circuit.spi` and instantiated via `X<name> <nodes> <subckt> [m=<K>]`.

## Xyce PDK Tips

- Xyce executes **one analysis per netlist** (`.dc`, `.ac`, `.tran`, or `.noise`).
- Set temperature in a testbench with `.options device temp=27`.
- Keep `.subckt dut vin vout en nr gnd` completely free of global `0` nodes; use the `gnd` pin everywhere inside `dut`.
