This document is the complete public contract: interface, electrical requirements, measurement definitions, VACASK netlist syntax, allowed PDK devices, and flattened resource budgets.

## Interface

Deliver `/app/circuit.sim` containing a self-biased transistor-level VACASK subcircuit with exact name and port order:

```
subckt fda (vdd vss inp inm vocm pd outp outn)
```

| Pin | Function | Operating Convention |
|---|---|---|
| `vdd`, `vss` | Power supply rails | Single-supply operation across `2.7 V`, `3.3 V` (nominal), and `3.6 V`. `vss` is ground / p-substrate. No external bias pin is provided: the amplifier must be completely self-biased and start cleanly from zero initial state. |
| `inp`, `inm` | Differential inputs | Non-inverting differential polarity: `Vod = v(outp) - v(outn) = +A_OL * (v(inp) - v(inm))`. Negative-rail-input (NRI) common-mode range down to `vss` (`0 V`). High-impedance inputs driven through finite source resistance and metered on every bench. |
| `vocm` | Output common-mode reference | Continuous-time common-mode feedback holds `Vocm = (v(outp) + v(outn)) / 2` equal to the pre-resistor source voltage applied through `1 kOhm` across `1.0 V` to `vdd - 1.0 V`. High-impedance input (metered). |
| `pd` | Active-low power-down | Driven through `1 kOhm` (metered). `v(pd) <= 0.7 V` (`V_IL`) disables the amplifier into low-power high-Z shutdown; `v(pd) >= 2.1 V` (`V_IH`) enables normal active operation. |
| `outp`, `outn` | Rail-to-rail differential outputs | Drive a `1 kOhm` differential load in parallel with `2 pF/side` to `vss` (plus `2.1 pF / 1.9 pF` load asymmetry on closed-loop AC and `5 pF/side` capacitive CMFB loading on VOCM AC). |

## PVT Verification Matrix

Process corner sets (`CORNERS`):
- `tt`: `mos_tt`, `hbt_typ`, `res_typ`, `cap_typ`
- `ss`: `mos_ss`, `hbt_wcs`, `res_wcs`, `cap_wcs`
- `ff`: `mos_ff`, `hbt_bcs`, `res_bcs`, `cap_bcs`
- `sf`: `mos_sf`, `hbt_typ`, `res_typ`, `cap_typ`
- `fs`: `mos_fs`, `hbt_typ`, `res_typ`, `cap_typ`

Nominal point: `tt / 3.3 V / 27 °C`.

- **Complete 45-point Cartesian PVT grid** (`tb_ol`, `tb_cl`, `tb_rro`): all 5 process corners × all 3 supplies (`2.7 V`, `3.3 V`, `3.6 V`) × all 3 temperatures (`-40 °C`, `27 °C`, `125 °C`) = **45 unique PVT points**.
- **Representative 9-point PVT extremes grid** (`tb_thd`, `tb_tran`): `(tt, 3.3 V, 27 °C)`, `(tt, 2.7 V, 27 °C)`, `(tt, 3.6 V, 27 °C)`, `(ss, 2.7 V, 125 °C)`, `(ss, 2.7 V, -40 °C)`, `(ff, 3.6 V, 125 °C)`, `(ff, 3.6 V, -40 °C)`, `(sf, 2.7 V, 125 °C)`, and `(fs, 3.6 V, -40 °C)`.

## Graded Checks (11 Electrical Checks + Mandatory `signoff_rules` Gate)

Final reward is `1` if and only if `/app/circuit.sim` satisfies all netlist legality and budget rules, all `signoff_rules` checks, and all 11 electrical checks below; otherwise reward is `0`.

Mandatory `signoff_rules` SOA and junction limits (`1 mV` numerical tolerance across all DC points and transient samples):
- `sg13_lv_nmos`, `sg13_lv_pmos`: `|Vgs|, |Vgd|, |Vds| <= 1.32 V` DC (`<= 1.452 V` transient with `1.10x` allowance).
- `sg13_hv_nmos`, `sg13_hv_pmos`: `|Vgs|, |Vgd|, |Vds| <= 3.63 V` DC (`<= 3.993 V` transient with `1.10x` allowance).
- `npn13G2`, `npn13G2l`: `(|Vbe|, |Vbc|, |Vce|) <= (1.6 V, 5.1 V, 1.6 V)` (DC & transient; no `1.10x` allowance).
- `npn13G2v`: `(|Vbe|, |Vbc|, |Vce|) <= (1.6 V, 7.0 V, 2.2 V)` (DC & transient; no `1.10x` allowance).
- MOS source-bulk, drain-bulk, and PMOS n-well-to-substrate (`v(0) - v(b)`) pn-junction forward bias: `<= 0.40 V` at every DC operating point and every transient time step with `t >= 250 ns`.

### AC Performance

| # | Check | Nominal (`tt / 3.3 V / 27 °C`) | Full Declared PVT Grid |
|---|---|---|---|
| 1 | `closed_loop_bw_balance` | `G = 1` SE-to-diff: `\|G_CL(10 kHz)\| <= 0.15 dB`, `BW_CL >= 95 MHz`, `BW_0.1dB >= 12 MHz`, peaking `<= 2.5 dB`, output balance `<= -50 dB` (`100 kHz`) & `<= -40 dB` (`1 MHz`) | `\|G_CL\| <= 0.15 dB`, `BW_CL >= 55 MHz`, `BW_0.1dB >= 6 MHz`, peaking `<= 3.0 dB`, output balance `<= -42 dB` (`100 kHz`) & `<= -32 dB` (`1 MHz`) with `2.1 pF / 1.9 pF` load asymmetry (45 PVT) |
| 2 | `harmonic_distortion` | SE-to-diff `G = 1`, `2.0 Vppd` at `250 kHz` into `1 kOhm \|\| 2 pF/side`: `V_fund >= 0.94 Vpk`, `HD2 <= -75 dBc`, `HD3 <= -62 dBc`, `THD <= -60 dBc` | `V_fund >= 0.94 Vpk`, `HD2 <= -70 dBc`, `HD3 <= -55 dBc`, `THD <= -54 dBc` (9 PVT extremes) |
| 3 | `slew_and_settling` | Cold-start from `0 V` (all pins) `<= 2.0 us` + OP consistency (`dIQ <= 5% + 10 uA`, `dVod/dVcm <= 5 mV`); `2.0 V` diff step `20–80%` `SR >= 150 V/us`, `0.1%` (`±2 mV`) settle `<= 120 ns`; `±0.30 V` `vocm` step (`±10 mV`) settle `<= 150 ns` | Cold-start `<= 2.0 us` + OP consistency; `SR >= 100 V/us`, `0.1%` diff settle `<= 200 ns` (`\|err_end\| <= 2 mV`); `vocm` step `<= 250 ns` (`\|err_end\| <= 10 mV`) (9 PVT extremes) |
| 4 | `gbw_and_stability` | Mid-CM & NRI: `UGB >= 110 MHz`, `PM >= 50°`, `HFP (2*UGB..2 GHz) <= -3 dB` | Mid-CM & NRI: `UGB >= 70 MHz`, `PM >= 45°`, `HFP <= -3 dB` (45 PVT) |

### DC Performance

| # | Check | Nominal (`tt / 3.3 V / 27 °C`) | Full Declared PVT Grid |
|---|---|---|---|
| 5 | `open_loop_gain_nri` | Mid-CM `A_OL >= 85 dB`, NRI (`Vcm_in = 0 V`) `A_OL >= 80 dB`, non-inverting polarity (`-140° <= ph(100 kHz) <= -40°`) | Mid-CM `A_OL >= 78 dB`, NRI `A_OL >= 72 dB`, non-inverting polarity (45 PVT) |
| 6 | `mismatch_mc` | `12` TT Pelgrom mismatch dies (`tt`, `3.3 V`, `27 °C`): input-referred `\|Vos\| <= 25 mV`, `\|VOCM_err\| <= 35 mV`, `10 kHz` `CMRR >= 45 dB`, zero SOA violations | — |

### Input, Output & VOCM Characteristics

| # | Check | Nominal (`tt / 3.3 V / 27 °C`) | Full Declared PVT Grid |
|---|---|---|---|
| 7 | `cmrr_psrr` | At `10 kHz`, off-zero `Vod = +1.0 V`: `CMRR_dm >= 80 dB`, `CMRR_cm <= -55 dB`, `PSRR_dm >= 80 dB`, `PSRR_cm <= -40 dB` | `CMRR_dm >= 70 dB`, `CMRR_cm <= -45 dB`, `PSRR_dm >= 65 dB`, `PSRR_cm <= -32 dB` (45 PVT) |
| 8 | `rro_swing_and_noise` | RRO linear `1 kOhm` swing headroom `2*VDD - swing <= 1.00 V`; input-referred diff noise `v_n(100 kHz) <= 8.0 nV/rtHz` | `2*VDD - swing <= 1.10 V` (`>= 5.5 Vppd` at `3.3 V`, `>= 4.3 Vppd` at `2.7 V`); `v_n(100 kHz) <= 12.0 nV/rtHz` (45 PVT) |
| 9 | `vocm_tracking_cmfb` | DC tracking `\|Vocm_out - V_vocm_src\| <= 10 mV` (`1.0 V`, `VDD/2`, `VDD - 1.0 V`); AC `BW_vocm >= 18 MHz`, peaking `<= 2.5 dB`, `\|H_cm(10 kHz)\| <= 0.30 dB` (`2 pF` & `5 pF/side`) | DC tracking `<= 15 mV`; AC `BW_vocm >= 12 MHz`, peaking `<= 3.0 dB`, `\|H_cm(10 kHz)\| <= 0.40 dB` at both `2 pF` and `5 pF/side` (45 PVT) |

### Power Supply & Shutdown

| # | Check | Nominal (`tt / 3.3 V / 27 °C`) | Full Declared PVT Grid |
|---|---|---|---|
| 10 | `power_down_and_wakeup` | DC `pd = 0 V` & `0.7 V`: `I_SD <= 10 uA`; DC `pd = 0.7 V`: `S21_off(100 kHz) <= -40 dB`; `pd = 2.1 V`: `A_OL >= 85 dB`; tran `ON -> OFF (0.7 V) -> ON (2.1 V)`: `I_SD <= 15 uA`, high-Z passive divider `0.15 V <= \|Vod_sd\| <= 0.30 V`, `t_wake <= 1.0 us` (`Vod` & `Vocm` within `±10 mV`) | DC `I_SD <= 20 uA`, `S21_off <= -40 dB`, `pd = 2.1 V` `A_OL >= 78 dB` (45 PVT); tran `I_SD <= 25 uA`, `0.15 V <= \|Vod_sd\| <= 0.35 V`, `t_wake <= 1.5 us` (9 PVT extremes) |
| 11 | `power_and_pin_currents` | Active `I_Q` `> 0` and `<= 1250 µA`; `0 < I_DD,thd <= 2.5 mA`; `I_DD,tran` avg (`0..2.15 us` cold-start, active stepping, wake-up) `<= 3.0 mA` (active stepping & wake-up avg also `> 0`), post-startup peak (`2.15..9.25 us`) `<= 8.0 mA`; DC pins `\|I_inp\|, \|I_inm\|, \|I_vocm\|, \|I_pd\| <= 1.0 uA`; tran avg `\|I_vocm\|, \|I_pd\| <= 5.0 uA`, `\|I_inp\|, \|I_inm\| <= 20.0 uA` | Active `I_Q` `> 0` and `<= 1600 µA` across all active mid/NRI/en21/VOCM OP points (45 PVT); `0 < I_DD,thd <= 3.0 mA`; `I_DD,tran` avg `<= 3.0 mA` (stepping & wake-up `> 0`), post-startup peak `<= 10.0 mA`; same pin-current limits across all runs |

## Measurement Definitions

All grading decks instantiate `xdut` with `vss` bound to `0` and `options temp=<T> abstol=1e-9 op_itl=300 op_itlcont=250` (using PDK passive models `sg13g2_default_mod_r r=...` and `sg13g2_default_mod_c c=...` for external fixture resistors and capacitors).

- **Open-loop & shutdown bench (`tb_ol`)**:
  - Balanced DC-only `G = 1` feedback (`k_cm = 1` for mid-CM `Vcm_in = VDD/2`; `k_cm = 0` for NRI `Vcm_in = 0 V`): DC level-shift batteries `vlevp (outn outn_s) dc=(1-k_cm)*(VDD/2)` and `vlevn (outp outp_s) dc=(1-k_cm)*(VDD/2)` in series with `rfbp = rfbn = 500 kOhm` (`outn_s -> fbp`, `outp_s -> fbn`); `rbp = rbn = 500 kOhm` from `cmin` (`vcmin = k_cm*(VDD/2)`) to `fbp/fbn`; `vvocm = VDD/2` through `rvocm = 1 kOhm` to `vocm`; `vpd` through `rpd = 1 kOhm` to `pd`; `rl = 1 kOhm` (`outp`–`outn`), `clp = cln = 2 pF` to `0`.
  - Input injection: `vdm (dm_p 0) dc=0 mag=1` drives VCVSes `edp (ac_p 0 dm_p 0) gain=0.5` and `edn (ac_n 0 dm_p 0) gain=-0.5` -> `1 F` coupling capacitors `cacp/cacn` to `fbp/fbn` -> `25 Ohm` source resistors `rsrcp (fbp inp_s)`, `rsrcn (fbn inm_s)` -> `0 V` ammeters `vmp (inp_s inp)`, `vmn (inm_s inm)`.
  - `H_ol(f) = (v(outp) - v(outn)) / (v(inp) - v(inm))` swept `10 Hz .. 2 GHz` (`18 pts/dec`) measures mid-CM and NRI `A_OL` (`10 Hz`), `UGB` (first downward `0 dB` crossing), `PM` (minimum over upward and downward `0 dB` crossings and exact unity samples, using unwrapped phase and linear interpolation of dB and phase versus log frequency), and `HFP` (maximum gain from `2*UGB` through `2 GHz`, including the log-frequency interpolated lower endpoint; N/A only if `2*UGB > 2 GHz` on a complete sweep).
  - Differential input-referred noise at `100 kHz` (`noise out="vod" in="vdm"` via `evod (vod 0 outp outn) gain=1`): `v_n = sqrt(|onoise| / gain)` (includes thermal noise of the two `25 Ohm` source resistors).
  - DC shutdown at `vpd = 0 V` and `0.7 V` via `1 kOhm` (`I_SD`, plus `100 kHz` feedthrough `S21_off = 20*log10(|v(outp) - v(outn)|)` for `vdm mag=1` at `vpd = 0.7 V`), active logic-high threshold at `vpd = 2.1 V` via `1 kOhm` (`A_OL` at `10 Hz`), and all pin currents.
- **Closed-loop, VOCM, CMRR/PSRR & RRO swing benches (`tb_cl` / `tb_rro`)**:
  - SE-to-diff `G = 1` network: `vcm_s (cmin 0) dc=VDD/2`; `vdm_dc (dm_n 0) dc=vd_abs` drives `edp (inps cmin dm_n 0) gain=0.5` and `edn (inms cmin dm_n 0) gain=-0.5`; `vsin (sin_s inps) dc=0 mag=1` -> `rsin (sin_s srcp) r=50` -> `rgp (srcp inp_s) r=1k` (`vmp = 0 -> inp`); `rgn (inms inm_s) r=1050` (`vmn = 0 -> inm`); `rfp (outn inp_s) r=1k`, `rfn (outp inm_s) r=1k`; `rl = 1 kOhm` (`outp`–`outn`); `vvocm = VDD/2` via `1 kOhm`; `vpd = VDD` via `1 kOhm`.
  - Closed-loop AC (`10 kHz .. 1 GHz`, `30 pts/dec`): asymmetric capacitive load `clp = 2.1 pF`, `cln = 1.9 pF`; `G_CL(f) = (v(outp) - v(outn)) / (1000/1050)` measures `|G_CL(10 kHz)|`, `-3 dB` `BW_CL`, `±0.1 dB` gain flatness bandwidth `BW_0.1dB` (first frequency where `|G_CL(f) - G_CL(10 kHz)|` exceeds `0.1 dB`, log-frequency interpolated), peaking, and output balance `20*log10(|Vout_cm / Vout_diff|)` at `100 kHz` and `1 MHz`.
  - VOCM AC (`10 kHz .. 500 MHz`, `18 pts/dec`): `vsin mag=0`, `vvocm mag=1` (before `1 kOhm`), `H_cm(f) = 0.5*(v(outp) + v(outn))` evaluated at symmetric `clp = cln = 2 pF` and `5 pF/side` for `|H_cm(10 kHz)|`, `BW_vocm`, and peaking.
  - VOCM DC sweep (`vocm_s in {1.0 V, VDD/2, VDD - 1.0 V}`, `clp = cln = 2 pF`): DC `vocm` tracking against pre-`1 kOhm` `vocm_s`; quiescent `I_Q` subtracts external feedback network current `max(0, (outp - cmin)/2050) + max(0, (outn - cmin)/2050)` from `-I(VDD)`.
  - CMRR & PSRR (`clp = cln = 2 pF` at `10 kHz`): `vd_abs` swept `0 .. 1.05 V` (`10` linear points, evaluated at `vd_abs = 1.05 V` where `Vod ≈ +1.0 V`); for `vcm_s mag=1` (CMRR) and `vdd mag=1` (PSRR), `*_dm = -20*log10(|v(outp) - v(outn)|)` and `*_cm = +20*log10(|0.5*(v(outp) + v(outn))|)`.
  - Rail-to-Rail Output (`tb_rro`): `clp = cln = 2 pF`, `tran_method="gear2"`, `tran stop=10.7u step=50n maxstep=100n`; `vdm_dc` PWL `[0, 0, 5u, +(VDD-0.25), 5.2u, 0, 5.7u, 0, 10.7u, -(VDD-0.25)]`; positive span evaluated on `t <= 5.0 us` and negative span on `t >= 5.7 us` to find the contiguous RRO linear swing before `|Vod - Vd*(1000/1050)|` exceeds `20 mV` (linearly interpolated crossing).
- **Harmonic distortion bench (`tb_thd`)**:
  - Same `tb_cl` SE-to-diff `G = 1` network (`clp = cln = 2 pF`, `rl = 1 kOhm`, `vd_abs = 0`) with `vsin` `type="sine" sinedc=0 ampl=1.05 freq=250k` (`1.05 V` peak behind `50 Ohm` + `1 kOhm` so ideal `Vod = 2.0 Vppd` / `1.0 Vpk`).
  - `tran_method="trap"`, `tran stop=20u step=15n maxstep=15n icmode="op"`. Coherent 1024-point FFT over the final 4 cycles `[4 us, 20 us]` yields `V_fund`, `HD2`, `HD3`, and `THD` (harmonics 2..9), while metering steady-state average `I(VDD)` and rectified pin currents over `[4 us, 20 us]`.
- **Transient cold-start, step & PD wake-up bench (`tb_tran`)**:
  - Balanced `G = 1` (`rgp = rgn = rfp = rfn = rl = 1 kOhm`, `clp = cln = 2 pF`, `rvocm = rpd = 1 kOhm`). First computes fixed DC operating point `op_ref`, then runs `tran_method="gear2"`, `tran stop=9.25u step=1n maxstep=2n icmode="op"` with exact PWLs (`VMID = VDD/2`):
    - `vdd`: `[0, 0, 200n, VDD, 9.25u, VDD]`
    - `vpd`: `[0, 0, 200n, VDD, 5.75u, VDD, 5.76u, 0.7, 7.25u, 0.7, 7.26u, 2.1, 9.25u, 2.1]`
    - `vvocm`: `[0, 0, 200n, VMID, 4.25u, VMID, 4.255u, VMID+0.30, 4.90u, VMID+0.30, 4.905u, VMID, 9.25u, VMID]`
    - `vinp`: `[0, 0, 200n, VMID, 2.45u, VMID, 2.452u, VMID-0.5, 2.85u, VMID-0.5, 2.852u, VMID+0.5, 3.45u, VMID+0.5, 3.452u, VMID-0.5, 4.05u, VMID-0.5, 4.052u, VMID, 5.45u, VMID, 5.452u, VMID+0.5, 9.25u, VMID+0.5]` (`vinm` mirrored around `VMID`).
  - Evaluation windows: cold-start `±10 mV` settling on `[200 ns, 2.40 us]` and quiet-window agreement with `op_ref` on `[2.15, 2.40] us`; `+2.0 V` diff rising step `20–80%` `SR` on `[2.85, 3.40] us` and `±2 mV` (`0.1%`) settling to `+1.000 V` on `[2.85, 3.43] us` (`[3.35, 3.43] us` end-error); `-2.0 V` diff falling step `20–80%` `SR` on `[3.45, 4.00] us` and `±2 mV` settling to `-1.000 V` on `[3.45, 4.03] us` (`[3.95, 4.03] us` end-error); `vocm` `+0.30 V` step `±10 mV` settling on `[4.25, 4.87] us` (`[4.80, 4.87] us` end-error) and return step on `[4.90, 5.43] us` (`[5.35, 5.43] us` end-error); shutdown (`vpd = 0.7 V`) `I_SD` and high-Z passive-divider output collapse `|Vod_sd|` on `[6.45, 7.20] us`; wake-up (`vpd = 2.1 V`) `±10 mV` settling of `Vod` (`+1.000 V`) and `Vocm` (`VDD/2`) on `[7.26, 9.23] us` (`[9.10, 9.23] us` end-error); average `I_DD` over `[0, 2.15] us` (cold-start), `[2.45, 5.75] us` (active stepping), and `[7.25, 9.25] us` (wake-up); post-startup peak `I_DD` and rectified average `I_inp`, `I_inm`, `I_vocm`, `I_pd` over `[2.15, 9.25] us`.

## Design Rules & PDK Scope

- **VACASK 0.3.4 syntax:** Submit `/app/circuit.sim` using `subckt name (ports) ... ends` and instance lines `inst (nodes) master param=value ...`. Numeric literals use case-sensitive SI prefixes (**`M` = 10⁶**, **`m` = 10⁻³**) or scientific notation with no unit suffix.
- **VACASK 0.3.4 mismatch note:** VACASK 0.3.4 evaluates native PDK `agauss` expressions at their mean, so local runs using stock PDK mismatch sections show zero spread; during formal `mismatch_mc` grading the verifier injects explicit seeded per-device MOS and resistor mismatch draws.
- **Allowed IHP SG13G2 cells & substrate ties:**
  - **MOSFETs (`d g s b`):** `sg13_lv_nmos`, `sg13_lv_pmos`, `sg13_hv_nmos`, `sg13_hv_pmos` (`w`, `l`, optional `ng`, `m`). NMOS bulk `b` connects to `vss`; PMOS `b` is its n-well.
  - **SiGe HBTs (`c b e bn`):** `npn13G2` (`nx`), `npn13G2l` (`nx`, `le`), `npn13G2v` (`nx`, `le`); substrate `bn` connects to `vss`.
  - **Resistors (`1 2 bn`):** `rppd`, `rhigh` (`w`, `l`, optional `b`, `m`), `rsil` (`w`, `l`, optional `m`); substrate `bn` connects to `vss`.
  - **MIM capacitor (`plus minus`):** `cap_cmim` (`w`, `l`, optional `m`).
- **Self-contained netlist:** Submit only `subckt ... ends` definitions using real PDK devices (no ideal primitives, sources, behavioral elements, `include`/`load`/`model`/`parameters`/`control` directives, or global node `0` — route ground explicitly via `vss`).
- **Layout area budget:** Estimated layout area ≤ 0.06 mm² across `fda`.
- **Mismatch Monte Carlo:** Evaluation includes process device mismatch Monte Carlo (Pelgrom mismatch); submit standard PDK device names cleanly without custom mismatch wrappers.

## Container Simulation Setup

To run standalone VACASK `0.3.4` testbenches in the container:
- Ensure `.vacaskrc.toml` is present in the working directory when invoking `vacask` (pre-installed at `/app/.vacaskrc.toml`, `/home/agent/.vacaskrc.toml`, and `$IHP_PDK_ROOT/libs.tech/vacask/.vacaskrc.toml` with `IHP_PDK_ROOT=/opt/ihp/pdk/ihp-sg13g2`).
- Run `vacask -qp <deck.sim>` (writes `<analysis_name>.raw` per analysis block in the working directory).
- Load the IHP SG13G2 VACASK PDK models and ideal bench primitives at the top of your testbench `.sim` file:

```
include "sg13g2_vacask_common.lib"
include "cornerMOShv.lib" section=mos_tt   // mos_tt | mos_ss | mos_ff | mos_sf | mos_fs
include "cornerMOSlv.lib" section=mos_tt
include "cornerHBT.lib" section=hbt_typ    // hbt_typ | hbt_wcs | hbt_bcs
include "cornerRES.lib" section=res_typ    // res_typ | res_bcs | res_wcs
include "cornerCAP.lib" section=cap_typ    // cap_typ | cap_bcs | cap_wcs
model vsource vsource
model vcvs vcvs
include "/app/circuit.sim"
```

## Scoring

- **Strict pass (`reward = 1`):** Requires every functional, performance, signoff, power, and layout-area requirement above to pass across all graded conditions (`0` otherwise).
- **Performance-gated PPA Score (`[0, 1]`):** Once every functional, performance, and signoff check passes and the estimated layout area does not exceed `10×` the area limit (`0.06 mm²`), partial credit is awarded when power or layout area exceeds budget: `PPA Score = 0.5 · min(1, P_max / P) + 0.5 · min(1, A_max / A)` (using the worst failing power ratio when multiple power limits apply), capped at `1.0` on full pass. Passing designs are then compared on power and layout area, where lower is better, so once every requirement is met keep reducing both as far as you can. Estimate layout area yourself from your device sizes, multipliers and passives. Any functional, performance, signoff, or `> 10×` area violation scores `0`.
