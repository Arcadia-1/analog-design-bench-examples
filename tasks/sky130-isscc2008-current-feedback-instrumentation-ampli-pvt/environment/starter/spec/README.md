# Current-Feedback Instrumentation Amplifier (Sky130, ngspice)

## 1. Deliverable and Interface

Implement a complete transistor-level bidirectional high-side current-feedback instrumentation amplifier (CFIA) in `/app/circuit.spi` using approved Sky130 PDK devices, exporting:

```spice
.subckt cfia vdd vss vinp vinn vref vfb vout en
```

| Pin | Direction | Role |
|---|---|---|
| `vdd` | Power | Analog supply rail (`3.30 V`, `4.00 V`, `5.00 V`; `5.00 V` nominal) |
| `vss` | Ground | Shared p-substrate ground return (`0 V`); never reference global node `0` or `gnd` internally |
| `vinp` | Analog In | Non-inverting high-side sense input (driven via `1 kOhm` source resistor) |
| `vinn` | Analog In | Inverting high-side sense input (driven via `1 kOhm` source resistor) |
| `vref` | Analog In | Output reference voltage (`0.00 V` to `VDD - 1.70 V`; driven via `1 kOhm` source resistor) |
| `vfb` | Analog In | Feedback divider tap connected externally to `R1` (from `vout`) and `Rfb` (to `vref`) |
| `vout` | Analog Out | Class-AB bidirectional rail-swinging output |
| `en` | Digital In | Active-high enable (`V_IL = 0.20*VDD`, `V_IH = 0.80*VDD`; driven via `10 kOhm` source resistor) |

## 2. Operating Principle and External Test Configuration

An indirect current-feedback instrumentation amplifier isolates the high-side input common-mode voltage $V_{CM,\text{in}}$ from the ground-referred output reference $V_{REF}$ using matched input ($G_{m,\text{in}}$) and feedback ($G_{m,\text{fb}}$) transconductors:

$$V_{OUT} - V_{REF} = \left(1 + \frac{R_1}{R_{fb}}\right) \cdot (V_{INP} - V_{INN})$$

- **High-side input common-mode range**: $V_{CM,\text{in}} \in [1.90\text{ V}, V_{DD} - 0.05\text{ V}]$ across full differential input swing $V_S = V_{INP} - V_{INN} \in [-100\text{ mV}, +100\text{ mV}]$, and up to $V_{CM,\text{in}} = V_{DD}$ at $V_S = 0$.
- **Output reference range**: $V_{REF} \in [0.00\text{ V}, V_{DD} - 1.70\text{ V}]$, supporting both ground-sensing unidirectional operation ($V_{REF} = 0.00\text{ V}$) and bidirectional mid-rail operation ($V_{REF,\text{mid}} = 1.50\text{ V}$ at `3.30 V`, `2.00 V` at `4.00 V`, `2.50 V` at `5.00 V`).
- **External feedback dividers**:
  - Primary gain `G = 10 V/V`: `R1 = 18 kOhm`, `Rfb = 2 kOhm`.
  - Secondary gain `G = 20 V/V`: `R1 = 38 kOhm`, `Rfb = 2 kOhm`.
  - Low-gain stability check `G = 5 V/V`: `R1 = 8 kOhm`, `Rfb = 2 kOhm`.
- **Output loads**: Standard load `R_L = 10 kOhm` to `V_REF` in parallel with `C_L = 100 pF` to `vss` (plus `C_L = 10 pF` light-load stability and `R_L = 1.0 kOhm` / `2.0 kOhm` heavy bidirectional load drive).
- **Source impedances**: `1 kOhm` in series with `vinp`, `vinn`, and `vref`; `10 kOhm` in series with `en`. Every pin is metered by a `0 V` ammeter for input bias current, enable current, exact KCL, and net supply current.

## 3. Allowed Devices, Substrate Rules, and Silicon Budgets

Only approved Sky130 PDK subcircuits (`X` instances) and parameter-free local subcircuits (`depth <= 32`) are permitted; ideal `R`, `C`, `L`, `D`, `Q`, `M`, controlled sources, independent sources, `.model`, `.param`, `.include`, and simulator control directives are forbidden inside `/app/circuit.spi`. Global ground tokens (`0`, `gnd`, `gnd!`, `0.0`, `.0`, `00`) are forbidden inside `/app/circuit.spi`.

- **Approved MOSFETs**: `sky130_fd_pr__nfet_g5v0d10v5`, `sky130_fd_pr__pfet_g5v0d10v5`, `sky130_fd_pr__nfet_05v0_nvt`, `sky130_fd_pr__nfet_03v3_nvt`, `sky130_fd_pr__nfet_01v8`, `sky130_fd_pr__pfet_01v8`, `sky130_fd_pr__nfet_01v8_lvt`, `sky130_fd_pr__pfet_01v8_lvt`, `sky130_fd_pr__pfet_01v8_hvt` (`0.42 <= w <= 1200 um`, `w/nf >= 0.42 um`, `min_l <= l <= 20 um`).
- **Approved Vertical PNPs**: `sky130_fd_pr__pnp_05v5_W0p68L0p68`, `sky130_fd_pr__pnp_05v5_W3p40L3p40`.
- **Approved Poly Resistors**: `sky130_fd_pr__res_high_po`, `sky130_fd_pr__res_xhigh_po`, `sky130_fd_pr__res_generic_po` (`0.35 <= w <= 100 um`, `0.50 <= l <= 2000 um`).
- **Approved MIM Capacitors**: `sky130_fd_pr__cap_mim_m3_1`, `sky130_fd_pr__cap_mim_m3_2` (`2.0 <= w, l <= 30.0 um`; use parallel `m=K` arrays for larger capacitance).
- **Substrate/Well Connections (enforced pre-simulation)**:
  - Every NMOS (`nfet_*`) bulk terminal must flatten to top-level `vss`.
  - Every 3-terminal poly resistor substrate terminal must flatten to top-level `vss`.
  - Every vertical PNP collector (`c`, first terminal) must flatten to top-level `vss`.
  - Every PMOS (`pfet_*`) n-well bulk is audited dynamically against global substrate `0` (`0 - vb <= 0.40 V`, `vb - 0 <= 5.5 V`).
- **Silicon Budgets (enforced by `/app/signoff/check_circuit.py`)**:
  - Total MOSFET gate area (`sum W*L*m`): `<= 30,000 um^2`
  - Total poly resistor area (`sum W*(L + L_head)*m`): `<= 30,000 um^2`
  - Total MIM capacitor area (`sum W*L*m`): `<= 30,000 um^2`
  - Total vertical PNP unit count (`sum m`): `<= 64`
  - Total effective leaf device instances (`sum m`): `<= 800`

## 4. PVT and Mismatch Signoff Matrix

- **Process (5)**: `tt` (nominal), `ss`, `ff`, `sf`, `fs`
- **Supply `VDD` (3)**: `3.30 V`, `4.00 V`, `5.00 V` (nominal)
- **Temperature (3)**: `-40 °C`, `27 °C` (nominal), `125 °C`
- **Coverage**:
  - Full `5 x 3 x 3 = 45`-corner DC PVT matrix
  - `11`-corner full-envelope AC/noise/CMRR/PSRR/passivity matrix
  - `7`-corner bidirectional large-signal step settling matrix
  - `7`-corner standalone `uic` slow cold-start and live enable/disable/re-enable wake-up matrix
  - `16`-seed static Pelgrom mismatch Monte Carlo (`tt_mm`, `27 °C`, `5.00 V`)

## 5. Scored Electrical Specifications (9 Checks)

Strict binary grading: `reward = 1` if and only if **all 9 checks** pass across the full PVT and mismatch matrix with finite measurements and zero netlist, SOA, model-validity, or stored-energy violations.

| # | Check | Parameter & Conditions | Nominal (`tt, 27 °C, 5.00 V`) | Full PVT / MC Limit |
|---|---|---|---|---|
| 1 | `gain_accuracy_and_linearity` | `G = 10` (`18k/2k`, `V_S in {-100,-50,0,+50,+100} mV`, monotonic); endpoint INL over `2.0 V` span; `G = 20` (`38k/2k`, `V_S in {-50,0,+50} mV`); ratio `G_20 / G_10` | `|G10_err| <= 1.0%`, `INL <= 0.30%`, `|G20_err| <= 1.5%` | `|G10_err| <= 2.5%`, `INL <= 0.50%`, `|G20_err| <= 3.0%`, `|G20/G10 - 2|/2 <= 1.5%`, strictly monotonic |
| 2 | `high_side_cmrr_and_offset` | Input-referred `|V_OS|` over `V_CM,in in [1.90 V, VDD]` & `V_REF in [V_REF,mid, VDD - 1.70 V]`; DC CMRR (`1.90 V` to `VDD - 0.05 V`); AC CMRR (`100 Hz` / `10 kHz`); boundary active gain at `V_CM,min`, `V_CM,max`, `V_REF,max`; ground-sensing `V_REF = 0 V` (`V_OUT(0)` & `+20..+100 mV` gain) | `|V_OS| <= 0.50 mV`, `CMRR_DC >= 90 dB` | `|V_OS| <= 1.50 mV`, `CMRR_DC >= 80 dB`, `CMRR_AC >= 80 dB @ 100 Hz` & `>= 65 dB @ 10 kHz`, boundary `|G_err| <= 3.0%`, `V_REF=0: V_OUT(0) <= 30 mV` & `|G_err| <= 3.0%` |
| 3 | `psrr_and_input_impedance` | DC PSRR (`3.30 V` to `5.00 V` at `V_CM = 2.50 V`, `V_REF = 1.50 V`); AC PSRR (`100 Hz`, `10 kHz`, and worst-case wideband `100 Hz – 1 MHz`); DC input bias current `|I(vinp)|`, `|I(vinn)|`, `|I(vfb)|`, `|I(vref)|` and `|I(vinp)+I(vinn)|` across active & shutdown | — | `PSRR_DC >= 80 dB`, `PSRR_AC >= 75 dB @ 100 Hz`, `>= 55 dB @ 10 kHz`, `>= 30 dB` wideband (`100 Hz – 1 MHz`), `max|I_in| <= 5 nA`, `max|I_in_cm| <= 5 nA` |
| 4 | `bidirectional_output_drive_and_swing` | Heavy load `R_L = 1.0 kOhm` to `V_REF,mid` (`G = 10`, `V_S = ±100 mV`, `±1.0 mA`); wide swing at `5.00 V` (`G = 20`, `R_L = 2.0 kOhm`, `V_S = ±100 mV`) | — | `RL=1k`: `|G_err| <= 3.0%`, `V_OUT - V_REF >= +0.96 V` & `<= -0.96 V`; `5V G=20`: `V_OUT >= 4.40 V` & `<= 0.60 V` |
| 5 | `bandwidth_stability_and_passivity` | Closed-loop `G = 10` (`C_L = 100 pF`) `-3 dB` bandwidth & low-freq phase; AC peaking at `(G=10, 100 pF)`, `(G=10, 10 pF)`, and `(G=5, 100 pF)`; output passivity `Re(Z_out)` (`100 Hz` to `50 MHz`) at `I_L in {0, +1.0 mA, -1.0 mA}` | `f_-3dB >= 250 kHz` | `f_-3dB >= 150 kHz`, `|ph0| <= 15 deg`, peaking `<= 2.0 dB` (`G=10, 100p/10p`) & `<= 3.0 dB` (`G=5, 100p`), `Re(Z_out) > 0` across all 3 load states |
| 6 | `input_referred_noise` | `.noise` at `G = 10`, `C_L = 100 pF`: spot input-referred noise at `10 kHz` and integrated RMS noise (`100 Hz` to `100 kHz`) | `<= 45 nV/sqrt(Hz)` spot, `<= 18 uV_rms` | `<= 65 nV/sqrt(Hz)` spot, `<= 28 uV_rms` |
| 7 | `transient_step_and_cold_start_wakeup` | Bidirectional `V_S: -50 -> +50 -> -50 mV` step (`G = 10`, `C_L = 100 pF || 10 kOhm`) `2%` (`±20 mV`) settling to fixed commanded targets (`V_REF ± 0.50 V`), overshoot, plateau accuracy; standalone `uic` `30 us` slow supply ramp (`en = 0`) + live `en: 0 -> V_IH -> V_IL -> V_IH` wake-up and shutoff | `t_settle <= 5.0 us` | `t_settle <= 10.0 us`, overshoot `<= 15%`, step plateau error `<= 15 mV`; cold-start pre-enable & disabled `|V_OUT - V_REF| <= 20 mV`; live wake-up settled error `<= 25 mV` |
| 8 | `pelgrom_mismatch_mc` | `16`-seed static Pelgrom mismatch (`tt_mm`, `27 °C`, `5.00 V`, `G = 10`, `V_CM = 4.50 V`, `V_REF = 2.50 V`): input-referred `V_OS`, DC CMRR (`1.90 V` to `4.95 V`), and gain error (`V_S = ±50 mV`) | — | `Vos_rms <= 3.0 mV`, `Vos_max <= 8.0 mV`, `CMRR_min >= 65 dB`, `max|G10_err| <= 2.5%` |
| 9 | `power_shutdown_kcl_and_soa` | Net active supply current `I_DD,net = I(vdd) - max(0, I_out_sourced)` across all DC & transient states; DC & transient shutdown `I_SD` (`en = 0` & `0.20*VDD`) and disabled output isolation; exact DC KCL; unsigned `[0, tstop]` transient pin currents; Sky130 SOA & signoff | `0 < I_DD,net <= 600 uA`, `I_SD <= 1.0 uA` | `0 < I_DD,net <= 900 uA`, `I_SD <= 5.0 uA`, disabled `|V_OUT - V_REF| <= 20 mV`, `|I_KCL| <= 1.0 uA`, `|I(en)| <= 1.0 uA` DC/avg (`<= 10 uA` post-edge peak), transient `avg(sum|I_in|) <= 2.0 uA`, `0` signoff/SOA/stored-energy errors |

## 6. Transient Fixture Waveforms and Evaluation Windows

All hidden benches load `.lib /opt/sky130/continuous/sky130.lib.spice <corner>` (or `tt_mm` for Pelgrom mismatch) with `.option reltol=1e-4 abstol=1e-12 vntol=1e-6 gmin=1e-12`, `set ngbehavior=hsa`, and `set num_threads=1`.

- **Bidirectional step settling (`G = 10`, `R1 = 18 kOhm`, `Rfb = 2 kOhm`, `RL = 10 kOhm` to `V_REF`, `CL = 100 pF` to `0`, `EN = V_IH`):** starts with an `.op` check (`t = 0` DCOP SOA) followed by `tran 10n 45u 0 25n`. Differential input `V_S = V(vinp_s) - V(vinn_s)` holds `-50 mV` (`0..5 us`), steps in `50 ns` to `+50 mV` (`5.05..25 us`), and steps in `50 ns` back to `-50 mV` (`25.05..45 us`). Plateau averages are measured over `[20, 24.5] us` and `[40, 44.5] us`, overshoot/undershoot over `[5, 25] us` and `[25, 45] us`, and `2%` (`±20 mV`) settling against fixed commanded targets `V_REF ± 0.50 V`.
- **Standalone `uic` slow cold-start and live enable/disable/re-enable wake-up (`G = 10`, `RL = 10 kOhm`, `CL = 100 pF`):** `tran 50n 160u 0 200n uic`. `VDD`, `V_CM`, `V_REF`, and `V_S = +50 mV` ramp linearly from `0 V` over `0..30 us` while `EN = 0`. Live `EN` transitions (`200 ns` edges through `10 kOhm`): `0` (`0..45 us`) → `V_IH` (`45.2..85 us`) → `V_IL` (`85.2..125 us`) → `V_IH` (`125.2..160 us`). Pre-enable isolation is measured over `[35, 44] us`, first wake-up over `[70, 83] us`, live disable over `[115, 123] us`, and re-enable over `[148, 158] us`.

## 7. Sky130 Signoff Rules, SOA, and Local Pre-Flight Checks

Breaking any signoff rule below in any graded simulation fails `power_shutdown_kcl_and_soa` and scores `0`:

- **Simulator mode (`ngbehavior=hsa`):** ngspice runs with `set ngbehavior=hsa` and `set num_threads=1` (written to `/home/agent/.spiceinit` and `/app/.spiceinit`) so multi-finger Sky130 MOS devices select their model bin by finger width `w/nf`.
- **Diffusion geometry & multipliers:** Every Sky130 MOSFET has `ad`, `as`, `pd`, and `ps` raised to at least the drawn shared-diffusion geometry (`int((nf+1)/2)` / `int((nf+2)/2)` times `0.29 um`). `m=K` on local subcircuits must be a positive integer and is expanded into `K` parallel instances; on Sky130 PDK instances, `mult` must equal `m`.
- **`res_xhigh_po` real TC and noise:** Grading replaces `sky130_fd_pr__res_xhigh_po` with a linear-body subcircuit carrying the PDK's real `tc1`/`tc2` and thermal noise.
- **Safe-Operating-Area (SOA) limits (switched natively in ngspice via `.control altermod`, fail-closed on first warning):**
  - `*_g5v0d10v5`, `nfet_05v0_nvt`: `|Vgs|, |Vgd|, |Vds|, |Vgb| <= 5.5 V`
  - `nfet_03v3_nvt`: `|Vgs|, |Vgd|, |Vds| <= 4.0 V`, `|Vgb| <= 5.5 V`
  - `*_01v8*`: DC/op `|Vgs|, |Vgd|, |Vds| <= 2.1 V`, `|Vgb| <= 2.5 V` (transient `<= 2.5 V` / `<= 3.5 V`)
  - `pnp_05v5_*`: `|Vbe|, |Vbc|, |Vce| <= 5.5 V` (and collector `c` must flatten to `vss` pre-sim)
  - **Source/drain-bulk pn junctions**: forward bias `<= 0.40 V` at DC operating points and sweeps (`op`/`dc`, including `t = 0` DCOP prior to non-`uic` transient), and `<= 0.65 V` during transient switching edges (`tran`).
  - **Unconditional global-`0` PMOS n-well-to-substrate SOA**: every PMOS bulk node `vb` is probed against global p-substrate `0` (`0 - vb <= 0.40 V` forward bias and `vb - 0 <= 5.5 V` reverse breakdown) across `op`, `dc`, and `tran`.
- **Model-parameter validity & stored-energy accounting:** Any BSIM4/BJT model parameter warning fails signoff. Every `meas tran ... avg|integ` window referencing a top-level voltage source current audits the net stored energy released by on-chip capacitors and MOSFETs inside the standalone DUT.

No pre-built electrical testbenches are provided; author your own `ngspice` benches against `/opt/sky130/continuous/sky130.lib.spice`, refer to `/opt/analog-arena/SKY130_NETLIST_GUIDE.md` for Sky130 PDK syntax, and run both static pre-flight checks before finishing:

```bash
/opt/analog-arena/check_circuit.py /app/circuit.spi \
  --enforce-sky130-geometry --enforce-sky130-passive-geometry --sky130-per-finger-width \
  --allow-pdk sky130_fd_pr__nfet_g5v0d10v5 sky130_fd_pr__pfet_g5v0d10v5 \
  sky130_fd_pr__nfet_05v0_nvt sky130_fd_pr__nfet_03v3_nvt \
  sky130_fd_pr__nfet_01v8 sky130_fd_pr__pfet_01v8 \
  sky130_fd_pr__nfet_01v8_lvt sky130_fd_pr__pfet_01v8_lvt sky130_fd_pr__pfet_01v8_hvt \
  sky130_fd_pr__pnp_05v5_W0p68L0p68 sky130_fd_pr__pnp_05v5_W3p40L3p40 \
  sky130_fd_pr__res_high_po sky130_fd_pr__res_xhigh_po sky130_fd_pr__res_generic_po \
  sky130_fd_pr__cap_mim_m3_1 sky130_fd_pr__cap_mim_m3_2 \
  --require-subcircuit cfia vdd vss vinp vinn vref vfb vout en
python3 /app/signoff/check_circuit.py /app/circuit.spi
```
