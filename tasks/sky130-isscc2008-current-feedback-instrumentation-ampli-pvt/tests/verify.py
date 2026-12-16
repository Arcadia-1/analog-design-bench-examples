#!/usr/bin/env python3
"""Full PVT + Pelgrom MC hidden verifier for Sky130 Current-Feedback Instrumentation Amplifier (CFIA).

Evaluates 9 scored checks across 45-corner DC PVT, 11-corner AC/noise/CMRR/PSRR/passivity,
7-corner bidirectional large-signal step settling, 7-corner standalone uic slow cold-start
& live enable/disable/re-enable wake-up, and 16-seed static Pelgrom mismatch (tt_mm) under
full Sky130 signoff rules.
"""
from __future__ import annotations

import concurrent.futures as cf
import math
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import signoff_ngspice  # noqa: E402
from utils import (  # noqa: E402
    cgroup_cpu_cap,
    is_finite_num,
    nan_max,
    nan_min,
    run_spice_raw,
    write_results,
)

CIRCUIT = Path(os.environ.get("CIRCUIT_PATH", "/app/circuit.spi"))
BENCHES = HERE / "benches"
DEADLINE_S = 3200.0
VDD_NOM = 5.0

DC_CORNERS = ("tt", "ss", "ff", "sf", "fs")
DC_TEMPS = (-40, 27, 125)
DC_SUPPLIES = (3.3, 4.0, 5.0)

AC_MATRIX = [
    ("tt", 27, 5.0),
    ("tt", 27, 4.0),
    ("tt", 27, 3.3),
    ("ss", -40, 3.3),
    ("ss", -40, 5.0),
    ("ss", 125, 3.3),
    ("ff", -40, 5.0),
    ("ff", 125, 3.3),
    ("ff", 125, 5.0),
    ("sf", 27, 3.3),
    ("fs", 27, 5.0),
]

STEP_MATRIX = [
    ("tt", 27, 5.0),
    ("tt", 27, 3.3),
    ("ss", -40, 3.3),
    ("ss", 125, 5.0),
    ("ff", -40, 5.0),
    ("sf", 27, 4.0),
    ("fs", 27, 4.0),
]

COLD_MATRIX = [
    ("tt", 27, 5.0),
    ("ss", -40, 3.3),
    ("ss", 125, 3.3),
    ("ff", -40, 5.0),
    ("ff", 125, 5.0),
    ("sf", 27, 4.0),
    ("fs", 27, 4.0),
]

MC_SEEDS = tuple(range(31001, 31017))  # 16 deterministic tt_mm Pelgrom mismatch seeds


def vref_mid_for(vdd: float) -> float:
    if vdd < 3.5:
        return 1.50
    if vdd < 4.5:
        return 2.00
    return 2.50


def is_nominal_pt(corner: str, temp: int, vdd: float) -> bool:
    return corner == "tt" and temp == 27 and abs(vdd - VDD_NOM) < 1e-6


def parse_float(tok: str) -> float:
    try:
        v = float(tok)
        return v if math.isfinite(v) else float("nan")
    except (TypeError, ValueError):
        return float("nan")


def run_dc_corner(corner: str) -> tuple[str, int, dict, str]:
    work = tempfile.mkdtemp(prefix=f"cfia-dc-{corner}-")
    try:
        rc, out = run_spice_raw(
            BENCHES / "tb_dc_pvt.spi.tmpl",
            work,
            {"__CORNER__": corner, "__CIRCUIT__": str(CIRCUIT)},
            timeout=240,
        )
        data: dict[str, dict] = {
            "g10": {},
            "cm": {},
            "cmrail": {},
            "vref0": {},
            "vrefhi": {},
            "psrr": {},
            "g20": {},
            "swing5v": {},
            "load": {},
            "sd": {},
        }
        for line in out.splitlines():
            p = line.split()
            if not p:
                continue
            tag = p[0]
            if tag == "DC_G10" and len(p) == 11:
                key = (p[1], int(round(float(p[2]))), round(float(p[3]), 2), int(round(float(p[4]))))
                data["g10"][key] = tuple(parse_float(x) for x in p[5:11])
            elif tag == "DC_CM" and len(p) == 10:
                key = (p[1], int(round(float(p[2]))), round(float(p[3]), 2), int(round(float(p[4]))), int(round(float(p[5]))))
                data["cm"][key] = tuple(parse_float(x) for x in p[6:10])
            elif tag == "DC_CMRAIL" and len(p) == 6:
                key = (p[1], int(round(float(p[2]))), round(float(p[3]), 2))
                data["cmrail"][key] = tuple(parse_float(x) for x in p[4:6])
            elif tag == "DC_VREF0" and len(p) == 8:
                key = (p[1], int(round(float(p[2]))), round(float(p[3]), 2), int(round(float(p[4]))))
                data["vref0"][key] = tuple(parse_float(x) for x in p[5:8])
            elif tag == "DC_VREFHI" and len(p) == 8:
                key = (p[1], int(round(float(p[2]))), round(float(p[3]), 2), int(round(float(p[4]))))
                data["vrefhi"][key] = tuple(parse_float(x) for x in p[5:8])
            elif tag == "DC_PSRR" and len(p) == 5:
                key = (p[1], int(round(float(p[2]))), round(float(p[3]), 2))
                data["psrr"][key] = parse_float(p[4])
            elif tag == "DC_G20" and len(p) == 8:
                key = (p[1], int(round(float(p[2]))), round(float(p[3]), 2), int(round(float(p[4]))))
                data["g20"][key] = tuple(parse_float(x) for x in p[5:8])
            elif tag == "DC_SWING5V" and len(p) == 7:
                key = (p[1], int(round(float(p[2]))), round(float(p[3]), 2), int(round(float(p[4]))))
                data["swing5v"][key] = tuple(parse_float(x) for x in p[5:7])
            elif tag == "DC_LOAD" and len(p) == 8:
                key = (p[1], int(round(float(p[2]))), round(float(p[3]), 2), int(round(float(p[4]))))
                data["load"][key] = tuple(parse_float(x) for x in p[5:8])
            elif tag == "DC_SD" and len(p) == 10:
                key = (p[1], int(round(float(p[2]))), round(float(p[3]), 2), int(round(float(p[4]))))
                data["sd"][key] = tuple(parse_float(x) for x in p[5:10])
        return corner, rc, data, out[-600:]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_ac_point(pt: tuple[str, int, float]) -> tuple[tuple[str, int, float], int, dict, str]:
    corner, temp, vdd = pt
    work = tempfile.mkdtemp(prefix=f"cfia-ac-{corner}-")
    try:
        rc, out = run_spice_raw(
            BENCHES / "tb_ac_noise.spi.tmpl",
            work,
            {
                "__CORNER__": corner,
                "__CIRCUIT__": str(CIRCUIT),
                "__TEMP__": temp,
                "__VDD__": f"{vdd:.2f}",
                "__VCM__": f"{vdd - 0.50:.2f}",
                "__VREF__": f"{vref_mid_for(vdd):.2f}",
            },
            timeout=240,
        )
        res: dict[str, object] = {"passiv": {}}
        for line in out.splitlines():
            p = line.split()
            if not p:
                continue
            if p[0] == "AC_G10_100P" and len(p) == 8:
                res["g10_100p"] = tuple(parse_float(x) for x in p[4:8])
            elif p[0] == "AC_G10_10P" and len(p) == 5:
                res["g10_10p"] = parse_float(p[4])
            elif p[0] == "AC_G5_100P" and len(p) == 5:
                res["g5_100p"] = parse_float(p[4])
            elif p[0] == "AC_CMRR" and len(p) == 6:
                res["cmrr"] = (parse_float(p[4]), parse_float(p[5]))
            elif p[0] == "AC_PSRR" and len(p) == 7:
                res["psrr"] = (parse_float(p[4]), parse_float(p[5]), parse_float(p[6]))
            elif p[0] == "AC_NOISE" and len(p) == 6:
                res["noise"] = (parse_float(p[4]), parse_float(p[5]))
            elif p[0] == "AC_PASSIV" and len(p) in (6, 7):
                res["passiv"][int(p[4])] = parse_float(p[5])
                if len(p) == 7:
                    res.setdefault("passiv_f", {})[int(p[4])] = parse_float(p[6])
        return pt, rc, res, out[-600:]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_step_point(pt: tuple[str, int, float]) -> tuple[tuple[str, int, float], int, tuple[float, ...] | None, str]:
    corner, temp, vdd = pt
    work = tempfile.mkdtemp(prefix=f"cfia-step-{corner}-")
    try:
        rc, out = run_spice_raw(
            BENCHES / "tb_tran_step.spi.tmpl",
            work,
            {
                "__CORNER__": corner,
                "__CIRCUIT__": str(CIRCUIT),
                "__TEMP__": temp,
                "__VDD__": f"{vdd:.2f}",
                "__VCM__": f"{vdd - 0.50:.2f}",
                "__VREF__": f"{vref_mid_for(vdd):.2f}",
                "__VIH__": f"{0.80 * vdd:.3f}",
            },
            timeout=240,
        )
        vals = None
        for line in out.splitlines():
            p = line.split()
            if p and p[0] == "TRAN_STEP" and len(p) == 16:
                vals = tuple(parse_float(x) for x in p[4:16])
        return pt, rc, vals, out[-600:]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_cold_point(pt: tuple[str, int, float]) -> tuple[tuple[str, int, float], int, tuple[float, ...] | None, str]:
    corner, temp, vdd = pt
    work = tempfile.mkdtemp(prefix=f"cfia-cold-{corner}-")
    try:
        rc, out = run_spice_raw(
            BENCHES / "tb_cold_start.spi.tmpl",
            work,
            {
                "__CORNER__": corner,
                "__CIRCUIT__": str(CIRCUIT),
                "__TEMP__": temp,
                "__VDD__": f"{vdd:.2f}",
                "__VCM__": f"{vdd - 0.50:.2f}",
                "__VREF__": f"{vref_mid_for(vdd):.2f}",
                "__VIH__": f"{0.80 * vdd:.3f}",
                "__VIL__": f"{0.20 * vdd:.3f}",
            },
            timeout=240,
        )
        vals = None
        for line in out.splitlines():
            p = line.split()
            if p and p[0] == "TRAN_COLD" and len(p) == 16:
                vals = tuple(parse_float(x) for x in p[4:16])
        return pt, rc, vals, out[-600:]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_mc_seed(seed: int) -> tuple[int, int, tuple[float, ...] | None, str]:
    work = tempfile.mkdtemp(prefix=f"cfia-mc-{seed}-")
    try:
        rc, out = run_spice_raw(
            BENCHES / "tb_mc_mismatch.spi.tmpl",
            work,
            {"__SEED__": seed, "__CIRCUIT__": str(CIRCUIT)},
            timeout=180,
        )
        vals = None
        for line in out.splitlines():
            p = line.split()
            if p and p[0] == "MC_MM" and len(p) == 7:
                vals = tuple(parse_float(x) for x in p[2:7])
        return seed, rc, vals, out[-600:]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    t0 = time.monotonic()
    workers = cgroup_cpu_cap(default_max=4)

    dc_all: dict[str, dict] = {
        k: {} for k in ("g10", "cm", "cmrail", "vref0", "vrefhi", "psrr", "g20", "swing5v", "load", "sd")
    }
    ac_all: dict[tuple[str, int, float], dict] = {}
    step_all: dict[tuple[str, int, float], tuple[float, ...]] = {}
    cold_all: dict[tuple[str, int, float], tuple[float, ...]] = {}
    mc_all: dict[int, tuple[float, ...]] = {}
    sim_errors: list[str] = []

    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        f_dc = [ex.submit(run_dc_corner, c) for c in DC_CORNERS]
        f_ac = [ex.submit(run_ac_point, pt) for pt in AC_MATRIX]
        f_st = [ex.submit(run_step_point, pt) for pt in STEP_MATRIX]
        f_cd = [ex.submit(run_cold_point, pt) for pt in COLD_MATRIX]
        f_mc = [ex.submit(run_mc_seed, s) for s in MC_SEEDS]

        for f in f_dc:
            c, rc, d, tail = f.result(timeout=max(10.0, DEADLINE_S - (time.monotonic() - t0)))
            if rc != 0:
                sim_errors.append(f"dc/{c}: rc={rc}")
            for k, sub in d.items():
                dc_all[k].update(sub)
        for f in f_ac:
            pt, rc, d, tail = f.result(timeout=max(10.0, DEADLINE_S - (time.monotonic() - t0)))
            if rc != 0:
                sim_errors.append(f"ac/{pt}: rc={rc}")
            ac_all[pt] = d
        for f in f_st:
            pt, rc, v, tail = f.result(timeout=max(10.0, DEADLINE_S - (time.monotonic() - t0)))
            if rc != 0 or v is None:
                sim_errors.append(f"step/{pt}: rc={rc}")
            else:
                step_all[pt] = v
        for f in f_cd:
            pt, rc, v, tail = f.result(timeout=max(10.0, DEADLINE_S - (time.monotonic() - t0)))
            if rc != 0 or v is None:
                sim_errors.append(f"cold/{pt}: rc={rc}")
            else:
                cold_all[pt] = v
        for f in f_mc:
            seed, rc, v, tail = f.result(timeout=max(10.0, DEADLINE_S - (time.monotonic() - t0)))
            if rc != 0 or v is None:
                sim_errors.append(f"mc/{seed}: rc={rc}")
            else:
                mc_all[seed] = v

    all_45 = [(c, t, v) for c in DC_CORNERS for t in DC_TEMPS for v in DC_SUPPLIES]

    # Collect common telemetry for check 8 (power/shutdown/KCL/SOA)
    all_idd_nom: list[float] = []
    all_idd_pvt: list[float] = []
    all_idd_min: list[float] = []
    all_iin_dc: list[float] = []
    all_iincm_dc: list[float] = []
    all_ien_dc: list[float] = []
    all_kcl_dc: list[float] = []

    # ---- Check 1: gain_accuracy_and_linearity ----
    c1_errs: list[str] = []
    g10_err_nom = float("nan")
    g10_err_pvt_list: list[float] = []
    inl_nom = float("nan")
    inl_pvt_list: list[float] = []
    g20_err_nom = float("nan")
    g20_err_pvt_list: list[float] = []
    ratio_err_list: list[float] = []

    c1_worst = ""
    w_g10_max_val = -1.0
    g10_dbg = []
    for c, t, v in all_45:
        pts_vs = (-100, -50, 0, 50, 100)
        rows = [dc_all["g10"].get((c, t, v, vs)) for vs in pts_vs]
        if any(r is None for r in rows) or any(not is_finite_num(x) for r in rows for x in r):
            c1_errs.append(f"missing G10 at {c}/{t}C/{v}V")
            continue
        vos = [r[0] for r in rows]
        for r in rows:
            idd, iin, iincm, ien, ikcl = r[1], r[2], r[3], r[4], r[5]
            all_idd_pvt.append(idd)
            all_idd_min.append(idd)
            if is_nominal_pt(c, t, v):
                all_idd_nom.append(idd)
            all_iin_dc.append(iin)
            all_iincm_dc.append(iincm)
            all_ien_dc.append(ien)
            all_kcl_dc.append(ikcl)

        # Positive monotonicity across every 50 mV segment
        for i in range(4):
            if not (vos[i + 1] - vos[i] > 0.35):
                c1_errs.append(f"non-monotonic G10 at {c}/{t}C/{v}V seg{i}: dV={vos[i+1]-vos[i]:.4f}V")
        g10 = (vos[4] - vos[0]) / 0.200
        if (c, t, v) in (("tt", 27, 5.0), ("tt", 27, 3.3), ("ss", -40, 3.3), ("fs", -40, 3.3), ("ff", 125, 5.0)):
            g10_dbg.append(f"{c}/{t}/{v}={g10:.3f}")
        g10_err = abs(g10 / 10.0 - 1.0) * 100.0
        g10_err_pvt_list.append(g10_err)
        if g10_err > w_g10_max_val:
            w_g10_max_val = g10_err
            c1_worst = f"{c}/{t}C/{v}V:G10={g10:.3f}"

        # Endpoint INL over [-100mV, +100mV] relative to 2.0 V ideal span
        inl_pct = nan_max([
            abs(vos[i] - (vos[0] + (vos[4] - vos[0]) * (i / 4.0))) / 2.0 * 100.0
            for i in range(5)
        ])
        inl_pvt_list.append(inl_pct)

        # Secondary gain G=20
        r20_m = dc_all["g20"].get((c, t, v, -50))
        r20_0 = dc_all["g20"].get((c, t, v, 0))
        r20_p = dc_all["g20"].get((c, t, v, 50))
        if not (r20_m and r20_0 and r20_p) or any(not is_finite_num(x) for r in (r20_m, r20_0, r20_p) for x in r):
            c1_errs.append(f"missing G20 at {c}/{t}C/{v}V")
            continue
        for r in (r20_m, r20_0, r20_p):
            all_idd_pvt.append(r[1])
            all_idd_min.append(r[1])
            all_iin_dc.append(r[2])
        g20 = (r20_p[0] - r20_m[0]) / 0.100
        g20_err = abs(g20 / 20.0 - 1.0) * 100.0
        g20_err_pvt_list.append(g20_err)
        rat_err = abs((g20 / g10) / 2.0 - 1.0) * 100.0 if abs(g10) > 1e-6 else float("nan")
        ratio_err_list.append(rat_err)

        if is_nominal_pt(c, t, v):
            g10_err_nom = g10_err
            inl_nom = inl_pct
            g20_err_nom = g20_err

    w_g10_pvt = nan_max(g10_err_pvt_list)
    w_inl_pvt = nan_max(inl_pvt_list)
    w_g20_pvt = nan_max(g20_err_pvt_list)
    w_rat_pvt = nan_max(ratio_err_list)
    c1_ok = (
        not c1_errs
        and is_finite_num(g10_err_nom) and g10_err_nom <= 1.0
        and is_finite_num(w_g10_pvt) and w_g10_pvt <= 2.5
        and is_finite_num(inl_nom) and inl_nom <= 0.30
        and is_finite_num(w_inl_pvt) and w_inl_pvt <= 0.50
        and is_finite_num(g20_err_nom) and g20_err_nom <= 1.5
        and is_finite_num(w_g20_pvt) and w_g20_pvt <= 3.0
        and is_finite_num(w_rat_pvt) and w_rat_pvt <= 1.5
    )
    c1_msg = (
        f"G10_err={g10_err_nom:.3f}% nom / {w_g10_pvt:.3f}% PVT (<=1.0/2.5%, worst {c1_worst}; {' '.join(g10_dbg)}), "
        f"INL={inl_nom:.3f}% nom / {w_inl_pvt:.3f}% PVT (<=0.30/0.50%), "
        f"G20_err={g20_err_nom:.3f}% / {w_g20_pvt:.3f}% (<=1.5/3.0%), "
        f"G20/G10_err={w_rat_pvt:.3f}% (<=1.5%)"
        + (f"; errs={c1_errs[:3]}" if c1_errs else "")
    )

    # ---- Check 2: high_side_cmrr_and_offset ----
    c2_errs: list[str] = []
    vos_nom = float("nan")
    vos_pvt_list: list[float] = []
    cmrr_dc_nom = float("nan")
    cmrr_dc_pvt_list: list[float] = []
    bnd_g_err_list: list[float] = []
    vref0_vo0_list: list[float] = []
    vref0_g_err_list: list[float] = []
    c2_bnd_worst = ""
    w_bnd_max_val = -1.0

    for c, t, v in all_45:
        vref_mid = vref_mid_for(v)
        vref_hi = v - 1.70
        # Mid-Vcm offset
        r0 = dc_all["g10"].get((c, t, v, 0))
        if r0 and is_finite_num(r0[0]):
            vos_mid = abs(r0[0] - vref_mid) / 10.0 * 1e3  # mV
            vos_pvt_list.append(vos_mid)
            if is_nominal_pt(c, t, v):
                vos_nom = vos_mid
        else:
            c2_errs.append(f"missing mid Vos at {c}/{t}C/{v}V")

        # Vcm boundaries (1: 1.90 V, 2: VDD - 0.05 V)
        vo_cm0 = {}
        for idx in (1, 2):
            rm = dc_all["cm"].get((c, t, v, idx, -50))
            rz = dc_all["cm"].get((c, t, v, idx, 0))
            rp = dc_all["cm"].get((c, t, v, idx, 50))
            if not (rm and rz and rp) or any(not is_finite_num(x) for r in (rm, rz, rp) for x in r):
                c2_errs.append(f"missing CM{idx} at {c}/{t}C/{v}V")
                continue
            for r in (rm, rz, rp):
                all_idd_pvt.append(r[1])
                all_idd_min.append(r[1])
                all_iin_dc.append(r[2])
                all_kcl_dc.append(r[3])
            g_cm = (rp[0] - rm[0]) / 0.100
            ge = abs(g_cm / 10.0 - 1.0) * 100.0
            bnd_g_err_list.append(ge)
            if ge > w_bnd_max_val:
                w_bnd_max_val = ge
                c2_bnd_worst = f"CM{idx}@{c}/{t}C/{v}V:G={g_cm:.3f}"
            vos_pvt_list.append(abs(rz[0] - vref_mid) / 10.0 * 1e3)
            vo_cm0[idx] = rz[0]

        if 1 in vo_cm0 and 2 in vo_cm0:
            dvcm = (v - 0.05) - 1.90
            dvo = abs(vo_cm0[2] - vo_cm0[1])
            cmrr_db = 140.0 if dvo < 1e-12 else 20.0 * math.log10(10.0 * dvcm / dvo)
            cmrr_dc_pvt_list.append(cmrr_db)
            if is_nominal_pt(c, t, v):
                cmrr_dc_nom = cmrr_db

        # Rail-level Vcm = VDD at Vs = 0
        r_rail = dc_all["cmrail"].get((c, t, v))
        if r_rail and is_finite_num(r_rail[0]) and is_finite_num(r_rail[1]):
            vos_pvt_list.append(abs(r_rail[0] - vref_mid) / 10.0 * 1e3)
            all_iin_dc.append(r_rail[1])
        else:
            c2_errs.append(f"missing CMRAIL at {c}/{t}C/{v}V")

        # Ground-sensing Vref = 0.00 V
        rv0 = dc_all["vref0"].get((c, t, v, 0))
        rv20 = dc_all["vref0"].get((c, t, v, 20))
        rv100 = dc_all["vref0"].get((c, t, v, 100))
        if not (rv0 and rv20 and rv100) or any(not is_finite_num(x) for r in (rv0, rv20, rv100) for x in r):
            c2_errs.append(f"missing VREF0 at {c}/{t}C/{v}V")
        else:
            for r in (rv0, rv20, rv100):
                all_idd_pvt.append(r[1])
                all_idd_min.append(r[1])
                all_iin_dc.append(r[2])
            vref0_vo0_list.append(abs(rv0[0]) * 1e3)  # mV
            g_v0 = (rv100[0] - rv20[0]) / 0.080
            vref0_g_err_list.append(abs(g_v0 / 10.0 - 1.0) * 100.0)

        # Upper Vref = VDD - 1.70 V
        rhm = dc_all["vrefhi"].get((c, t, v, -50))
        rh0 = dc_all["vrefhi"].get((c, t, v, 0))
        rhp = dc_all["vrefhi"].get((c, t, v, 50))
        if not (rhm and rh0 and rhp) or any(not is_finite_num(x) for r in (rhm, rh0, rhp) for x in r):
            c2_errs.append(f"missing VREFHI at {c}/{t}C/{v}V")
        else:
            for r in (rhm, rh0, rhp):
                all_idd_pvt.append(r[1])
                all_idd_min.append(r[1])
                all_iin_dc.append(r[2])
            vos_pvt_list.append(abs(rh0[0] - vref_hi) / 10.0 * 1e3)
            g_vh = (rhp[0] - rhm[0]) / 0.100
            ge = abs(g_vh / 10.0 - 1.0) * 100.0
            bnd_g_err_list.append(ge)
            if ge > w_bnd_max_val:
                w_bnd_max_val = ge
                c2_bnd_worst = f"VREFHI@{c}/{t}C/{v}V:G={g_vh:.3f}"

    # AC CMRR across AC_MATRIX
    ac_cmrr_100: list[float] = []
    ac_cmrr_10k: list[float] = []
    for pt in AC_MATRIX:
        d = ac_all.get(pt, {})
        g10 = d.get("g10_100p")
        cmr = d.get("cmrr")
        if not g10 or not cmr or not (is_finite_num(g10[0]) and is_finite_num(cmr[0]) and is_finite_num(cmr[1])):
            c2_errs.append(f"missing AC CMRR at {pt}")
            continue
        ac_cmrr_100.append(g10[0] - cmr[0])
        ac_cmrr_10k.append(g10[0] - cmr[1])

    w_vos_pvt = nan_max(vos_pvt_list)
    w_cmrr_dc_pvt = nan_min(cmrr_dc_pvt_list)
    w_bnd_g = nan_max(bnd_g_err_list)
    w_v0_off = nan_max(vref0_vo0_list)
    w_v0_g = nan_max(vref0_g_err_list)
    w_ac_cmrr100 = nan_min(ac_cmrr_100)
    w_ac_cmrr10k = nan_min(ac_cmrr_10k)

    c2_ok = (
        not c2_errs
        and is_finite_num(vos_nom) and vos_nom <= 0.50
        and is_finite_num(w_vos_pvt) and w_vos_pvt <= 1.50
        and is_finite_num(cmrr_dc_nom) and cmrr_dc_nom >= 90.0
        and is_finite_num(w_cmrr_dc_pvt) and w_cmrr_dc_pvt >= 80.0
        and is_finite_num(w_bnd_g) and w_bnd_g <= 3.0
        and is_finite_num(w_v0_off) and w_v0_off <= 30.0
        and is_finite_num(w_v0_g) and w_v0_g <= 3.0
        and is_finite_num(w_ac_cmrr100) and w_ac_cmrr100 >= 80.0
        and is_finite_num(w_ac_cmrr10k) and w_ac_cmrr10k >= 65.0
    )
    c2_msg = (
        f"Vos={vos_nom:.3f}mV nom / {w_vos_pvt:.3f}mV PVT (<=0.50/1.50), "
        f"CMRR_DC={cmrr_dc_nom:.1f}dB / {w_cmrr_dc_pvt:.1f}dB (>=90/80), "
        f"CMRR_AC(100Hz/10kHz)={w_ac_cmrr100:.1f}/{w_ac_cmrr10k:.1f}dB (>=80/65), "
        f"bnd_G_err={w_bnd_g:.2f}% (<=3%, {c2_bnd_worst}), Vref0_off={w_v0_off:.1f}mV/G_err={w_v0_g:.2f}%"
        + (f"; errs={c2_errs[:3]}" if c2_errs else "")
    )

    # ---- Check 3: psrr_and_input_impedance ----
    c3_errs: list[str] = []
    psrr_dc_list: list[float] = []
    for c in DC_CORNERS:
        for t in DC_TEMPS:
            v33 = dc_all["psrr"].get((c, t, 3.3))
            v50 = dc_all["psrr"].get((c, t, 5.0))
            if not (is_finite_num(v33) and is_finite_num(v50)):
                c3_errs.append(f"missing DC PSRR at {c}/{t}C")
                continue
            dvo = abs(v50 - v33)
            psrr_db = 140.0 if dvo < 1e-12 else 20.0 * math.log10(10.0 * (5.0 - 3.3) / dvo)
            psrr_dc_list.append(psrr_db)

    ac_psrr_100: list[float] = []
    ac_psrr_10k: list[float] = []
    ac_psrr_wb: list[float] = []
    for pt in AC_MATRIX:
        d = ac_all.get(pt, {})
        g10 = d.get("g10_100p")
        psr = d.get("psrr")
        if not g10 or not psr or not (is_finite_num(g10[0]) and all(is_finite_num(x) for x in psr)):
            c3_errs.append(f"missing AC PSRR at {pt}")
            continue
        ac_psrr_100.append(g10[0] - psr[0])
        ac_psrr_10k.append(g10[0] - psr[1])
        ac_psrr_wb.append(g10[0] - psr[2])

    # Include shutdown input-pin bias currents in Check 3 high-Z verification
    for c, t, v in all_45:
        for mode in (0, 1):
            rsd = dc_all["sd"].get((c, t, v, mode))
            if rsd and is_finite_num(rsd[2]):
                all_iin_dc.append(rsd[2])

    w_psrr_dc = nan_min(psrr_dc_list)
    w_psrr_100 = nan_min(ac_psrr_100)
    w_psrr_10k = nan_min(ac_psrr_10k)
    w_psrr_wb = nan_min(ac_psrr_wb)
    w_iin_dc = nan_max(all_iin_dc) * 1e9  # nA
    w_iincm_dc = nan_max(all_iincm_dc) * 1e9  # nA

    c3_ok = (
        not c3_errs
        and is_finite_num(w_psrr_dc) and w_psrr_dc >= 80.0
        and is_finite_num(w_psrr_100) and w_psrr_100 >= 75.0
        and is_finite_num(w_psrr_10k) and w_psrr_10k >= 55.0
        and is_finite_num(w_psrr_wb) and w_psrr_wb >= 30.0
        and is_finite_num(w_iin_dc) and w_iin_dc <= 5.0
        and is_finite_num(w_iincm_dc) and w_iincm_dc <= 5.0
    )
    c3_msg = (
        f"PSRR_DC={w_psrr_dc:.1f}dB (>=80), PSRR_AC(100Hz/10kHz/WB)={w_psrr_100:.1f}/{w_psrr_10k:.1f}/{w_psrr_wb:.1f}dB (>=75/55/30), "
        f"max|I_in|={w_iin_dc:.2f}nA, max|I_in_cm|={w_iincm_dc:.2f}nA (<=5nA)"
        + (f"; errs={c3_errs[:3]}" if c3_errs else "")
    )

    # ---- Check 4: bidirectional_output_drive_and_swing ----
    c4_errs: list[str] = []
    ld_g_err_list: list[float] = []
    ld_sw_pos_list: list[float] = []
    ld_sw_neg_list: list[float] = []
    sw5_hi_list: list[float] = []
    sw5_lo_list: list[float] = []

    for c, t, v in all_45:
        vref_mid = vref_mid_for(v)
        rm = dc_all["load"].get((c, t, v, -100))
        rp = dc_all["load"].get((c, t, v, 100))
        if not (rm and rp) or any(not is_finite_num(x) for r in (rm, rp) for x in r):
            c4_errs.append(f"missing DC_LOAD at {c}/{t}C/{v}V")
            continue
        for r in (rm, rp):
            all_idd_pvt.append(r[1])
            all_idd_min.append(r[1])
            all_kcl_dc.append(r[2])
        g_ld = (rp[0] - rm[0]) / 0.200
        ld_g_err_list.append(abs(g_ld / 10.0 - 1.0) * 100.0)
        ld_sw_pos_list.append(rp[0] - vref_mid)
        ld_sw_neg_list.append(vref_mid - rm[0])

        if abs(v - 5.0) < 1e-6:
            sm = dc_all["swing5v"].get((c, t, v, -100))
            sp = dc_all["swing5v"].get((c, t, v, 100))
            if not (sm and sp) or any(not is_finite_num(x) for r in (sm, sp) for x in r):
                c4_errs.append(f"missing SWING5V at {c}/{t}C")
            else:
                all_idd_pvt.append(sm[1])
                all_idd_pvt.append(sp[1])
                sw5_lo_list.append(sm[0])
                sw5_hi_list.append(sp[0])

    w_ld_g = nan_max(ld_g_err_list)
    w_ld_pos = nan_min(ld_sw_pos_list)
    w_ld_neg = nan_min(ld_sw_neg_list)
    w_sw5_hi = nan_min(sw5_hi_list)
    w_sw5_lo = nan_max(sw5_lo_list)

    c4_ok = (
        not c4_errs
        and is_finite_num(w_ld_g) and w_ld_g <= 3.0
        and is_finite_num(w_ld_pos) and w_ld_pos >= 0.96
        and is_finite_num(w_ld_neg) and w_ld_neg >= 0.96
        and is_finite_num(w_sw5_hi) and w_sw5_hi >= 4.40
        and is_finite_num(w_sw5_lo) and w_sw5_lo <= 0.60
    )
    c4_msg = (
        f"RL=1k G_err={w_ld_g:.2f}% (<=3.0%), swing=+{w_ld_pos:.3f}V/-{w_ld_neg:.3f}V (>=0.96V), "
        f"5V_G20=[{w_sw5_lo:.3f}V, {w_sw5_hi:.3f}V] (<=0.60V, >=4.40V)"
        + (f"; errs={c4_errs[:3]}" if c4_errs else "")
    )

    # ---- Check 5: bandwidth_stability_and_passivity ----
    c5_errs: list[str] = []
    f3db_nom = float("nan")
    f3db_list: list[float] = []
    ph0_err_list: list[float] = []
    pk100_list: list[float] = []
    pk10_list: list[float] = []
    pk5_list: list[float] = []
    rez_list: list[float] = []

    rez_worst = ""
    w_rez_min_v = 1e9
    for pt in AC_MATRIX:
        c, t, v = pt
        d = ac_all.get(pt, {})
        g10 = d.get("g10_100p")
        pk10 = d.get("g10_10p")
        pk5 = d.get("g5_100p")
        passiv = d.get("passiv", {})
        passiv_f = d.get("passiv_f", {})
        if not g10 or not is_finite_num(pk10) or not is_finite_num(pk5) or len(passiv) != 3:
            c5_errs.append(f"missing AC stability at {pt}")
            continue
        g0, ph0, pk100, f3db = g10
        if not all(is_finite_num(x) for x in (g0, ph0, pk100, f3db)):
            c5_errs.append(f"non-finite AC at {pt}")
            continue
        f3db_khz = f3db / 1e3
        f3db_list.append(f3db_khz)
        if is_nominal_pt(c, t, v):
            f3db_nom = f3db_khz
        ph0_err_list.append(abs(ph0))
        pk100_list.append(pk100)
        pk10_list.append(pk10)
        pk5_list.append(pk5)
        for tag_i in (0, 1, 2):
            rv = passiv.get(tag_i, float("nan"))
            rez_list.append(rv)
            if is_finite_num(rv) and rv < w_rez_min_v:
                w_rez_min_v = rv
                rf = passiv_f.get(tag_i, float("nan"))
                rez_worst = f"{c}/{t}C/{v}V/L{tag_i}@{rf:.0f}Hz"

    w_f3db = nan_min(f3db_list)
    w_ph0 = nan_max(ph0_err_list)
    w_pk100 = nan_max(pk100_list)
    w_pk10 = nan_max(pk10_list)
    w_pk5 = nan_max(pk5_list)
    w_rez = nan_min(rez_list)

    c5_ok = (
        not c5_errs
        and is_finite_num(f3db_nom) and f3db_nom >= 250.0
        and is_finite_num(w_f3db) and w_f3db >= 150.0
        and is_finite_num(w_ph0) and w_ph0 <= 15.0
        and is_finite_num(w_pk100) and w_pk100 <= 2.0
        and is_finite_num(w_pk10) and w_pk10 <= 2.0
        and is_finite_num(w_pk5) and w_pk5 <= 3.0
        and is_finite_num(w_rez) and w_rez > 0.0
    )
    c5_msg = (
        f"f3dB={f3db_nom:.1f}kHz nom / {w_f3db:.1f}kHz PVT (>=250/150), |ph0|={w_ph0:.1f}deg (<=15), "
        f"pk(100p/10p/G5)={w_pk100:.2f}/{w_pk10:.2f}/{w_pk5:.2f}dB (<=2/2/3), "
        f"minRe(Zout)={w_rez:.3f}Ohm (>0, {rez_worst})"
        + (f"; errs={c5_errs[:3]}" if c5_errs else "")
    )

    # ---- Check 6: input_referred_noise ----
    c6_errs: list[str] = []
    spot_nom = float("nan")
    rms_nom = float("nan")
    spot_list: list[float] = []
    rms_list: list[float] = []

    for pt in AC_MATRIX:
        c, t, v = pt
        d = ac_all.get(pt, {})
        ns = d.get("noise")
        if not ns or not (is_finite_num(ns[0]) and is_finite_num(ns[1])):
            c6_errs.append(f"missing noise at {pt}")
            continue
        spot_nv = ns[0] * 1e9
        rms_uv = ns[1] * 1e6
        spot_list.append(spot_nv)
        rms_list.append(rms_uv)
        if is_nominal_pt(c, t, v):
            spot_nom = spot_nv
            rms_nom = rms_uv

    w_spot = nan_max(spot_list)
    w_rms = nan_max(rms_list)
    c6_ok = (
        not c6_errs
        and is_finite_num(spot_nom) and spot_nom <= 45.0
        and is_finite_num(w_spot) and w_spot <= 65.0
        and is_finite_num(rms_nom) and rms_nom <= 18.0
        and is_finite_num(w_rms) and w_rms <= 28.0
    )
    c6_msg = (
        f"spot@10kHz={spot_nom:.2f}nV/rtHz nom / {w_spot:.2f}nV/rtHz PVT (<=45/65), "
        f"RMS(100Hz-100kHz)={rms_nom:.2f}uV nom / {w_rms:.2f}uV PVT (<=18/28)"
        + (f"; errs={c6_errs[:3]}" if c6_errs else "")
    )

    # ---- Check 7: transient_step_and_cold_start_wakeup ----
    c7_errs: list[str] = []
    ts_nom = float("nan")
    ts_list: list[float] = []
    ov_list: list[float] = []
    st_err_list: list[float] = []
    pre_vdiff_list: list[float] = []
    dis_vdiff_list: list[float] = []
    wk_err_list: list[float] = []
    tran_iin_list: list[float] = []
    tran_ien_avg_list: list[float] = []
    tran_ien_pk_list: list[float] = []
    tran_isd_list: list[float] = []

    for pt in STEP_MATRIX:
        c, t, v = pt
        vref_mid = vref_mid_for(v)
        row = step_all.get(pt)
        if not row or any(not is_finite_num(x) for x in row):
            c7_errs.append(f"missing step at {pt}")
            continue
        vo_hi, vo_lo, vo_max, vo_min, tr_last, tf_last, idd_hi, idd_lo, idd_full, iin_avg, ien_avg, ien_pk = row
        tr_us = (tr_last - 5.0e-6) * 1e6
        tf_us = (tf_last - 25.0e-6) * 1e6
        ts_pt = nan_max([tr_us, tf_us])
        ts_list.append(ts_pt)
        if is_nominal_pt(c, t, v):
            ts_nom = ts_pt
        ov_pct = nan_max([0.0, vo_max - (vref_mid + 0.50), (vref_mid - 0.50) - vo_min]) / 1.0 * 100.0
        ov_list.append(ov_pct)
        st_err = nan_max([abs(vo_hi - (vref_mid + 0.50)), abs(vo_lo - (vref_mid - 0.50))]) * 1e3  # mV
        st_err_list.append(st_err)
        all_idd_pvt.extend([idd_hi, idd_lo, idd_full])
        all_idd_min.extend([idd_hi, idd_lo, idd_full])
        if is_nominal_pt(c, t, v):
            all_idd_nom.extend([idd_hi, idd_lo, idd_full])
        tran_iin_list.append(iin_avg)
        tran_ien_avg_list.append(ien_avg)
        tran_ien_pk_list.append(ien_pk)

    c7_wk_worst = ""
    w_wk_max_val = -1.0
    for pt in COLD_MATRIX:
        c, t, v = pt
        vref_mid = vref_mid_for(v)
        row = cold_all.get(pt)
        if not row or any(not is_finite_num(x) for x in row):
            c7_errs.append(f"missing cold_start at {pt}")
            continue
        pre_vd, pre_isd, wk1_vo, wk1_idd, dis_vd, dis_isd, wk2_vo, wk2_idd, iin_avg, ien_avg, ien_pk1, ien_pk2 = row
        pre_vdiff_list.append(pre_vd * 1e3)
        dis_vdiff_list.append(dis_vd * 1e3)
        e1 = abs(wk1_vo - (vref_mid + 0.50)) * 1e3
        e2 = abs(wk2_vo - (vref_mid + 0.50)) * 1e3
        wk_err = nan_max([e1, e2])
        wk_err_list.append(wk_err)
        if wk_err > w_wk_max_val:
            w_wk_max_val = wk_err
            c7_wk_worst = f"{c}/{t}C/{v}V:e1={e1:.1f},e2={e2:.1f}"
        tran_isd_list.extend([pre_isd, dis_isd])
        all_idd_pvt.extend([wk1_idd, wk2_idd])
        all_idd_min.extend([wk1_idd, wk2_idd])
        tran_iin_list.append(iin_avg)
        tran_ien_avg_list.append(ien_avg)
        tran_ien_pk_list.extend([ien_pk1, ien_pk2])

    w_ts = nan_max(ts_list)
    w_ov = nan_max(ov_list)
    w_st_err = nan_max(st_err_list)
    w_pre_vd = nan_max(pre_vdiff_list)
    w_dis_vd = nan_max(dis_vdiff_list)
    w_wk_err = nan_max(wk_err_list)

    c7_ok = (
        not c7_errs
        and is_finite_num(ts_nom) and ts_nom <= 5.0
        and is_finite_num(w_ts) and w_ts <= 10.0
        and is_finite_num(w_ov) and w_ov <= 15.0
        and is_finite_num(w_st_err) and w_st_err <= 15.0
        and is_finite_num(w_pre_vd) and w_pre_vd <= 20.0
        and is_finite_num(w_dis_vd) and w_dis_vd <= 20.0
        and is_finite_num(w_wk_err) and w_wk_err <= 25.0
    )
    c7_msg = (
        f"t_settle(2%)={ts_nom:.2f}us nom / {w_ts:.2f}us PVT (<=5/10), ov={w_ov:.1f}% (<=15%), "
        f"step_err={w_st_err:.1f}mV (<=15), cold_pre/dis={w_pre_vd:.1f}/{w_dis_vd:.1f}mV (<=20), "
        f"wk_err={w_wk_err:.1f}mV (<=25, {c7_wk_worst})"
        + (f"; errs={c7_errs[:3]}" if c7_errs else "")
    )

    # ---- Check 8: pelgrom_mismatch_mc (16 tt_mm seeds at 5.00 V, 27 C) ----
    cm_errs: list[str] = []
    mc_vos_list: list[float] = []
    mc_cmrr_list: list[float] = []
    mc_gerr_list: list[float] = []

    for seed in MC_SEEDS:
        row = mc_all.get(seed)
        if not row or any(not is_finite_num(x) for x in row):
            cm_errs.append(f"missing MC seed {seed}")
            continue
        vo_m, vo_0, vo_p, vo_cmlo, vo_cmhi = row
        g_mc = (vo_p - vo_m) / 0.100
        g_err = abs(g_mc / 10.0 - 1.0) * 100.0
        vos_mv = abs(vo_0 - 2.50) / 10.0 * 1e3
        dvo_cm = abs(vo_cmhi - vo_cmlo)
        cmrr_mc = 140.0 if dvo_cm < 1e-12 else 20.0 * math.log10(10.0 * (4.95 - 1.90) / dvo_cm)
        mc_vos_list.append(vos_mv)
        mc_cmrr_list.append(cmrr_mc)
        mc_gerr_list.append(g_err)

    mc_vos_rms = (
        math.sqrt(sum(v * v for v in mc_vos_list) / len(mc_vos_list))
        if (mc_vos_list and all(is_finite_num(v) for v in mc_vos_list))
        else float("nan")
    )
    mc_vos_max = nan_max(mc_vos_list)
    mc_cmrr_min = nan_min(mc_cmrr_list)
    mc_gerr_max = nan_max(mc_gerr_list)

    cm_ok = (
        not cm_errs
        and is_finite_num(mc_vos_rms) and mc_vos_rms <= 3.0
        and is_finite_num(mc_vos_max) and mc_vos_max <= 8.0
        and is_finite_num(mc_cmrr_min) and mc_cmrr_min >= 65.0
        and is_finite_num(mc_gerr_max) and mc_gerr_max <= 2.5
    )
    cm_msg = (
        f"16-seed tt_mm: Vos_rms={mc_vos_rms:.2f}mV (<=3.0), Vos_max={mc_vos_max:.2f}mV (<=8.0), "
        f"CMRR_min={mc_cmrr_min:.1f}dB (>=65), G10_err_max={mc_gerr_max:.2f}% (<=2.5%)"
        + (f"; errs={cm_errs[:3]}" if cm_errs else "")
    )

    # ---- Check 9: power_shutdown_kcl_and_soa ----
    c8_errs: list[str] = list(sim_errors)
    isd_nom_list: list[float] = []
    isd_pvt_list: list[float] = list(tran_isd_list)
    sd_iso_list: list[float] = []

    for c, t, v in all_45:
        vref_mid = vref_mid_for(v)
        for mode in (0, 1):
            r = dc_all["sd"].get((c, t, v, mode))
            if not r or any(not is_finite_num(x) for x in r):
                c8_errs.append(f"missing DC_SD({mode}) at {c}/{t}C/{v}V")
                continue
            vo, isd, iin, ien, ikcl = r
            sd_iso_list.append(abs(vo - vref_mid) * 1e3)
            isd_pvt_list.append(isd)
            if is_nominal_pt(c, t, v):
                isd_nom_list.append(isd)
            all_iin_dc.append(iin)
            all_ien_dc.append(ien)
            all_kcl_dc.append(ikcl)

    w_idd_nom = nan_max(all_idd_nom) * 1e6  # uA
    w_idd_pvt = nan_max(all_idd_pvt) * 1e6  # uA
    w_idd_min = nan_min(all_idd_min) * 1e6  # uA
    w_isd_nom = nan_max(isd_nom_list) * 1e6  # uA
    w_isd_pvt = nan_max(isd_pvt_list) * 1e6  # uA
    w_sd_iso = nan_max(sd_iso_list)  # mV
    w_ien_dc = nan_max(all_ien_dc) * 1e6  # uA
    w_kcl_dc = nan_max(all_kcl_dc) * 1e6  # uA
    w_tran_iin = nan_max(tran_iin_list) * 1e6  # uA
    w_tran_ien_avg = nan_max(tran_ien_avg_list) * 1e6  # uA
    w_tran_ien_pk = nan_max(tran_ien_pk_list) * 1e6  # uA

    rules_file = signoff_ngspice.RULES_FILE
    rule_lines = [l for l in (rules_file.read_text().splitlines() if rules_file.exists() else []) if l.strip()]
    signoff_bad = list(dict.fromkeys(signoff_ngspice.VIOLATIONS + rule_lines))

    c8_ok = (
        not c8_errs
        and not signoff_bad
        and is_finite_num(w_idd_nom) and w_idd_nom <= 600.0
        and is_finite_num(w_idd_pvt) and w_idd_pvt <= 900.0
        and is_finite_num(w_idd_min) and w_idd_min > 0.0
        and is_finite_num(w_isd_nom) and w_isd_nom <= 1.0
        and is_finite_num(w_isd_pvt) and w_isd_pvt <= 5.0
        and is_finite_num(w_sd_iso) and w_sd_iso <= 20.0
        and is_finite_num(w_ien_dc) and w_ien_dc <= 1.0
        and is_finite_num(w_kcl_dc) and w_kcl_dc <= 1.0
        and is_finite_num(w_tran_iin) and w_tran_iin <= 2.0
        and is_finite_num(w_tran_ien_avg) and w_tran_ien_avg <= 1.0
        and is_finite_num(w_tran_ien_pk) and w_tran_ien_pk <= 10.0
    )
    c8_msg = (
        f"IDD_net={w_idd_nom:.1f}uA nom / {w_idd_pvt:.1f}uA PVT (min {w_idd_min:.1f}, lim >0..600/900), "
        f"ISD={w_isd_nom:.3f}/{w_isd_pvt:.3f}uA (<=1/5), SD_iso={w_sd_iso:.1f}mV (<=20), "
        f"KCL={w_kcl_dc:.3f}uA (<=1), Ien_dc/tr={w_ien_dc:.3f}/{w_tran_ien_avg:.3f}/{w_tran_ien_pk:.2f}uA, "
        f"Iin_tr={w_tran_iin:.3f}uA, SOA_err={len(signoff_bad)}"
        + (f"; signoff={signoff_bad[:2]}" if signoff_bad else "")
        + (f"; errs={c8_errs[:2]}" if c8_errs else "")
    )

    checks = [
        ("gain_accuracy_and_linearity", c1_ok, c1_msg),
        ("high_side_cmrr_and_offset", c2_ok, c2_msg),
        ("psrr_and_input_impedance", c3_ok, c3_msg),
        ("bidirectional_output_drive_and_swing", c4_ok, c4_msg),
        ("bandwidth_stability_and_passivity", c5_ok, c5_msg),
        ("input_referred_noise", c6_ok, c6_msg),
        ("transient_step_and_cold_start_wakeup", c7_ok, c7_msg),
        ("pelgrom_mismatch_mc", cm_ok, cm_msg),
        ("power_shutdown_kcl_and_soa", c8_ok, c8_msg),
    ]
    write_results(checks)
    print(f"Total verify.py wall time: {time.monotonic() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
