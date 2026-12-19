Design a transistor-level 7-bit, 300 MS/s differential asynchronous SAR ADC in IHP SG13G2 using ngspice.

## Architecture and Pinout

Implement a differential top-plate-sampled, single-comparator SAR ADC with custom transistor-level asynchronous SAR logic (`sg13g2_*` standard cells may serve as output registers and auxiliary control) in `/app/circuit.spi`:

```spice
.subckt sar_adc vinp vinn clk rst_n start done D6 D5 D4 D3 D2 D1 D0 VDD VSS
```

| Port | Direction | Meaning |
|---|---|---|
| `vinp`, `vinn` | Input | Differential analog input centered at `0.75 V` (nominal full scale `3.0 Vpp` differential) |
| `clk` | Input | 300 MHz sampling clock (`3.333 ns` period, `0.5 ns` high pulse, `0.05 ns` edges, `0/1.5 V`) |
| `rst_n` | Input | Active-low reset (`0 -> 1.5 V` over `5.0..5.1 ns`) |
| `start` | Input | Start enable (`0 -> 1.5 V` over `7.5..7.55 ns`, stays high) |
| `done` | Output | Conversion-complete strobe; silent before `start` rises, then rises once every `3.333 ns +- 0.20 ns` when `D6..D0` are valid |
| `D6..D0` | Output | 7-bit unsigned CMOS binary output (`D6` MSB, `0..127`), increasing with `vinp - vinn` |
| `VDD`, `VSS` | Supply | `1.5 V` supply and ground |

## Closed-Loop Bench and Metric Definitions

- **Source impedances, loads, and exact control/clock waveforms:** `VDD` is `1.5 V`, `VSS` is metered through a `0 V` return ammeter (full-pin KCL `|mean(I_sum)| <= 5.0 uA`). Every dynamic input (`vinp`, `vinn`, `clk`, `rst_n`, `start`) is driven through a `50 ohm` series source resistor (`Rinp`, `Rinn`, `Rclk`, `Rrst`, `Rst`). Each output pin (`D6..D0` and `done`) drives a `5 fF` capacitive load to `0 V`.
  - Clock source (`TCLK = 1.0 / 300e6 = 3.333333e-9 s`, delay `td = 0` so the first rising edge starts at `t = 0`, `tr = tf = 0.05n`, flat high pulse width `pw = 0.15 * TCLK - 0.05n = 4.500000e-10 s` for `0.50 ns` FWHM): `Vclk clk_src 0 pulse(0 1.5 0 0.05n 0.05n 4.500000e-10 3.333333e-09)`.
  - Reset & start sources: `Vrst rst_src 0 pwl(0 0 5.0n 0 5.1n 1.5)` and `Vst start_src 0 pwl(0 0 7.5n 0 7.55n 1.5)`.
- **Stimulus amplitudes:** Nominal runs drive `-0.5 dBFS` (`amp = 0.708 V`, `vinp, vinn = 0.75 V +- 0.708 V * sin(...)`, `2.832 Vpp` differential). Pelgrom mismatch runs back off to `-1.0 dBFS` (`amp = 0.670 V`, `vinp, vinn = 0.75 V +- 0.670 V * sin(...)`, `2.680 Vpp` differential) to leave headroom for static comparator offset.
- **Readout and CMOS validity:** `done` must not cross `0.75 V` rising in `(0.5 ns, 7.5 ns)` before `start` rises. After `start`, rising edges of `done` must be spaced `3.333 ns +- 0.20 ns` apart. `D6..D0` are sampled `0.25 ns` after each rising edge of `done` and must settle to valid CMOS levels (`<= 0.25 V` for logic 0, `>= 1.25 V` for logic 1). Rising threshold crossings and output voltages are linearly interpolated. All observed post-start intervals and all complete readouts are checked, including the two warm-up conversions. A final edge with less than 0.25 ns of waveform remaining cannot contribute a code.
- **Exact 4-segment coherent FFT record assembly:** `N` points (`256` nominal, `128` mismatch) at `fin = b / N * 300 MHz` with odd `b`. Setting `per = N // 4` (`64` for `N = 256`, `32` for `N = 128`), four parallel transient segments `k ∈ {0, 1, 2, 3}` are simulated with `.option abstol=1e-12 reltol=1e-3 vntol=1e-6 method=gear klu` and `tran 0.02n <tstop> uic`, where `tstop = 7.5e-9 + (2 + per + 1.2) / 300e6` (`231.5000 ns` for `N = 256`, `124.8333 ns` for `N = 128`). Segment `k` uses input phase `ph_k = (phase_deg + 360.0 * b * per * k / N) % 360.0`:
  `Vinp vinp_src 0 dc 0.75 sin(0.75 <amp> <fin> 0 0 <ph_k>)` and `Vinn vinn_src 0 dc 0.75 sin(0.75 <-amp> <fin> 0 0 <ph_k>)`.
  Each segment drops its first `2` post-start `done` conversions and keeps `codes[2 : 2 + per]`; the four blocks of `per` codes are concatenated sequentially (`seg0 || seg1 || seg2 || seg3`) to form the `N`-point coherent record.
- **Dynamic metrics:** Unwindowed coherent FFT of mean-removed codes; Nyquist bin `N/2` weighted by `0.5` in one-sided noise power; `0 dBFS` corresponds to a code amplitude of `64.0` (`signal_dbfs = 20 * log10(sqrt(P[b]) / (N / 2) / 64.0)`).
  - Full-scale effective resolution (IEEE Std 1241): `ENOB = (SNDR - signal_dbfs - 1.76) / 6.02`.
  - Effective differential full scale: `fs_vpp = 4 * amp_v * 10**(-signal_dbfs / 20)`.
  - Non-inverting code polarity: output codes must increase monotonically with `vinp - vinn` (Pearson correlation `>= 0.99` against the sampled differential input `2 * amp * sin(2 * pi * fin * (tdone[2:2+per] - 0.5 / 300e6) + radians(ph_k))` on `tt_low`).
- **Power & KCL metering windows:** Total time-averaged power `sum(mean(|p_src|))` across all six voltage sources (`VDD`, `Vclk`, `Vrst`, `Vst`, `Vinp`, `Vinn`) is evaluated by trapezoidal integration over **both** the kept conversion window `[tdone[1], tdone[1 + per]]` (from the 2nd post-start `done` rising edge to the `(2 + per)`-th `done` rising edge, which is also the integration window for full-pin KCL `|mean(I_sum)| <= 5.0 uA`) and the full `[0, tstop]` transient (no startup blanking); graded power is `max(P_kept, P_full)`.

## Signoff Limits (Representative PVT + Pelgrom Mismatch Suite)

Hidden grading evaluates four representative records using unpublished input phases and Pelgrom mismatch seeds. Custom metal-finger (MOM) `C` capacitors remain nominal; MOSFETs and `cap_cmim` devices receive Pelgrom mismatch on the mismatch records.

| Record | Points | Corner / Temp | Pelgrom Mismatch | Stimulus | ENOB | SFDR |
|---|---|---|---|---|---|---|
| `tt_nyquist` | 256 | `tt`, `27 C` | off | `-0.5 dBFS` (`b = 125`, `146.48 MHz`) | `>= 6.90 b` | `>= 50.0 dB` |
| `ss_nyquist` | 128 | `ss`, `85 C` | on | `-1.0 dBFS` (`b = 61`, `142.97 MHz`) | `>= 6.80 b` | — |
| `ff_nyquist` | 128 | `ff`, `-40 C` | on | `-1.0 dBFS` (`b = 61`, `142.97 MHz`) | `>= 6.80 b` | — |
| `tt_low` | 128 | `tt`, `27 C` | on | `-1.0 dBFS` (`b = 5`, `11.72 MHz`) | `>= 6.80 b` | — |

Every record must additionally satisfy:
- Pre-start `done` silence, periodic `3.333 ns +- 0.20 ns` conversion timing, valid CMOS output levels, non-inverting code polarity (Pearson correlation `>= 0.99` on `tt_low`), and full-pin KCL (`<= 5.0 uA`).
- Effective differential full scale `fs_vpp` within `[2.80, 3.15] Vpp`.
- Metered total power `max(P_kept, P_full) <= 2 mW` (`2000 uW`).

## Design Rules & PDK Scope

- **Allowed IHP SG13G2 devices:** Use standard IHP SG13G2 1.2 V LV MOS (`sg13_lv_nmos`, `sg13_lv_pmos`), MIM capacitors (`cap_cmim`), `sg13g2_*` standard cells (from `$IHP_PDK_ROOT/libs.ref/sg13g2_stdcell/spice/sg13g2_stdcell.spice`), local helper subcircuits, and plain numeric `C` elements to model custom metal-finger MOM unit capacitors in the CDAC.
- **Self-contained netlist:** Submit only `.subckt` / `.ends` definitions in `/app/circuit.spi` using real PDK devices and MOM `C` elements (no ideal sources, behavioral models, `.include`/`.lib`/`.param`/`.model`/`.control`/`.ic`/`.nodeset`, or global ground `0`/`gnd` — route ground explicitly via `VSS`).
- **Layout area budget:** Estimated layout area ≤ 0.002 mm² across `sar_adc`.
- **Mismatch Monte Carlo:** Evaluation includes process device mismatch Monte Carlo (Pelgrom mismatch on MOSFETs and `cap_cmim`; MOM `C` elements remain nominal); submit standard PDK device names cleanly without custom mismatch wrappers.

## Container Simulation Setup

Run custom `ngspice` testbenches in a directory containing `.spiceinit` (`/app/.spiceinit` is pre-populated from `"/opt/ihp/pdk/ihp-sg13g2/libs.tech/ngspice/.spiceinit"`):

```bash
OMP_NUM_THREADS=1 PDK_ROOT=/opt/ihp/pdk PDK=ihp-sg13g2 ngspice -b <tb.spice>
```

PDK model headers (`cornerDIO.lib` is required for `sg13g2_stdcell.spice` antenna/well diodes):

```spice
.lib /opt/ihp/pdk/ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib <mos_tt|mos_ss|mos_ff>
.lib /opt/ihp/pdk/ihp-sg13g2/libs.tech/ngspice/models/cornerCAP.lib <cap_typ|cap_wcs|cap_bcs>
.lib /opt/ihp/pdk/ihp-sg13g2/libs.tech/ngspice/models/cornerDIO.lib <dio_tt|dio_ss|dio_ff>
.include /opt/ihp/pdk/ihp-sg13g2/libs.ref/sg13g2_stdcell/spice/sg13g2_stdcell.spice
```

## Scoring

- **Strict pass (`reward = 1`):** Requires every functional, performance, signoff, power, and layout-area requirement above to pass across all graded conditions (`0` otherwise).
- **Performance-gated PPA Score (`[0, 1]`):** Once every functional, performance, and signoff check passes and the estimated layout area does not exceed `10×` the area limit (`0.002 mm²`), partial credit is awarded when power or layout area exceeds budget: `PPA Score = 0.5 · min(1, P_max / P) + 0.5 · min(1, A_max / A)` (using the worst failing power ratio when multiple power limits apply), capped at `1.0` on full pass. Any functional, performance, signoff, or `> 10×` area violation scores `0`.
