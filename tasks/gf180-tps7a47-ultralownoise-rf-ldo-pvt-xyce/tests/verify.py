#!/usr/bin/env python3
"""Grade /app/circuit.spi, a 5-terminal GF180MCU 3.30 V / 100 mA ultra-low-noise RF LDO
simulated with Xyce 7.10 across five process corners, -40 C to +125 C (including hidden 85 C),
3.60 V to 5.50 V supply, 0 mA to 100 mA load with exact KCL I_gnd and finite-impedance EN metering,
10 Hz-100 kHz integrated output noise using external NR pin (with shadow .op & SOA),
wideband 10 Hz-10 MHz PSRR (1 kHz & 100 kHz), true en=0/0.4 V shutdown, cold uic enable/disable
sequence, fast 1 mA <-> 100 mA load steps across 1..47 uF C_OUT, and line-step / 0 mA cap stability.
"""
from __future__ import annotations

import concurrent.futures
from collections import Counter
import json
import math
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import check_circuit as cc  # noqa: E402
import tps7a47_metrics as m  # noqa: E402
import tps7a47_sim as sim  # noqa: E402
from utils import write_results  # noqa: E402

TASK_ID = "gf180-tps7a47-ultralownoise-rf-ldo-pvt-xyce"
OUTPUT = Path("/logs/verifier")
BENCHES = HERE / "benches"
CIRCUIT = Path("/app/circuit.spi")

# ---- public electrical contract (/app/spec/README.md) ----------------------------------------------------------
VOUT_TARGET_V = m.VOUT_TARGET_V
VOUT_NOM_TOL = 0.010              # +-1.0 % at tt, 4.30 V, 27 C, 0 mA (3.267..3.333 V)
VOUT_PVT_TOL = 0.025              # +-2.5 % across all PVT, line, load (3.2175..3.3825 V)
LINE_REG_MAX_V_PER_V = 3.0e-3     # <= 3.0 mV/V across 3.60..5.50 V (0 mA & 100 mA)
LOAD_REG_MAX_V = 2.0e-3           # <= 2.0 mV full span across 0..100 mA
DROPOUT_MAX_V = 0.200             # <= 200 mV at 100 mA across PVT
NOISE_NOM_MAX_V = 10.0e-6         # <= 10.0 uVrms (10 Hz..100 kHz) at tt, 4.30 V, 27 C, 50 mA
NOISE_PVT_MAX_V = 15.0e-6         # <= 15.0 uVrms across all PVT & loads (1, 50, 100 mA)
PSRR_43_1K_MIN_DB = 70.0          # >= 70 dB at 1 kHz, VIN = 4.30 / 5.50 V
PSRR_43_100K_MIN_DB = 50.0        # >= 50 dB at 100 kHz, VIN = 4.30 / 5.50 V
PSRR_38_1K_MIN_DB = 60.0          # >= 60 dB at 1 kHz, VIN = 3.80 V (500 mV headroom)
PSRR_38_100K_MIN_DB = 40.0        # >= 40 dB at 100 kHz, VIN = 3.80 V
PSRR_PEAK_MAX_DB = -35.0          # <= -35 dB max supply-to-output transfer (PSRR >= 35 dB, 10 Hz..10 MHz)
IQ_NOM_MAX_A = 180.0e-6           # <= 180 uA no-load at tt, 4.30 V, 27 C
IQ_PVT_MAX_A = 250.0e-6           # <= 250 uA no-load across PVT & 3.60..5.50 V
IGND_LOADED_MAX_A = 350.0e-6      # <= 350 uA exact KCL I_gnd across 0..100 mA, dropout, OP, plateaus
STARTUP_AVG_IGND_MAX_A = 1.5e-3   # <= 1.5 mA window-avg I_gnd during enable wake-up
IEN_MAX_A = 2.0e-6                # <= 2.0 uA enable pin DC / transient window-avg current across PVT
IEN_TRAN_PEAK_MAX_A = 5.0e-6      # <= 5.0 uA enable pin post-5 us edge-blanked transient peak
SHDN_ISUP_MAX_A = 5.0e-6          # <= 5.0 uA shutdown supply/ground current (en=0 & 0.4 V)
SHDN_VOUT_MAX_V = 50.0e-3         # <= 50 mV shutdown output voltage (100 kOhm bleed)
STARTUP_PRE_VOUT_MAX_V = 50.0e-3  # <= 50 mV before enable (no t=0 back-powering)
STARTUP_PRE_ISUP_MAX_A = 5.0e-6   # <= 5.0 uA before enable
STARTUP_SETTLE_MAX_S = 1.0e-3     # <= 1.0 ms wake-up into fixed 3.300 V +-2.5 %
STARTUP_PEAK_MAX_V = 3.55         # <= 3.55 V peak wake-up overshoot
STARTUP_RIPPLE_MAX_V = 5.0e-3     # <= 5.0 mV pp settled ripple
STARTUP_DIS_VOUT_MAX_V = 100.0e-3 # <= 100 mV after disable (active output discharge)
STARTUP_DIS_ISUP_MAX_A = 5.0e-6   # <= 5.0 uA after disable
STEP_DEV_1U_MAX_V = 0.150         # <= 150 mV peak dev around 3.300 V at C_OUT = 1 uF
STEP_DEV_HI_MAX_V = 0.100         # <= 100 mV peak dev around 3.300 V at C_OUT = 10 / 47 uF
STEP_SETTLE_MAX_S = 100.0e-6      # <= 100 us settling into post-step DC +-10 mV
STEP_RIPPLE_MAX_V = 5.0e-3        # <= 5.0 mV pp plateau ripple
LINE_STEP_DEV_MAX_V = 60.0e-3     # <= 60 mV peak dev on 3.80 <-> 5.30 V line step
LINE_STEP_SETTLE_MAX_S = 100.0e-6 # <= 100 us settling on line step
STAB_RIPPLE_MAX_V = 5.0e-3        # <= 5.0 mV pp on 0 mA stability copies

# State-consistency tolerances
STATE_VOP_ERR_MAX_V = 15.0e-3

# Function gate bounds
GATE_VOUT = (2.80, 3.80)

# ---- hidden verification matrix (never leaked to /app/) --------------------------------------------------------
CORNERS = ("tt", "ss", "ff", "sf", "fs")
CORE_TEMPS = (-40, 27, 125)
EXTREME_TEMPS = (-40, 125)
LINE_TEMPS = (-40, 27, 85, 125)  # 85 C is a hidden temperature not in public dev benches

SIM_TIMEOUT_S = {
    "dc_load": 90,
    "line": 90,
    "shdn": 60,
    "dropout": 90,
    "ac": 90,
    "noise": 60,
    "startup": 120,
    "load_step": 90,
    "line_step": 90,
    "cap_stab": 90,
}


def cases() -> list[dict]:
    out: list[dict] = []
    # 1. Single-DUT DC load sweeps (0..100 mA in 5 mA steps plus 1 mA): 10 runs across 5 corners, -40/27/125 C, 3.60/4.30/5.50 V
    for c, t, v in (
        ("tt", 27, 4.30), ("ss", -40, 4.30), ("ss", 125, 4.30), ("ff", -40, 4.30), ("ff", 125, 4.30),
        ("sf", 125, 4.30), ("fs", -40, 4.30),
        ("ss", -40, 3.60), ("ss", 125, 3.60), ("ff", 125, 5.50),
    ):
        out.append({"bench": "dc_load", "corner": c, "vin": v, "temp": t})

    # 2. Line regulation sweeps at 0/100 mA. Four 50 mA DC references accompany the line steps below.
    for c, t, ven in (
        ("tt", 27, "2.0"), ("tt", 85, "2.0"), ("ss", -40, "{vin_s}"), ("ss", 125, "{vin_s}"),
        ("ff", 125, "{vin_s}"), ("sf", 125, "{vin_s}"), ("fs", -40, "{vin_s}"),
    ):
        out.append({"bench": "line", "corner": c, "vin": None, "temp": t, "iload": "0", "iload_a": 0.0, "ven": ven})
    for c, t, ven in (("tt", 27, "2.0"), ("ss", 125, "{vin_s}"), ("ff", 125, "{vin_s}")):
        out.append({"bench": "line", "corner": c, "vin": None, "temp": t, "iload": "100m", "iload_a": 0.100, "ven": ven})

    # 3. Shutdown sweeps (en = 0.0 V & 0.4 V across 3.60..5.50 V): 9 runs across 5 corners & -40/27/85/125 C
    for c, t in (
        ("tt", 27), ("tt", 85), ("ss", -40), ("ss", 125),
        ("ff", -40), ("ff", 85), ("ff", 125), ("sf", 125), ("fs", -40),
    ):
        out.append({"bench": "shdn", "corner": c, "vin": None, "temp": t})

    # 4. Dropout sweeps (3.60..3.00 V @ 100 mA): 7 runs covering all 5 corners & -40/27/125 C
    for c, t in (("tt", 27), ("ss", -40), ("ss", 125), ("ff", -40), ("ff", 125), ("sf", 125), ("fs", -40)):
        out.append({"bench": "dropout", "corner": c, "vin": 3.60, "temp": t})

    # 5. Single-DUT wideband AC PSRR (10 Hz..10 MHz, C_NR=100 nF): 9 runs across 5 corners, 3.80/4.30/5.50 V & 1/50/100 mA
    for c, t in (("tt", 27), ("ss", 125), ("ff", 125), ("sf", 125), ("fs", -40)):
        out.append({"bench": "ac", "corner": c, "vin": 4.30, "temp": t, "iload": "50m", "cnr": "100n"})
    for c, t in (("tt", 27), ("ss", 125)):
        out.append({"bench": "ac", "corner": c, "vin": 3.80, "temp": t, "iload": "50m", "cnr": "100n"})
    out.append({"bench": "ac", "corner": "ff", "vin": 5.50, "temp": 125, "iload": "100m", "cnr": "100n"})
    out.append({"bench": "ac", "corner": "tt", "vin": 4.30, "temp": 27, "iload": "1m", "cnr": "100n"})

    # 6. Output noise (10 Hz..100 kHz, C_NR=100 nF): 7 runs across 5 corners, -40/27/125 C & 1/50/100 mA
    for c, t in (("tt", 27), ("ss", -40), ("ss", 125), ("sf", 125), ("fs", -40)):
        out.append({"bench": "noise", "corner": c, "vin": 4.30, "temp": t, "iload": "50m", "cnr": "100n"})
    for c, t, il in (("tt", 27, "100m"), ("ff", 125, "1m")):
        out.append({"bench": "noise", "corner": c, "vin": 4.30, "temp": t, "iload": il, "cnr": "100n"})

    # 7. Cold uic startup & disable sequence (C_NR = 100 nF/10 mA & 10 nF/50 mA): 5 runs.
    # At cold FF, use supply continuation to reach the startup DC points at 5.50 V.
    # The line-step sweep below already supplies the 50 mA point at the same bias.
    out.append({"bench": "line", "corner": "ff", "vin": None, "temp": -40, "iload": "10m", "iload_a": 0.010, "ven": "2.0"})
    for c, t, v in (("tt", 27, 4.30), ("ss", -40, 3.60), ("ss", 125, 3.60), ("ff", -40, 5.50), ("ff", 125, 5.50)):
        out.append({"bench": "startup", "corner": c, "vin": v, "temp": t})

    # 8. Single-DUT fast load-step transients (1 mA <-> 100 mA across 1 uF, 10 uF, 47 uF & 100 mOhm/10 nF): 6 runs
    for c, t, v, cout, esr, cnr, cap_u in (
        ("tt", 27, 4.30, "1u", "5m", "100n", 1.0),
        ("tt", 27, 4.30, "10u", "10m", "100n", 10.0),
        ("tt", 27, 4.30, "10u", "100m", "10n", 10.0),
        ("ss", -40, 3.60, "1u", "5m", "100n", 1.0),
        ("ss", 125, 3.60, "10u", "10m", "100n", 10.0),
        ("ff", 125, 5.50, "47u", "5m", "100n", 47.0),
    ):
        out.append({
            "bench": "load_step", "corner": c, "vin": v, "temp": t,
            "cout": cout, "esr": esr, "cnr": cnr, "cap_uf": cap_u,
        })

    # 9. Single-DUT line-step transients (3.80 <-> 5.30 V, 50 mA): 4 runs
    for c, t in (("tt", 27), ("tt", 85), ("ss", 125), ("ff", -40)):
        out.append({"bench": "line", "corner": c, "vin": None, "temp": t, "iload": "50m", "iload_a": 0.050, "ven": "2.0"})
        out.append({"bench": "line_step", "corner": c, "vin": None, "temp": t})

    # 10. Single-DUT 0 mA wide-cap stability (1 uF/10 nF, 10 uF/100 mOhm, 47 uF/470 nF): 4 runs
    for c, t, cout, esr, cnr in (
        ("tt", 27, "1u", "5m", "10n"),
        ("tt", 27, "10u", "100m", "100n"),
        ("ss", 125, "47u", "5m", "470n"),
        ("ff", 125, "1u", "5m", "10n"),
    ):
        out.append({"bench": "cap_stab", "corner": c, "vin": 4.30, "temp": t, "cout": cout, "esr": esr, "cnr": cnr})
    return out


def label(case: dict) -> str:
    parts = [case["bench"], case["corner"]]
    if case.get("vin") is not None:
        parts.append(f"{case['vin']:.2f}V")
    if case.get("temp") is not None:
        parts.append(f"{case['temp']}C")
    if case.get("iload"):
        parts.append(case["iload"])
    if case.get("cout"):
        parts.append(f"C{case['cout']}/{case.get('esr','')}/NR{case.get('cnr','')}")
    return "/".join(parts)


def simulate(case: dict) -> dict:
    row = {**case, "label": label(case)}
    tpl = (BENCHES / f"tb_{case['bench']}.cir").read_text()
    deck = sim.render(
        tpl,
        corner=case["corner"],
        supply=case["vin"] if case.get("vin") is not None else m.NOMINAL_SUPPLY_V,
        temp=case["temp"] if case.get("temp") is not None else m.NOMINAL_TEMP_C,
        circuit=str(CIRCUIT),
        iload=case.get("iload", "50m"),
        ven=case.get("ven", "2.0"),
        cout=case.get("cout", "10u"),
        esr=case.get("esr", "10m"),
        cnr=case.get("cnr", "100n"),
    )
    started = time.monotonic()
    try:
        plots, rules, _, noise_data = sim.run(deck, timeout=SIM_TIMEOUT_S[case["bench"]])
    except (sim.RunError, m.MeasurementError) as error:
        row["seconds"] = round(time.monotonic() - started, 1)
        return {**row, "error": str(error)}
    row["seconds"] = round(time.monotonic() - started, 1)
    if rules:
        row["rules"] = rules
    row["_sim"] = (plots, noise_data, deck)
    return row


def _iload_ma(spec: str | None) -> int:
    if not spec:
        return 0
    s = spec.strip().lower()
    if s.endswith("m"):
        return round(float(s[:-1]))
    return round(float(s) * 1e3)


def _match_dc(
    dc_targets: dict[tuple[str, int, int, int], tuple[float, float]],
    corner: str,
    vin_cv: int,
    temp: int,
    iload_ma: int,
    v_meas: float,
    ig_meas: float,
) -> tuple[float, float, float, float]:
    """Compare against a measured DC operating point at the same bias."""
    key = (corner, vin_cv, temp, iload_ma)
    if key not in dc_targets:
        raise m.MeasurementError(f"missing DC reference at {key}")
    dc_v, dc_iq = dc_targets[key]
    try:
        return dc_v, dc_iq, *m.state_errors(v_meas, ig_meas, dc_v, dc_iq)
    except m.MeasurementError as exc:
        raise m.MeasurementError(f"{exc} at {key}") from exc


def reduce_row(row: dict, dc_targets: dict[tuple[str, int, int, int], tuple[float, float]]) -> dict:
    plots, noise_data, deck = row.pop("_sim")
    try:
        bench = row["bench"]
        if bench == "dc_load":
            row.update(m.dc_load(plots[0]))
        elif bench == "line":
            row.update(m.dc_line(plots[0], iload_a=row.get("iload_a", 0.0)))
        elif bench == "shdn":
            row.update(m.dc_shdn(plots[0]))
        elif bench == "dropout":
            row.update(m.dc_dropout(plots[0]))
        elif bench == "ac":
            ops = [p for p in plots if "ac analysis" not in p.name.lower()]
            acs = [p for p in plots if "ac analysis" in p.name.lower()]
            if not ops or not acs:
                return {**row, "error": f"expected OP+AC plots, got {len(ops)} OP / {len(acs)} AC"}
            row.update(m.ac_psrr(ops[0], acs[0]))
            res = _match_dc(
                dc_targets, row["corner"], round(row["vin"] * 100), int(row["temp"]),
                _iload_ma(row.get("iload")), row["vop"], row["ignd"],
            )
            row["dc_v"], row["dc_iq"], row["v_op_err"], row["iq_mismatch"] = res
        elif bench == "noise":
            if noise_data is None or not plots:
                return {**row, "error": "missing noise CSV or shadow .op plot"}
            row.update(m.noise_metrics(*noise_data))
            nop = m.noise_op(plots[0])
            row.update(nop)
            res = _match_dc(
                dc_targets, row["corner"], round(row["vin"] * 100), int(row["temp"]),
                _iload_ma(row.get("iload")), nop["noise_op_v"], nop["noise_op_ignd"],
            )
            row["dc_v"], row["dc_iq"], row["v_op_err"], row["iq_mismatch"] = res
        elif bench == "startup":
            copies = m.startup_metrics(plots[0], m.transient_stop(deck))
            for c in copies:
                res = _match_dc(
                    dc_targets, row["corner"], round(row["vin"] * 100), int(row["temp"]),
                    int(c["iload_ma"]), c["final_v"], c["final_ignd"],
                )
                c["dc_v"], c["dc_iq"], c["v_op_err"], c["iq_mismatch"] = res
            row["copies"] = copies
        elif bench in ("load_step", "line_step"):
            corner, temp = row["corner"], int(row["temp"])
            if bench == "load_step":
                vin_cv = round(row["vin"] * 100)
                hi_key, lo_key = (corner, vin_cv, temp, 100), (corner, vin_cv, temp, 1)
                measure = m.load_step_single
            else:
                hi_key, lo_key = (corner, 530, temp, 50), (corner, 380, temp, 50)
                measure = m.line_step_single
            for key in (hi_key, lo_key):
                if key not in dc_targets:
                    raise m.MeasurementError(f"missing DC reference at {key}")
            row.update(measure(
                plots[0], m.transient_stop(deck), dc_hi=dc_targets[hi_key][0], dc_lo=dc_targets[lo_key][0],
            ))
            hi = _match_dc(dc_targets, *hi_key, row["mean_hi_v"], row["ignd_hi"])
            lo = _match_dc(dc_targets, *lo_key, row["mean_lo_v"], row["ignd_lo"])
            row["dc_hi_v"], row["dc_hi_iq"] = hi[:2]
            row["dc_lo_v"], row["dc_lo_iq"] = lo[:2]
            row["v_op_err"] = max(hi[2], lo[2])
            row["iq_mismatch"] = max(hi[3], lo[3])
            row["v_worst"] = "/hi" if hi[2] >= lo[2] else "/lo"
            row["iq_worst"] = "/hi" if hi[3] >= lo[3] else "/lo"
        elif bench == "cap_stab":
            row.update(m.cap_stab_single(plots[0], m.transient_stop(deck)))
            res = _match_dc(
                dc_targets, row["corner"], 430, int(row["temp"]),
                0, row["mean_v"], row["final_iq"],
            )
            row["dc_v"], row["dc_iq"], row["v_op_err"], row["iq_mismatch"] = res
    except (m.MeasurementError, ValueError, KeyError, IndexError) as error:
        return {**row, "error": f"missing or invalid waveform: {error}"}
    return row


def _state_coverage_note(rows: list[dict]) -> str:
    """Require each planned state check once, even if an entire result row went missing."""
    kinds = {"ac", "noise", "startup", "load_step", "line_step", "cap_stab"}
    expected = Counter(label(case) for case in cases() if case["bench"] in kinds)
    received = Counter(row["label"] for row in rows if row["bench"] in kinds)
    notes = []
    for reason, delta in (("missing", expected - received), ("extra", received - expected)):
        if delta:
            notes.append(f"{reason} state runs: {', '.join(list(delta.elements())[:3])}")
    for row in rows:
        if row["bench"] == "startup" and "error" not in row:
            if Counter(c["iload_ma"] for c in row["copies"]) != Counter((10, 50)):
                notes.append(f"{row['label']} requires both 10 and 50 mA startup copies")
    return " [" + "; ".join(notes) + "]" if notes else ""


def score(rows: list[dict], rules: list[str]) -> tuple[list[tuple[str, bool, str]], list[tuple[str, bool, str]]]:
    """Return (10 performance checks, 3 integrity & gate checks)."""
    def runs(bench: str):
        used = [r for r in rows if r["bench"] == bench]
        failed = [f"{r['label']}: {r['error']}" for r in used if "error" in r]
        note = f" [incomplete: {'; '.join(failed[:3])}]" if failed else ""
        return [r for r in used if "error" not in r], note

    def worst(items, key, high: bool = True):
        items = list(items)
        return (max if high else min)(items, key=key) if items else None

    checks: list[tuple[str, bool, str]] = []
    dcs, dc_note = runs("dc_load")
    lines_r, line_note = runs("line")
    shdns, shdn_note = runs("shdn")
    dos, do_note = runs("dropout")
    acs, ac_note = runs("ac")
    noises, noise_note = runs("noise")
    starts, st_note = runs("startup")
    steps, step_note = runs("load_step")
    lsteps, lstep_note = runs("line_step")
    cstabs, cstab_note = runs("cap_stab")

    # 1. Output voltage accuracy (nominal +-1.0 %, PVT/line/load +-2.5 %)
    nom_dc = [r for r in dcs if r["corner"] == "tt" and r["temp"] == m.NOMINAL_TEMP_C and math.isclose(r["vin"], 4.30)]
    nom_v = nom_dc[0]["vout_0ma"] if nom_dc else None
    all_v_lo = [(r["vout_min"], r["label"]) for r in dcs + lines_r]
    all_v_hi = [(r["vout_max"], r["label"]) for r in dcs + lines_r]
    lo_v = worst(all_v_lo, lambda x: x[0], high=False)
    hi_v = worst(all_v_hi, lambda x: x[0], high=True)
    band = (VOUT_TARGET_V * (1 - VOUT_PVT_TOL), VOUT_TARGET_V * (1 + VOUT_PVT_TOL))
    nom_band = (VOUT_TARGET_V * (1 - VOUT_NOM_TOL), VOUT_TARGET_V * (1 + VOUT_NOM_TOL))
    v_note = dc_note + line_note
    v_ok = (
        nom_v is not None
        and bool(lo_v and hi_v)
        and not v_note
        and nom_band[0] <= nom_v <= nom_band[1]
        and band[0] <= lo_v[0]
        and hi_v[0] <= band[1]
    )
    checks.append(
        (
            "vout_accuracy",
            v_ok,
            (
                f"nom={nom_v:.4f} V ({nom_band[0]:.3f}..{nom_band[1]:.3f} V), "
                f"PVT={lo_v[0]:.4f} V ({lo_v[1]}) to {hi_v[0]:.4f} V ({hi_v[1]}) "
                f"(limit {band[0]:.4f}..{band[1]:.4f} V)"
                if (nom_v is not None and lo_v and hi_v)
                else "no result"
            )
            + v_note,
        )
    )

    # 2. Line and load regulation
    w_line = worst((r for r in lines_r if r["iload_a"] in (0.0, 0.100)), lambda r: r["line_reg_v_per_v"])
    w_load = worst(dcs, lambda r: r["load_reg_v"])
    reg_ok = (
        bool(w_line and w_load)
        and not v_note
        and w_line["line_reg_v_per_v"] <= LINE_REG_MAX_V_PER_V
        and w_load["load_reg_v"] <= LOAD_REG_MAX_V
    )
    checks.append(
        (
            "line_load_regulation",
            reg_ok,
            (
                f"line={w_line['line_reg_v_per_v']*1e3:.3f} mV/V ({w_line['label']}, <= {LINE_REG_MAX_V_PER_V*1e3:g} mV/V), "
                f"load={w_load['load_reg_v']*1e3:.2f} mV ({w_load['label']}, <= {LOAD_REG_MAX_V*1e3:g} mV)"
                if (w_line and w_load)
                else "no result"
            )
            + v_note,
        )
    )

    # 3. Dropout voltage at 100 mA
    w_do = worst(dos, lambda r: r["vdo_v"])
    min_v36 = worst(dos, lambda r: r["v_at_360"], high=False)
    do_ok = (
        bool(dos)
        and not do_note
        and 0.0 <= w_do["vdo_v"] <= DROPOUT_MAX_V
        and min_v36["v_at_360"] >= band[0]
    )
    checks.append(
        (
            "dropout_voltage",
            do_ok,
            (
                f"worst V_DO={w_do['vdo_v']*1e3:.1f} mV at {w_do['label']} (<= {DROPOUT_MAX_V*1e3:g} mV), "
                f"min V(3.60V/100mA)={min_v36['v_at_360']:.4f} V ({min_v36['label']})"
                if dos
                else "no result"
            )
            + do_note,
        )
    )

    # 4. Ultra-low integrated output noise (10 Hz..100 kHz with C_NR = 100 nF)
    nom_n = [r for r in noises if r["corner"] == "tt" and r["temp"] == m.NOMINAL_TEMP_C and r.get("iload") == "50m"]
    w_n = worst(noises, lambda r: r["vrms_10_100k_v"])
    noise_ok = (
        len(nom_n) == 1
        and bool(w_n)
        and not noise_note
        and nom_n[0]["vrms_10_100k_v"] <= NOISE_NOM_MAX_V
        and w_n["vrms_10_100k_v"] <= NOISE_PVT_MAX_V
    )
    checks.append(
        (
            "output_noise",
            noise_ok,
            (
                f"nom={nom_n[0]['vrms_10_100k_v']*1e6:.2f} uVrms (<= {NOISE_NOM_MAX_V*1e6:g}), "
                f"worst={w_n['vrms_10_100k_v']*1e6:.2f} uVrms at {w_n['label']} (<= {NOISE_PVT_MAX_V*1e6:g})"
                if (nom_n and w_n)
                else "no result"
            )
            + noise_note,
        )
    )

    # 5. Wideband PSRR (1 kHz & 100 kHz at 4.30/5.50 V and low-headroom 3.80 V, plus <= -35 dB peak)
    ac_hi = [r for r in acs if r["vin"] >= 4.0]
    ac_38 = [r for r in acs if r["vin"] < 4.0]
    w_h1k = worst(ac_hi, lambda r: r["psrr_1k_db"], high=False)
    w_h100k = worst(ac_hi, lambda r: r["psrr_100k_db"], high=False)
    w_38_1k = worst(ac_38, lambda r: r["psrr_1k_db"], high=False)
    w_38_100k = worst(ac_38, lambda r: r["psrr_100k_db"], high=False)
    w_pk = worst(acs, lambda r: r["peak_tf_db"], high=True)
    psrr_ok = (
        bool(ac_hi and ac_38 and w_pk)
        and not ac_note
        and w_h1k["psrr_1k_db"] >= PSRR_43_1K_MIN_DB
        and w_h100k["psrr_100k_db"] >= PSRR_43_100K_MIN_DB
        and w_38_1k["psrr_1k_db"] >= PSRR_38_1K_MIN_DB
        and w_38_100k["psrr_100k_db"] >= PSRR_38_100K_MIN_DB
        and w_pk["peak_tf_db"] <= PSRR_PEAK_MAX_DB
    )
    checks.append(
        (
            "psrr_wideband",
            psrr_ok,
            (
                f"4.3/5.5V: 1k={w_h1k['psrr_1k_db']:.1f}dB ({w_h1k['label']}, >={PSRR_43_1K_MIN_DB:g}), "
                f"100k={w_h100k['psrr_100k_db']:.1f}dB (>={PSRR_43_100K_MIN_DB:g}); "
                f"3.8V: 1k={w_38_1k['psrr_1k_db']:.1f}dB (>={PSRR_38_1K_MIN_DB:g}), "
                f"100k={w_38_100k['psrr_100k_db']:.1f}dB ({w_38_100k['label']}, >={PSRR_38_100K_MIN_DB:g}); "
                f"peak={w_pk['peak_tf_db']:.1f}dB (<= {PSRR_PEAK_MAX_DB:g})"
                if (ac_hi and ac_38 and w_pk)
                else "no result"
            )
            + ac_note,
        )
    )

    # 6. Quiescent current, exact KCL loaded I_gnd, startup avg I_gnd, |I(en)| & NR voltage bounds
    nom_iq = nom_dc[0]["iq_0ma"] if nom_dc else None
    iq_0ma_pts = (
        [(r["iq_0ma"], r["label"]) for r in dcs]
        + [(r["ignd_max"], r["label"]) for r in lines_r if r.get("iload_a", 0.0) == 0.0]
        + [(r["final_iq"], r["label"]) for r in cstabs]
    )
    ignd_ld_pts = (
        [(r["ignd_max"], r["label"]) for r in dcs]
        + [(r["ignd_max"], r["label"]) for r in lines_r]
        + [(r["ignd_do_max"], r["label"]) for r in dos]
        + [(r["ignd"], r["label"]) for r in acs]
        + [(r["noise_op_ignd"], r["label"]) for r in noises]
        + [(c["final_ignd"], f"{r['label']}/{c['copy']}") for r in starts for c in r["copies"]]
        + [(max(r["ignd_hi"], r["ignd_lo"]), r["label"]) for r in steps + lsteps]
    )
    st_avg_ig_pts = [(c["on_avg_ignd"], f"{r['label']}/{c['copy']}") for r in starts for c in r["copies"]]
    ien_pts = (
        [(r["ien_max"], r["label"]) for r in dcs + lines_r + steps]
        + [(r["shdn_ien_max"], r["label"]) for r in shdns]
        + [(r["ien_do_max"], r["label"]) for r in dos]
        + [(r["ien"], r["label"]) for r in acs]
        + [(r["noise_op_ien"], r["label"]) for r in noises]
        + [(c["final_ien"], f"{r['label']}/{c['copy']}") for r in starts for c in r["copies"]]
        + [(c["ien_avg"], f"{r['label']}/{c['copy']}(avg)") for r in starts for c in r["copies"]]
        + [(c["on_avg_ien"], f"{r['label']}/{c['copy']}(on_avg)") for r in starts for c in r["copies"]]
        + [(r["ien_avg"], f"{r['label']}(avg)") for r in steps + lsteps + cstabs]
    )
    ien_pk_pts = (
        [(c["ien_pk"], f"{r['label']}/{c['copy']}(pk)") for r in starts for c in r["copies"]]
        + [(r["ien_pk"], f"{r['label']}(pk)") for r in steps + lsteps + cstabs]
    )
    nr_ok = (
        all(-0.05 <= r["vnr_min"] and r["vnr_max"] <= r["vin"] + 0.05 for r in dcs)
        and all(r["nr_in_bounds"] for r in lines_r)
        and all(-0.05 <= r["noise_op_nr"] <= r["vin"] + 0.05 for r in noises)
        and all(-0.05 <= r["vnr"] <= r["vin"] + 0.05 for r in acs)
        and all(-0.05 <= c["vnr_min"] and c["vnr_max"] <= r["vin"] + 0.05 for r in starts for c in r["copies"])
    )
    w_iq = worst(iq_0ma_pts, lambda x: x[0])
    w_ig = worst(ignd_ld_pts, lambda x: x[0])
    w_stg = worst(st_avg_ig_pts, lambda x: x[0])
    w_ien = worst(ien_pts, lambda x: x[0])
    w_ien_pk = worst(ien_pk_pts, lambda x: x[0])
    iq_note = dc_note + line_note + shdn_note + do_note + ac_note + noise_note + st_note + step_note + lstep_note + cstab_note
    iq_ok = (
        nom_iq is not None
        and bool(w_iq and w_ig and w_stg and w_ien and w_ien_pk)
        and not iq_note
        and 0.0 < nom_iq <= IQ_NOM_MAX_A
        and w_iq[0] <= IQ_PVT_MAX_A
        and w_ig[0] <= IGND_LOADED_MAX_A
        and w_stg[0] <= STARTUP_AVG_IGND_MAX_A
        and w_ien[0] <= IEN_MAX_A
        and w_ien_pk[0] <= IEN_TRAN_PEAK_MAX_A
        and nr_ok
    )
    checks.append(
        (
            "quiescent_and_pin_current",
            iq_ok,
            (
                f"nom={nom_iq*1e6:.1f} uA (<={IQ_NOM_MAX_A*1e6:g}), "
                f"0mA_max={w_iq[0]*1e6:.1f} uA ({w_iq[1]}, <={IQ_PVT_MAX_A*1e6:g}), "
                f"loaded_Ignd={w_ig[0]*1e6:.1f} uA ({w_ig[1]}, <={IGND_LOADED_MAX_A*1e6:g}), "
                f"st_avg={w_stg[0]*1e6:.0f} uA (<={STARTUP_AVG_IGND_MAX_A*1e6:g}), "
                f"|Ien|={w_ien[0]*1e9:.2f} nA ({w_ien[1]}, <={IEN_MAX_A*1e6:g} uA), "
                f"|Ien_pk|={w_ien_pk[0]*1e9:.2f} nA (<={IEN_TRAN_PEAK_MAX_A*1e6:g} uA), nr_ok={nr_ok}"
                if (nom_iq is not None and w_iq and w_ig and w_stg and w_ien and w_ien_pk)
                else "no result"
            )
            + iq_note,
        )
    )

    # 7. Shutdown mode (en = 0.0 V & 0.4 V across 3.60..5.50 V & PVT)
    w_sh_i = worst(shdns, lambda r: r["shdn_isup_max"])
    w_sh_v = worst(shdns, lambda r: r["shdn_vout_max"])
    shdn_ok = (
        bool(shdns)
        and not shdn_note
        and w_sh_i["shdn_isup_max"] <= SHDN_ISUP_MAX_A
        and w_sh_v["shdn_vout_max"] <= SHDN_VOUT_MAX_V
    )
    checks.append(
        (
            "shutdown_mode",
            shdn_ok,
            (
                f"worst I_SHDN={w_sh_i['shdn_isup_max']*1e6:.3f} uA ({w_sh_i['label']}, <= {SHDN_ISUP_MAX_A*1e6:g} uA), "
                f"V_OUT={w_sh_v['shdn_vout_max']*1e3:.3f} mV ({w_sh_v['label']}, <= {SHDN_VOUT_MAX_V*1e3:g} mV)"
                if shdns
                else "no result"
            )
            + shdn_note,
        )
    )

    # 8. Cold uic enable wake-up & disable sequence
    st_copies = [(r, c) for r in starts for c in r["copies"]]
    w_pre_v = worst(st_copies, lambda x: x[1]["pre_vout_max"])
    w_pre_i = worst(st_copies, lambda x: x[1]["pre_isup_max"])
    w_st_set = worst(st_copies, lambda x: x[1]["settle_s"])
    w_st_pk = worst(st_copies, lambda x: x[1]["peak_v"])
    w_st_rip = worst(st_copies, lambda x: x[1]["ripple_v"])
    w_dis_v = worst(st_copies, lambda x: x[1]["dis_vout_max"])
    w_dis_i = worst(st_copies, lambda x: x[1]["dis_isup_max"])
    st_ok = (
        bool(st_copies)
        and not st_note
        and w_pre_v[1]["pre_vout_max"] <= STARTUP_PRE_VOUT_MAX_V
        and w_pre_i[1]["pre_isup_max"] <= STARTUP_PRE_ISUP_MAX_A
        and w_st_set[1]["settle_s"] <= STARTUP_SETTLE_MAX_S
        and w_st_pk[1]["peak_v"] <= STARTUP_PEAK_MAX_V
        and w_st_rip[1]["ripple_v"] <= STARTUP_RIPPLE_MAX_V
        and w_dis_v[1]["dis_vout_max"] <= STARTUP_DIS_VOUT_MAX_V
        and w_dis_i[1]["dis_isup_max"] <= STARTUP_DIS_ISUP_MAX_A
    )
    checks.append(
        (
            "startup_and_enable_sequence",
            st_ok,
            (
                f"pre_v={w_pre_v[1]['pre_vout_max']*1e3:.2f} mV, pre_i={w_pre_i[1]['pre_isup_max']*1e6:.2f} uA, "
                f"settle={w_st_set[1]['settle_s']*1e6:.0f} us ({w_st_set[0]['label']}/{w_st_set[1]['copy']}, <= {STARTUP_SETTLE_MAX_S*1e6:g} us), "
                f"pk={w_st_pk[1]['peak_v']:.3f} V ({w_st_pk[0]['label']}/{w_st_pk[1]['copy']}, <= {STARTUP_PEAK_MAX_V:g}), "
                f"rip={w_st_rip[1]['ripple_v']*1e3:.2f} mV, "
                f"dis_v={w_dis_v[1]['dis_vout_max']*1e3:.1f} mV (<= {STARTUP_DIS_VOUT_MAX_V*1e3:g}), "
                f"dis_i={w_dis_i[1]['dis_isup_max']*1e6:.2f} uA"
                if st_copies
                else "no result"
            )
            + st_note,
        )
    )

    # 9. Load-step transient (1 mA <-> 100 mA across 1 uF, 10 uF, 47 uF & high-ESR/10 nF C_NR)
    s_1u = [r for r in steps if r["cap_uf"] <= 2.0]
    s_hi = [r for r in steps if r["cap_uf"] > 2.0]
    w_d1u = worst(s_1u, lambda r: r["max_dev_v"])
    w_dhi = worst(s_hi, lambda r: r["max_dev_v"])
    w_sset = worst(steps, lambda r: r["max_settle_s"])
    w_srip = worst(steps, lambda r: r["max_ripple_v"])
    step_ok = (
        bool(s_1u and s_hi)
        and not step_note
        and w_d1u["max_dev_v"] <= STEP_DEV_1U_MAX_V
        and w_dhi["max_dev_v"] <= STEP_DEV_HI_MAX_V
        and w_sset["max_settle_s"] <= STEP_SETTLE_MAX_S
        and w_srip["max_ripple_v"] <= STEP_RIPPLE_MAX_V
    )
    checks.append(
        (
            "load_step_transient",
            step_ok,
            (
                f"1uF|dv|={w_d1u['max_dev_v']*1e3:.1f} mV ({w_d1u['label']}, <= {STEP_DEV_1U_MAX_V*1e3:g}), "
                f"10/47uF|dv|={w_dhi['max_dev_v']*1e3:.1f} mV ({w_dhi['label']}, <= {STEP_DEV_HI_MAX_V*1e3:g}), "
                f"settle={w_sset['max_settle_s']*1e6:.1f} us (<= {STEP_SETTLE_MAX_S*1e6:g}), "
                f"rip={w_srip['max_ripple_v']*1e3:.2f} mV (<= {STEP_RIPPLE_MAX_V*1e3:g})"
                if (s_1u and s_hi)
                else "no result"
            )
            + step_note,
        )
    )

    # 10. Line transient & 0 mA wide-cap stability
    w_ldev = worst(lsteps, lambda r: r["max_dev_v"])
    w_lset = worst(lsteps, lambda r: r["max_settle_s"])
    w_lrip = worst(lsteps, lambda r: r["max_ripple_v"])
    w_st_r = worst(cstabs, lambda r: r["ripple_v"])
    w_st_m = worst(cstabs, lambda r: abs(r["mean_v"] - VOUT_TARGET_V))
    ls_note = lstep_note + cstab_note
    lstab_ok = (
        bool(lsteps and cstabs)
        and not ls_note
        and w_ldev["max_dev_v"] <= LINE_STEP_DEV_MAX_V
        and w_lset["max_settle_s"] <= LINE_STEP_SETTLE_MAX_S
        and w_lrip["max_ripple_v"] <= STAB_RIPPLE_MAX_V
        and w_st_r["ripple_v"] <= STAB_RIPPLE_MAX_V
        and abs(w_st_m["mean_v"] - VOUT_TARGET_V) <= VOUT_PVT_TOL * VOUT_TARGET_V
    )
    checks.append(
        (
            "line_transient_and_cap_stability",
            lstab_ok,
            (
                f"line|dv|={w_ldev['max_dev_v']*1e3:.1f} mV ({w_ldev['label']}, <= {LINE_STEP_DEV_MAX_V*1e3:g}), "
                f"line_set={w_lset['max_settle_s']*1e6:.1f} us, "
                f"0mA_rip={w_st_r['ripple_v']*1e3:.2f} mV ({w_st_r['label']}, <= {STAB_RIPPLE_MAX_V*1e3:g}), "
                f"0mA_|mean-3.3V|={abs(w_st_m['mean_v'] - VOUT_TARGET_V)*1e3:.1f} mV"
                if (lsteps and cstabs)
                else "no result"
            )
            + ls_note,
        )
    )

    # ---- Integrity & function gates (3 gates; total checks = 13) -----------------------------------------------
    unique_rules = list(dict.fromkeys(rules))
    signoff_ok = not unique_rules
    signoff_msg = (
        "no run broke a signoff rule"
        if signoff_ok
        else f"{len(unique_rules)} signoff rule violation(s); reward is 0: " + " | ".join(unique_rules[:5])
    )

    states = (
        [(r, r["label"]) for r in acs + noises + steps + lsteps + cstabs]
        + [(c, f"{r['label']}/{c['copy']}") for r, c in st_copies]
    )
    vop_items = [(r.get("v_op_err", math.inf), name + r.get("v_worst", "")) for r, name in states]
    iqm_items = [(r.get("iq_mismatch", math.inf), name + r.get("iq_worst", "")) for r, name in states]
    w_vop = worst(vop_items, lambda x: x[0])
    w_iqm = worst(iqm_items, lambda x: x[0])
    st_v_ok = all(band[0] <= c["final_v"] <= band[1] for _, c in st_copies)
    state_note = ac_note + noise_note + st_note + step_note + lstep_note + cstab_note + _state_coverage_note(rows)
    state_ok = (
        bool(vop_items and iqm_items and acs and noises and starts and steps and lsteps and cstabs)
        and not state_note
        and w_vop[0] <= STATE_VOP_ERR_MAX_V
        and w_iqm[0] <= 0.0
        and st_v_ok
    )
    state_msg = (
        f"worst |v_op-dc|={w_vop[0]*1e3:.2f} mV ({w_vop[1]}, <= {STATE_VOP_ERR_MAX_V*1e3:g} mV), "
        f"Ignd headroom={-w_iqm[0]*1e6:+.2f} uA ({w_iqm[1]}, >= 0), st_final_ok={st_v_ok}"
        if (w_vop and w_iqm)
        else "incomplete runs for operating-point state consistency"
    ) + state_note

    nom_st = [
        r for r in starts
        if r["corner"] == "tt" and r["temp"] == m.NOMINAL_TEMP_C and math.isclose(r["vin"], m.NOMINAL_SUPPLY_V)
    ]
    gate_fail = None
    if v_note or do_note or not (lo_v and hi_v):
        gate_fail = "DC load, line, or dropout bench did not complete" + v_note + do_note
    elif lo_v[0] < GATE_VOUT[0] or hi_v[0] > GATE_VOUT[1]:
        gate_fail = f"vout leaves {GATE_VOUT[0]:g}-{GATE_VOUT[1]:g} V ({lo_v[0]:.3f}..{hi_v[0]:.3f} V)"
    elif len(nom_st) != 1 or any(c["settle_s"] > STARTUP_SETTLE_MAX_S for c in nom_st[0]["copies"]):
        gate_fail = f"nominal enable wake-up (tt, 4.30 V, 27 C) did not settle within {STARTUP_SETTLE_MAX_S*1e3:g} ms"

    integrity = [
        (
            "function_gate",
            gate_fail is None,
            "working 3.30 V / 100 mA RF LDO verified at DC, dropout, and nominal wake-up"
            if gate_fail is None
            else f"{gate_fail}; reward is 0",
        ),
        ("signoff_rules", signoff_ok, signoff_msg),
        ("state_consistency", state_ok, state_msg),
    ]
    return checks, integrity


def available_cpus() -> int:
    count = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()[:2]
        if quota != "max":
            count = min(count, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    try:
        quota = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read_text())
        period = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read_text())
        if quota > 0 and period > 0:
            count = min(count, max(1, quota // period))
    except (OSError, ValueError):
        pass
    return max(1, int(os.environ.get("VERIFIER_JOBS", count)))


def main() -> int:
    started = time.monotonic()
    workers = min(4, available_cpus())
    net_errs = cc.violations(CIRCUIT.read_text(errors="replace"), [m.TOP, *m.TOP_PINS])
    if net_errs:
        checks, integrity = score([], [f"netlist: {e}" for e in net_errs[:5]])
        write_results(checks, integrity, OUTPUT)
        elapsed = time.monotonic() - started
        (OUTPUT / "signoff.json").write_text(
            json.dumps(
                {"task": TASK_ID, "wall_clock_s": round(elapsed, 1), "workers": workers, "runs": [], "rules": net_errs},
                indent=1,
            )
            + "\n"
        )
        return 0

    all_cases = cases()
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        raw_rows = list(pool.map(simulate, all_cases))

    rules: list[str] = []
    for r in raw_rows:
        rules.extend(r.get("rules", []))

    dc_targets: dict[tuple[str, int, int, int], tuple[float, float]] = {}
    reduced: list[dict] = []
    for r in raw_rows:
        if "error" in r:
            reduced.append(r)
        elif r["bench"] in ("dc_load", "line"):
            rr = reduce_row(r, dc_targets)
            reduced.append(rr)
            if "error" not in rr:
                if rr["bench"] == "dc_load":
                    vin_cv = round(rr["vin"] * 100)
                    for ma_s, (v_val, ig_val) in rr["dc_curve"].items():
                        dc_targets[(rr["corner"], vin_cv, int(rr["temp"]), int(ma_s))] = (v_val, ig_val)
                elif rr["bench"] == "line" and rr["iload_a"] in (0.010, 0.050):
                    ma = round(rr["iload_a"] * 1e3)
                    for cv_s, (v_val, ig_val) in rr["dc_curve"].items():
                        dc_targets[(rr["corner"], int(cv_s), int(rr["temp"]), ma)] = (v_val, ig_val)
        else:
            reduced.append(r)

    final_rows: list[dict] = []
    for r in reduced:
        if "_sim" in r:
            final_rows.append(reduce_row(r, dc_targets))
        else:
            final_rows.append(r)

    checks, integrity = score(final_rows, rules)
    write_results(checks, integrity, OUTPUT)
    elapsed = time.monotonic() - started
    (OUTPUT / "signoff.json").write_text(
        json.dumps(
            {
                "task": TASK_ID,
                "wall_clock_s": round(elapsed, 1),
                "workers": workers,
                "runs": final_rows,
                "rules": list(dict.fromkeys(rules)),
            },
            indent=1,
        )
        + "\n"
    )
    print(f"Done in {elapsed:.1f} s ({workers} workers, {len(final_rows)} runs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
