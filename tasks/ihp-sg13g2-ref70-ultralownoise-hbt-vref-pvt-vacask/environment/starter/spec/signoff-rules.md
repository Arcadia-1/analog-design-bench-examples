# Signoff Rules (Safe Operating Area & Junction Bias)

Every flattened PDK active device in `voltage_ref` is checked at every operating point (`tc`, `line`, `off`, `l0`, `lp`, `ln`, `target`) and every transient time step (`tr_0p`, `tr_100p`, `tr_10n`, `tr_1u`, `tr_cold`, `tr_en`, `tr_off`) across all corners, supplies, temperatures, and loads. Any violation fails both `quiescent_power_and_soa` and the `signoff_rules` gate and sets final reward to `0`.

## MOSFET Voltage Limits

| Device Family | DC / Steady-State Limit | Transient Limit (`1.10×`) | Checked Terminal Pairs |
|---------------|-------------------------|---------------------------|------------------------|
| `sg13_hv_nmos`, `sg13_hv_pmos` | `3.63 V` | `3.993 V` | `|Vgs|`, `|Vgd|`, `|Vds|`, `|Vgb|`, `|Vdb|`, `|Vsb|`, and `|Vb|` (PMOS n-well) |
| `sg13_lv_nmos`, `sg13_lv_pmos` | `1.32 V` | `1.452 V` | `|Vgs|`, `|Vgd|`, `|Vds|`, `|Vgb|`, `|Vdb|`, `|Vsb|`, and `|Vb|` (PMOS n-well) |

## MOSFET DC Junction Forward Bias

At every DC operating point, source-bulk, drain-bulk, and PMOS n-well-to-substrate p-n junctions must not forward bias beyond `0.40 V`:
- NMOS: `Vb - Vs ≤ 0.40 V` and `Vb - Vd ≤ 0.40 V`
- PMOS: `Vs - Vb ≤ 0.40 V`, `Vd - Vb ≤ 0.40 V`, and `-Vb ≤ 0.40 V`

## SiGe HBT Voltage Limits

Checked at every DC operating point and every transient time step:

| Device | `|Vbe|` max | `|Vbc|` max | `|Vce|` max |
|--------|-------------|-------------|-------------|
| `npn13G2` | `1.60 V` | `5.10 V` | `1.60 V` |
| `npn13G2l` | `1.60 V` | `5.10 V` | `1.60 V` |
| `npn13G2v` | `1.60 V` | `7.00 V` | `2.20 V` |

A numeric tolerance of `1 mV` is applied when comparing simulated voltages against these limits.
