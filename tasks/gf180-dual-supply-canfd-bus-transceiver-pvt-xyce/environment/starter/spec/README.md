Design an eight-pin bus transceiver in GF180MCU. The submitted circuit is instantiated twice on the same pair. It must hear a remote transmitter while releasing the bus, accept overlapping dominant requests and tolerate losing either supply. The fixture supplies protocol timing and traffic. Any topology satisfying the device rules and electrical limits is eligible.

```spice
.subckt canfd_bus_trx vcc vio vss txd rxd canh canl stb
```

## Interface

VCC powers the bus and VIO sets logic levels. Both are fed through 0.1 Ω. VSS is the substrate return. TXD low requests dominant, high releases. RXD low indicates dominant, high indicates recessive. STB high selects standby. Logic drivers have 50 Ω series resistance. TXD edges take 3 ns. Each RXD drives 15 pF. Use the following paired operating points.

| Process | VCC | VIO | °C |
|---|---:|---:|---:|
| TT | 5 | 3.3 | 27 |
| SS | 4.5 | 1.8 | 85 |
| FF | 5.5 | 5 | −20 |
| SS | 4.5 | 5 | 85 |
| FF | 5.5 | 1.8 | −20 |

## Required behavior

- **Shared bus.** Two identical DUTs (`a`, `b`), each with `stb = 0 V` via `50 Ω`, `vcc` and `vio` via `0.1 Ω` sense resistors, `txd` via `50 Ω` (`3 ns` linear PWL edges), `15 pF` on `rxd` to `0`, `vss = 0`, and ideal common-mode reference `Vcm cm 0 {VCC/2}`. Node `a` has local termination `Raht acanh cm {R_load}`, `Ralt acanl cm {R_load}`, `Cahl acanh acanl 45p`, and uncoupled series stub `Lah acanh awireh {L_stub}n` + `Rah awireh wireh 1.2` and `Lal acanl awirel {L_stub}n` + `Ral awirel wirel 1.2`. Node `b` has `Rbht bcanh cm {R_load}`, `Rblt bcanl cm {R_load}`, `Cbhl bcanh bcanl 45p`, and asymmetric uncoupled series stub `Lbh = Lbl = {0.7 * L_stub}n` + `Rbh = Rbl = 1.2 Ω` to shared trunk `wireh`/`wirel` (no coupled common-mode choke). Using 2-bit traffic codes (`bit0 = a` dominant, `bit1 = b` dominant), grading exercises `500 kb/s` arbitration (`bit = 2000 ns`, `.tran 2n 18000n 0 2n`, `R_load = 60 Ω`, `L_stub = 55 nH`, pattern `(0, 1, 3, 2, 0, 2, 3, 1, 0)`) and `5 Mb/s` data (`bit = 200 ns`, `.tran 1n 2800n 0 1n`, pattern `(0, 1, 3, 2, 0, 2, 3, 1, 0, 1, 2, 0, 2, 0)` at `(R_load = 45 Ω, L_stub = 80 nH)` and reversed at `(60 Ω, 120 nH)`). During `[0.56, 0.97] * bit` of every bit, `CANH - CANL` must be `1.50–3.00 V` for a single driver, `1.50–4.20 V` for two, or within `±15 mV` when released; dominant common mode must stay within `20 mV` of `VCC/2` in those windows and `|common - VCC/2| <= 0.65 V` over the full trace.
- **Digital timing.** `RXD` must reach `<= 25%` or `>= 75%` of `VIO` in `[0.56, 0.97] * bit` at both nodes, and consecutive dominant bits (including driver handover) must hold `RXD <= 0.25 * VIO` across boundary `[(i - 0.03) * bit, (i + 0.56) * bit]`. Every change of bus state requires exactly one `RXD` `VIO/2` crossing. Delay from the commanded bit boundary must be `0–55 ns` during arbitration, `0–32 ns` during data, and its range within a trace must be `<= 18 ns`.
- **Peer.** Single DUT (`txd = VIO`, `stb = 0`, `.tran 1n 1300n 0 1n`). `Vpeerh/Vpeerl` (`3 ns` linear edges, `CM ± Vdiff/2`, `CM in {1.25 V, VCC/2, VCC - 1.25 V}`) drive `acanh/acanl` via `20 Ω` per leg with `Vdiff = 1.5 V` on `[250, 650] ns` (`400 ns` pulse) and `[850, 1050] ns` (`200 ns` pulse), `0 V` elsewhere. Require exactly four `VIO/2` crossings and settled `RXD` logic on `[100, 240] ns` (recessive), `[350, 640] ns` (dominant), `[750, 840] ns` (recessive), `[950, 1040] ns` (dominant), and `[1160, 1290] ns` (recessive).
- **Hysteresis.** Single DUT (`txd = VIO`, `stb = 0`, `20 Ω` per leg at `CM = VCC/2`), `Vdiff` PWL `(0, 0) -> (300n, 0) -> (300n + T_r, 1.25) -> (600n + T_r, 1.25) -> (600n + 2*T_r, 0) -> (900n + 2*T_r, 0)` with `T_r in {1800, 4200} ns` across PVT (`maxstep = min(2 ns, T_r / 500)`). Measure actual differential voltage `v(acanh) - v(acanl)` at DUT pins at each `RXD = VIO/2` crossing. `RXD` must start above `VIO/2` and cross exactly twice, falling during the rising ramp at `0.50–0.93 V` differential and rising during the falling ramp at `0.30–0.75 V`, with `V_th+ - V_th-` in `80–280 mV`. Repeat at TT with `T_r = 2100 ns` across twelve local-mismatch trials (per-MOS normal gate offset `σ = 4 mV·µm / sqrt(W·L·m)` in `µm`; passives follow the process corner).
- **Two-node mismatch.** Each of the same twelve TT trials also drives a 5 Mb/s bus run with 45 Ω termination and an 80 nH stub, applying independent local-mismatch draws to Node A and Node B. Both nodes must meet all data-mode voltage, common-mode, timing, power, and logic checks on every draw.
- **Power sequencing.** In `vcc_off` (`VCC = 0, VIO = VIO, txd = VIO, stb = 0`) and `vio_off` (`VCC = VCC, VIO = 0, txd = 0, stb = 0`), applying the same `0..1300 ns` `20 Ω`/leg peer waveform at `CM = VCC/2` requires `|I(canh)|, |I(canl)| <= 20 µA`, `|I(unpowered_supply)| <= 30 µA`, and `|Vdiff - Vdiff_expected| <= 2 mV` on `[125, 230]`, `[430, 620]`, `[750, 830]`, `[965, 1040]`, and `[1170, 1290] ns`. In `restart` (`.tran 1n 1400n 0 1n`, `stb = 0`), one supply ramps `0 -> rail` over `100..200 ns` and the second (`VIO` tied with `TXD`) over `450..550 ns` (both orders tested) while a `20 Ω`/leg peer at `CM = VCC/2` (`3 ns` edges) toggles `[0, 1, 0, 1, 0, 1, 0]` every `200 ns` at `1.6 V` differential (`±0.8 V`); `RXD` must resolve on `[705, 790] ns` (dominant), `[905, 990] ns` (recessive), `[1105, 1190] ns` (dominant), and `[1305, 1390] ns` (recessive).
- **Shorts.** Single DUT (`stb = 0`, `.tran 1n 1350n 0 1n`) with `Rh = Rl = 60 Ω` to `Vcm = VCC/2`, `Cld = 60 pF` (`acanh`–`acanl`), and `Ch = Cl = 65 pF` (`acanh` and `acanl` to `0`); `txd` (`3 ns` edges) commands `VIO` (`0..200 ns`), `0` (`200..700 ns`), `VIO` (`700..900 ns`), `0` (`900..1100 ns`), `VIO` (`1100..1350 ns`). Switch `.model swmod VSWITCH RON=2 ROFF=1e9 VON=1 VOFF=0` driven by `PWL 0 0 310n 0 320n 1 670n 1 680n 0` shorts `acanh-acanl` (`diff`), `acanh-avss` (`high`), or `acanl-avcc` (`low`, post-`0.1 Ω` `vcc` pin). Over `[400, 650] ns` each bus pin must carry `<= 150 mA` absolute current; post-fault windows require recessive & `|Vdiff| < 40 mV` on `[800, 890] ns`, dominant & `Vdiff > 1.45 V` on `[1000, 1090] ns`, and recessive & `|Vdiff| < 40 mV` on `[1210, 1320] ns`.
- **Wake.** Single DUT (`stb = VIO`, `.tran 1n 5500n 0 1n`); `txd` pulses low on `[625, 1075] ns` (`3 ns` edges) while a `20 Ω`/leg peer at `CM = VCC/2` (`3 ns` edges) drives `2.0 V` differential pulses on `[300, 450] ns` (`150 ns` glitch), `[1250, 2050] ns` (`800 ns`), and `[3200, 4200] ns` (`1000 ns`). Time-averaged `I(vcc) + I(vio)` on `[15, 260] ns` must be `0–550 µA`; `RXD >= 0.75 * VIO` throughout `[100, 1220] ns` (rejecting the `150 ns` glitch and `TXD = 0` command); `|Vdiff| <= 40 mV` on `[810, 1000] ns` while `TXD = 0`; and `RXD` must cross `VIO/2` exactly four times delayed strictly within `(150, 600) ns` of `[1250, 2050, 3200, 4200] ns`, with settled logic on `[1850, 2030] ns` (dominant), `[2650, 3180] ns` (recessive), `[3800, 4180] ns` (dominant), and `[4800, 5380] ns` (recessive).
- **Power and SOA (`1 mV` numerical tolerance).** Mean sum of instantaneous delivered port powers at `VCC`, `VIO`, `TXD`, and `STB` `<= 250 mW` per node in every trace; magnitude of time-averaged `TXD` and `STB` currents `<= 25 µA` each; eight-terminal KCL residual `<= 3 µA` per transceiver. All devices must satisfy `|Vgs|, |Vgd|, |Vds| <= 4.0 V` (`nfet_03v3`, `pfet_03v3`), `|Vgs|, |Vgd|, |Vds| <= 6.6 V` (`nfet_06v0`, `pfet_06v0`, `nfet_06v0_nvt`), `|Veb/Vbe|, |Vcb/Vbc|, |Vec/Vce| <= 6.6 V` (vertical `pnp_*`, `npn_*`), MOS/BJT pn-junction forward bias `<= 0.40 V` at `t = 0` DCOP and `<= 0.70 V` across transient, and unconditional global-`0` PMOS n-well isolation `v(0) - v(b) <= 0.40 V` across the entire transient.

All window evaluations include both endpoints by linear interpolation and use trapezoidal time averages. All 30 checks across all graded traces must pass. The modeled voltage range and short tests do not constitute automotive qualification.

## Design Rules & PDK Scope

- **Allowed GF180MCU (Xyce) devices:**
  - **MOSFETs (`M`, `d g s b`):** `nfet_03v3`, `pfet_03v3`, `nfet_06v0`, `pfet_06v0`, `nfet_06v0_nvt` (`w`, `l`, optional `m`; omit `ad`, `as`, `pd`, `ps`, `nf` — diffusion geometry is populated during evaluation).
  - **Vertical BJTs (`X`):** PNP (`c b e`: `pnp_10p00x10p00`, `pnp_05p00x05p00`, `pnp_10p00x00p42`, `pnp_05p00x00p42`); NPN (`c b e s`: `npn_10p00x10p00`, `npn_05p00x05p00`, `npn_00p54x16p00`, `npn_00p54x08p00`, `npn_00p54x04p00`, `npn_00p54x02p00`).
  - **Polysilicon resistors (`X`, `a b sub`):** `ppolyf_u`, `npolyf_u`, `ppolyf_u_1k`, `ppolyf_u_2k`, `ppolyf_u_3k` (`r_width`, `r_length`).
  - **MIM capacitors (`X`, `top bot`):** `cap_mim_1f0ff`, `cap_mim_1f5ff`, `cap_mim_2f0ff` (`c_width`, `c_length`).
  - **Local helper subcircuits (`X`)** defined in `/app/circuit.spi` (note: raw local Xyce decks do not natively scale `X` instances by `m=`, so expand parallel copies locally).
- **Mandatory p-substrate ties to `vss`:** Every NMOS bulk `b`, PNP collector `c`, NPN substrate `s`, and poly-resistor `sub` must connect to `vss`.
- **Self-contained netlist:** Submit only `.subckt` / `.ends` definitions in `/app/circuit.spi` using real PDK devices (no ideal passives/diodes, sources, behavioral models, `.include`/`.lib`/`.param`/`.model`/`.control`/`.ic`/`.nodeset`, or global ground `0`/`gnd` — route ground explicitly via `vss`).
- **Layout area budget:** Estimated layout area ≤ 0.05 mm² per `canfd_bus_trx`.

## Container Simulation Setup

To run standalone Xyce `7.10.0` testbenches in the container (one analysis per deck):
- Run `Xyce -r bench.raw bench.cir`.
- Load the GF180MCU Xyce PDK models and options at the top of your testbench `.cir` file (`ss`: `ss, bjt_ss, res_ss, mimcap_ss, cap_mim`; `ff`: `ff, bjt_ff, res_ff, mimcap_ff, cap_mim`):

```spice
.include "/opt/gf180/pdk/gf180mcuD/libs.tech/xyce/design.xyce"
.lib "/opt/gf180/pdk/gf180mcuD/libs.tech/xyce/sm141064.xyce" typical
.lib "/opt/gf180/pdk/gf180mcuD/libs.tech/xyce/sm141064.xyce" bjt_typical
.lib "/opt/gf180/pdk/gf180mcuD/libs.tech/xyce/sm141064.xyce" res_typical
.lib "/opt/gf180/pdk/gf180mcuD/libs.tech/xyce/sm141064.xyce" mimcap_typical
.lib "/opt/gf180/pdk/gf180mcuD/libs.tech/xyce/sm141064.xyce" cap_mim
.options device temp=27
.options timeint reltol=0.0002
.include "/app/circuit.spi"
```

## Scoring

- **Strict pass (`reward = 1`):** Requires every functional, performance, signoff, power, and layout-area requirement above to pass across all graded conditions (`0` otherwise).
- **Performance-gated PPA Score (`[0, 1]`):** Once every functional, performance, and signoff check passes and the estimated layout area does not exceed `10×` the area limit (`0.05 mm²`), partial credit is awarded when power or layout area exceeds budget: `PPA Score = 0.5 · min(1, P_max / P) + 0.5 · min(1, A_max / A)` (using the worst-case normal active node power across non-`fault` traces; short-circuit `fault` traces are excluded from the PPA ranking power axis), capped at `1.0` on full pass. Passing designs are then compared on power and layout area, where lower is better, so once every requirement is met keep reducing both as far as you can. Estimate layout area yourself from your device sizes, multipliers and passives. Any functional, performance, signoff, or `> 10×` area violation scores `0`.
