#!/usr/bin/env python3
"""Hidden verifier for the IHP SG13G2 low-power wideband NRI/RRO fully differential amplifier task."""
import math
import os
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

import ths4521_signoff as sf
import utils

HERE = os.path.dirname(os.path.abspath(__file__))

CIRCUIT = os.environ.get("THS4521_CIRCUIT", "/app/circuit.sim")
LOG_DIR = os.environ.get("THS4521_LOG_DIR", "/logs/verifier")
BENCHES = os.path.join(HERE, "benches")

# ---- Graded limits (spec/README.md) -----------------------------------------
# 1. Open-loop gain & NRI
AOL_MID_NOM_MIN_DB = 85.0
AOL_MID_PVT_MIN_DB = 78.0
AOL_NRI_NOM_MIN_DB = 80.0
AOL_NRI_PVT_MIN_DB = 72.0

# 2. GBW & Stability
UGB_NOM_MIN_HZ = 110e6
UGB_PVT_MIN_HZ = 70e6
PM_NOM_MIN_DEG = 50.0
PM_PVT_MIN_DEG = 45.0
HFP_MAX_DB = -3.0

# 3. Closed-loop G=1 BW & Output Balance
GCL_ERR_MAX_DB = 0.15
BW_CL_NOM_MIN_HZ = 95e6
BW_CL_PVT_MIN_HZ = 55e6
BW_0P1DB_NOM_MIN_HZ = 12e6    # +/-0.1 dB gain flatness BW, nominal
BW_0P1DB_PVT_MIN_HZ = 6e6     # +/-0.1 dB gain flatness BW, PVT
PK_CL_NOM_MAX_DB = 2.5
PK_CL_PVT_MAX_DB = 3.0
BAL_100K_NOM_MAX_DB = -50.0
BAL_100K_PVT_MAX_DB = -42.0
BAL_1M_NOM_MAX_DB = -40.0
BAL_1M_PVT_MAX_DB = -32.0

# 4. VOCM tracking & CMFB stability
TRK_NOM_MAX_V = 10e-3
TRK_PVT_MAX_V = 15e-3
CM_BW_NOM_MIN_HZ = 18e6
CM_BW_PVT_MIN_HZ = 12e6
CM_PK_NOM_MAX_DB = 2.5
CM_PK_PVT_MAX_DB = 3.0
CM_G0_NOM_ERR_DB = 0.30
CM_G0_PVT_ERR_DB = 0.40

# 5. CMRR & PSRR (at off-zero Vod = +1.0 V, 10 kHz)
CMRR_DM_NOM_MIN_DB = 80.0
CMRR_DM_PVT_MIN_DB = 70.0
CMRR_CM_NOM_MAX_DB = -55.0
CMRR_CM_PVT_MAX_DB = -45.0
PSRR_DM_NOM_MIN_DB = 80.0
PSRR_DM_PVT_MIN_DB = 65.0
PSRR_CM_NOM_MAX_DB = -40.0
PSRR_CM_PVT_MAX_DB = -32.0

# 6. RRO swing & 100 kHz input noise
RRO_HR_NOM_MAX_V = 1.00
RRO_HR_PVT_MAX_V = 1.10
NOISE_NOM_MAX_NV = 8.0
NOISE_PVT_MAX_NV = 12.0

# 7. Harmonic distortion (250 kHz SE-to-diff G=1, 2.0 Vppd, RL=1k)
THD_FREQ_HZ = 250e3
THD_STOP_S = 20e-6
THD_STEP_S = 15e-9
THD_WIN_START_S = 4e-6
THD_WIN_END_S = 20e-6
VFUND_MIN_V = 0.94
HD2_NOM_MAX_DBC = -75.0
HD2_PVT_MAX_DBC = -70.0
HD3_NOM_MAX_DBC = -62.0
HD3_PVT_MAX_DBC = -55.0
THD_NOM_MAX_DBC = -60.0
THD_PVT_MAX_DBC = -54.0

# 8. Slew rate, settling & cold-start OP-match
T_START_MAX_S = 2.0e-6
OP_IQ_REL = 0.05
OP_IQ_ABS_A = 10e-6
OP_V_MATCH_V = 5e-3
SR_NOM_MIN_VPS = 150e6
SR_PVT_MIN_VPS = 100e6
TS_DIFF_NOM_MAX_S = 120e-9
TS_DIFF_PVT_MAX_S = 200e-9
ERR_DIFF_END_MAX_V = 2e-3
TS_CM_NOM_MAX_S = 150e-9
TS_CM_PVT_MAX_S = 250e-9
ERR_CM_END_MAX_V = 10e-3
VCM_STEP_V = 0.30

# 9. Power-down & wake-up
ISD_DC_NOM_MAX_A = 10e-6
ISD_DC_PVT_MAX_A = 20e-6
S21_OFF_MAX_DB = -40.0
ISD_TRAN_NOM_MAX_A = 15e-6
ISD_TRAN_PVT_MAX_A = 25e-6
VOD_SD_MIN_V = 0.15
VOD_SD_NOM_MAX_V = 0.30
VOD_SD_PVT_MAX_V = 0.35
T_WAKE_NOM_MAX_S = 1.0e-6
T_WAKE_PVT_MAX_S = 1.5e-6
ERR_WAKE_MAX_V = 10e-3

# 10. Active power & pin currents
IQ_NOM_MAX_A = 1.25e-3
IQ_PVT_MAX_A = 1.60e-3
IDD_THD_NOM_MAX_A = 2.5e-3
IDD_THD_PVT_MAX_A = 3.0e-3
IDD_TRAN_NOM_MAX_A = 3.0e-3
IDD_TRAN_PVT_MAX_A = 3.0e-3
IDD_PK_NOM_MAX_A = 8.0e-3
IDD_PK_PVT_MAX_A = 10.0e-3
IPIN_DC_MAX_A = 1.0e-6
ICTL_TRAN_MAX_A = 5.0e-6
IIN_TRAN_MAX_A = 20.0e-6

# ---- PVT grids --------------------------------------------------------------
CORNERS = ["tt", "ss", "ff", "sf", "fs"]
SUPPLIES = [2.7, 3.3, 3.6]
TEMPS = [-40, 27, 125]
NOMINAL = ("tt", 3.3, 27.0)
TRAN_POINTS = [
    ("tt", 3.3, 27.0),
    ("tt", 2.7, 27.0),
    ("tt", 3.6, 27.0),
    ("ss", 2.7, 125.0),
    ("ss", 2.7, -40.0),
    ("ff", 3.6, 125.0),
    ("ff", 3.6, -40.0),
    ("sf", 2.7, 125.0),
    ("fs", 3.6, -40.0),
]

CHECKS = [
    "open_loop_gain_nri",
    "gbw_and_stability",
    "closed_loop_bw_balance",
    "vocm_tracking_cmfb",
    "cmrr_psrr",
    "rro_swing_and_noise",
    "harmonic_distortion",
    "slew_and_settling",
    "power_down_and_wakeup",
    "power_and_pin_currents",
    "mismatch_mc",
]
DEPENDENT_CHECKS = {
    "ol": ["open_loop_gain_nri", "gbw_and_stability", "rro_swing_and_noise",
           "power_down_and_wakeup", "power_and_pin_currents"],
    "cl": ["closed_loop_bw_balance", "vocm_tracking_cmfb", "cmrr_psrr",
           "power_and_pin_currents"],
    "rro": ["rro_swing_and_noise"],
    "thd": ["harmonic_distortion", "power_and_pin_currents"],
    "tran": ["slew_and_settling", "power_down_and_wakeup", "power_and_pin_currents"],
    "mc": ["mismatch_mc"],
}

# 12-seed IHP VACASK per-device Pelgrom mismatch MC probe (tt, 3.3 V, 27 C)
MC_SEEDS = tuple(range(3101, 3113))
MC_VOS_MAX_MV = 25.0         # provisional probe guardrail (<= 25 mV input-referred Vos)
MC_VCM_ERR_MAX_MV = 35.0     # provisional probe guardrail (<= 35 mV VOCM DC tracking error)
MC_CMRR_MIN_DB = 45.0        # provisional probe guardrail (>= 45 dB real mismatched 10 kHz CMRR)

RUBRIC_SPECS = (
    # id, group, weight, core_gated
    ("ol_gain_mid_cm", "open_loop_gain_nri", 3.5, False),
    ("ol_gain_nri_rail", "open_loop_gain_nri", 3.5, False),
    ("ol_noninverting_phase", "open_loop_gain_nri", 2.0, False),
    ("ol_ugb", "gbw_and_stability", 3.5, False),
    ("ol_phase_margin", "gbw_and_stability", 3.0, False),
    ("ol_hf_peaking", "gbw_and_stability", 2.5, True),
    ("cl_dc_gain_accuracy", "closed_loop_bw_balance", 3.0, False),
    ("cl_bandwidth_3db", "closed_loop_bw_balance", 2.5, False),
    ("cl_bandwidth_0p1db", "closed_loop_bw_balance", 2.0, False),
    ("cl_gain_peaking", "closed_loop_bw_balance", 1.5, True),
    ("cl_output_balance", "closed_loop_bw_balance", 2.5, True),
    ("cmfb_vocm_tracking", "vocm_tracking_cmfb", 3.0, True),
    ("cmfb_bandwidth", "vocm_tracking_cmfb", 3.0, False),
    ("cmfb_peaking_and_dc_gain", "vocm_tracking_cmfb", 2.5, True),
    ("ac_cmrr_dm", "cmrr_psrr", 3.0, True),
    ("ac_cmrr_cm", "cmrr_psrr", 2.0, True),
    ("ac_psrr_dm", "cmrr_psrr", 3.0, True),
    ("ac_psrr_cm", "cmrr_psrr", 2.0, True),
    ("dc_rro_output_swing", "rro_swing_and_noise", 3.5, False),
    ("noise_input_100khz", "rro_swing_and_noise", 3.5, True),
    ("thd_fundamental_swing", "harmonic_distortion", 2.5, False),
    ("thd_hd2", "harmonic_distortion", 2.5, True),
    ("thd_hd3", "harmonic_distortion", 2.5, True),
    ("thd_total", "harmonic_distortion", 3.0, True),
    ("tran_coldstart_op_match", "slew_and_settling", 2.5, True),
    ("tran_slew_rate", "slew_and_settling", 3.0, False),
    ("tran_diff_step_settling", "slew_and_settling", 3.0, True),
    ("tran_vocm_step_settling", "slew_and_settling", 2.5, True),
    ("pd_shutdown_current", "power_down_and_wakeup", 2.5, True),
    ("pd_off_isolation_and_hiz", "power_down_and_wakeup", 2.5, True),
    ("pd_enable_and_wakeup", "power_down_and_wakeup", 2.5, False),
    ("power_active_iq", "power_and_pin_currents", 3.0, True),
    ("power_dynamic_idd", "power_and_pin_currents", 2.5, True),
    ("pin_dc_and_tran_currents", "power_and_pin_currents", 2.0, True),
    ("mc_input_offset", "mismatch_mc", 2.0, True),
    ("mc_vocm_error", "mismatch_mc", 2.0, True),
    ("mc_cmrr_10khz", "mismatch_mc", 2.0, True),
    ("signoff_rules", "signoff", 2.5, True),
)

ATOMIC_DEPENDENT_CHECKS = {
    "ol": [
        "ol_gain_mid_cm", "ol_gain_nri_rail", "ol_noninverting_phase",
        "ol_ugb", "ol_phase_margin", "ol_hf_peaking",
        "noise_input_100khz",
        "pd_shutdown_current", "pd_off_isolation_and_hiz", "pd_enable_and_wakeup",
        "power_active_iq", "pin_dc_and_tran_currents",
    ],
    "cl": [
        "cl_dc_gain_accuracy", "cl_bandwidth_3db", "cl_bandwidth_0p1db", "cl_gain_peaking", "cl_output_balance",
        "cmfb_vocm_tracking", "cmfb_bandwidth", "cmfb_peaking_and_dc_gain",
        "ac_cmrr_dm", "ac_cmrr_cm", "ac_psrr_dm", "ac_psrr_cm",
        "power_active_iq", "pin_dc_and_tran_currents",
    ],
    "rro": ["dc_rro_output_swing"],
    "thd": [
        "thd_fundamental_swing", "thd_hd2", "thd_hd3", "thd_total",
        "power_dynamic_idd", "pin_dc_and_tran_currents",
    ],
    "tran": [
        "tran_coldstart_op_match", "tran_slew_rate", "tran_diff_step_settling", "tran_vocm_step_settling",
        "pd_shutdown_current", "pd_off_isolation_and_hiz", "pd_enable_and_wakeup",
        "power_dynamic_idd", "pin_dc_and_tran_currents",
    ],
    "mc": ["mc_input_offset", "mc_vocm_error", "mc_cmrr_10khz"],
}


def build_rubric(entries, *, core_functional_ok, signoff_ok):
    """Build unified anti-cheat core-gated rubric dict (schema_version 1.0)."""
    weights_sum = round(sum(float(e["weight"]) for e in entries), 6)
    if abs(weights_sum - 100.0) >= 1e-6:
        raise ValueError(f"rubric weights must sum to 100.0, got {weights_sum}")
    checks_out = []
    for e in entries:
        raw_passed = bool(e["raw_passed"])
        core_gated = bool(e["core_gated"])
        weight = float(e["weight"])
        detail = str(e["detail"] or "")
        if not core_functional_ok and core_gated:
            passed = False
            detail = (
                f"{detail} [gated: core functional check failed]"
                if detail
                else "[gated: core functional check failed]"
            )
            earned = 0.0
        else:
            passed = raw_passed
            earned = round(weight, 4) if (passed and signoff_ok) else 0.0
        checks_out.append({
            "id": str(e["id"]),
            "group": str(e["group"]),
            "weight": weight,
            "core_gated": core_gated,
            "raw_passed": raw_passed,
            "passed": passed,
            "earned_points": earned,
            "detail": detail,
        })
    tests_total = len(checks_out)
    tests_passed = sum(1 for c in checks_out if c["passed"])
    all_passed = tests_total > 0 and tests_passed == tests_total
    if not signoff_ok:
        score_100 = 0.0
        partial = 0.0
        reward = 0
    elif all_passed and core_functional_ok:
        score_100 = 100.0
        partial = 1.0
        reward = 1
    else:
        raw_score = round(sum(c["earned_points"] for c in checks_out), 2)
        score_100 = min(99.99, raw_score) if not all_passed else raw_score
        partial = round(score_100 / 100.0, 4)
        reward = 0
    return {
        "schema_version": "1.0",
        "reward": reward,
        "score_100": score_100,
        "partial": partial,
        "core_functional_ok": bool(core_functional_ok),
        "signoff_ok": bool(signoff_ok),
        "tests_total": tests_total,
        "tests_passed": tests_passed,
        "weights_sum": round(weights_sum, 4),
        "checks": checks_out,
    }


def fmt_list(values):
    return ", ".join(f"{v:g}" for v in values)


def template(name):
    with open(os.path.join(BENCHES, name)) as handle:
        return handle.read()


def ol_job(corner, temp):
    deck = sf.render(
        template("tb_ol.sim"),
        **sf.corner_tokens(corner),
        supplies=fmt_list(SUPPLIES),
        temp=f"{temp:g}",
    )
    return f"ol/{corner}/{temp:g}C", deck, (corner, temp)


def cl_job(corner, temp):
    deck = sf.render(
        template("tb_cl.sim"),
        **sf.corner_tokens(corner),
        supplies=fmt_list(SUPPLIES),
        temp=f"{temp:g}",
    )
    return f"cl/{corner}/{temp:g}C", deck, (corner, temp)


def rro_job(corner, temp):
    deck = sf.render(
        template("tb_rro.sim"),
        **sf.corner_tokens(corner),
        temp=f"{temp:g}",
    )
    return f"rro/{corner}/{temp:g}C", deck, (corner, temp)


def thd_job(corner, vdd, temp):
    deck = sf.render(
        template("tb_thd.sim"),
        **sf.corner_tokens(corner),
        vdd=f"{vdd:g}",
        vmid=f"{vdd / 2.0:g}",
        temp=f"{temp:g}",
        freq=f"{THD_FREQ_HZ:g}",
        stop=f"{THD_STOP_S:g}",
        step=f"{THD_STEP_S:g}",
    )
    return f"thd/{corner}/{vdd:g}V/{temp:g}C", deck, (corner, vdd, temp)


def tran_job(corner, vdd, temp):
    vmid = vdd / 2.0
    deck = sf.render(
        template("tb_tran.sim"),
        **sf.corner_tokens(corner),
        vdd=f"{vdd:g}",
        vmid=f"{vmid:g}",
        temp=f"{temp:g}",
        vpd_off="0.7",
        vpd_on="2.1",
        vcm_hi=f"{vmid + VCM_STEP_V:g}",
        vp_lo=f"{vmid - 0.5:g}",
        vp_hi=f"{vmid + 0.5:g}",
    )
    return f"tran/{corner}/{vdd:g}V/{temp:g}C", deck, (corner, vdd, temp)


def mc_job(seed):
    return f"mc/seed={seed}", template("tb_mc_cl.sim"), (seed,)


def simulate(job, devices):
    label, deck, meta = job
    violations = []
    try:
        if label.startswith("mc/"):
            seed = meta[0]
            mm_deck, generated = sf.mismatch_libraries(deck, devices)
            generated["circuit.sim"], mm_devices = sf.mismatch_design(devices, seed)
            plots = sf.run_deck(mm_deck, CIRCUIT, generated=generated)
            violations = sf.signoff_violations(mm_devices, plots, f"{label}/")
            metrics = sf.mc_cl_metrics(plots)
            metrics["seed"] = seed
            return label, metrics, violations, None
        plots = sf.run_deck(deck, CIRCUIT)
        violations = sf.signoff_violations(devices, plots, f"{label}/")
        if label.startswith("ol/"):
            metrics = sf.ol_metrics(plots, default_temp=meta[1])
        elif label.startswith("cl/") or label.startswith("rro/"):
            metrics = sf.cl_metrics(plots, default_temp=meta[1])
        elif label.startswith("thd/"):
            metrics = sf.thd_metrics(plots, THD_FREQ_HZ, THD_WIN_START_S, THD_WIN_END_S)
        else:
            metrics = sf.tran_metrics(plots, meta[1], vcm_step_v=VCM_STEP_V)
        return label, metrics, violations, None
    except sf.RunError as exc:
        return label, None, violations, str(exc)


def _is_nom(corner, vdd, temp):
    return corner == NOMINAL[0] and math.isclose(vdd, NOMINAL[1], abs_tol=1e-6) and math.isclose(temp, NOMINAL[2], abs_tol=1e-6)


def _ok_le(val, lim):
    return val is not None and math.isfinite(val) and val <= lim


def _ok_ge(val, lim):
    return val is not None and math.isfinite(val) and val >= lim


def evaluate_rubric(results):
    """Evaluate all 37 atomic checks and signoff rules from simulated results."""
    report = {"checks": {}, "metrics": {}, "failed_runs": {}, "violations": []}
    atomic = {cid: [True, []] for cid, _, _, _ in RUBRIC_SPECS}

    def fail(cid, message):
        atomic[cid][0] = False
        if len(atomic[cid][1]) < 12:
            atomic[cid][1].append(message)

    expected_ol = {f"ol/{c}/{t:g}C" for c in CORNERS for t in TEMPS}
    expected_cl = {f"cl/{c}/{t:g}C" for c in CORNERS for t in TEMPS}
    expected_rro = {f"rro/{c}/{t:g}C" for c in CORNERS for t in TEMPS}
    expected_thd = {f"thd/{c}/{v:g}V/{t:g}C" for c, v, t in TRAN_POINTS}
    expected_tran = {f"tran/{c}/{v:g}V/{t:g}C" for c, v, t in TRAN_POINTS}
    expected_mc = {f"mc/seed={seed}" for seed in MC_SEEDS}
    seen = set()
    mc_samples = []
    core_functional_ok = False

    for label, m, violations, error in results:
        seen.add(label)
        kind = label.split("/")[0]
        report["violations"] += violations
        if error or m is None:
            report["failed_runs"][label] = error or "missing metrics"
            for check in ATOMIC_DEPENDENT_CHECKS.get(kind, [c[0] for c in RUBRIC_SPECS]):
                fail(check, f"{label}: simulation failed")
            continue

        if kind == "ol":
            _, corner, tstr = label.split("/")
            t_exp = float(tstr[:-1])
            expected_vt = {(float(v), t_exp) for v in SUPPLIES}
            if set(m.keys()) != expected_vt:
                report["failed_runs"][label] = "incomplete PVT grid"
                for ck in ATOMIC_DEPENDENT_CHECKS["ol"]:
                    fail(ck, f"{label}: incomplete PVT grid ({len(m)}/{len(expected_vt)})")
                continue

            report["metrics"][label] = {
                "aol_mid_min_db": min(r.get("aol_mid_db", float("-inf")) for r in m.values()),
                "aol_nri_min_db": min(r.get("aol_nri_db", float("-inf")) for r in m.values()),
                "ugb_min_mhz": min(min(r.get("ugb_mid_hz", 0), r.get("ugb_nri_hz", 0)) for r in m.values()) * 1e-6,
                "pm_min_deg": min(min(r.get("pm_mid_deg", -999), r.get("pm_nri_deg", -999)) for r in m.values()),
                "hfp_max_db": max((r[key] for r in m.values() for key in ("hfp_mid_db", "hfp_nri_db")
                                   if r.get(key) is not None), default=None),
                "vn_max_nv": max(r.get("vn_100k_nv", float("inf")) for r in m.values()),
                "isd_max_ua": max(max(r.get("iq_sd0_a", 999), r.get("iq_sd07_a", 999)) for r in m.values()) * 1e6,
                "s21_off_max_db": max(r.get("s21_off_db", 999) for r in m.values()),
                "iq_max_ma": max(max(r.get("iq_mid_a", 999), r.get("iq_nri_a", 999), r.get("iq_en21_a", 999)) for r in m.values()) * 1e3,
            }

            for (vdd, temp), r in m.items():
                pt = f"{corner}/{vdd:g}V/{temp:g}C"
                nom = _is_nom(corner, vdd, temp)
                # 1. Open-loop gain & NRI
                a_mid, a_nri = r.get("aol_mid_db"), r.get("aol_nri_db")
                ph_mid, ph_nri = r.get("ph0_mid_deg"), r.get("ph0_nri_deg")
                if nom and _ok_ge(a_mid, 20.0) and _ok_ge(a_nri, 20.0) and _ok_ge(r.get("ugb_mid_hz"), 1e6):
                    core_functional_ok = True
                if not _ok_ge(a_mid, AOL_MID_NOM_MIN_DB if nom else AOL_MID_PVT_MIN_DB):
                    fail("ol_gain_mid_cm", f"{pt}: mid AOL {a_mid:.2f} dB" if a_mid is not None else f"{pt}: missing mid AOL")
                if not _ok_ge(a_nri, AOL_NRI_NOM_MIN_DB if nom else AOL_NRI_PVT_MIN_DB):
                    fail("ol_gain_nri_rail", f"{pt}: NRI AOL {a_nri:.2f} dB" if a_nri is not None else f"{pt}: missing NRI AOL")
                if not (ph_mid is not None and math.isfinite(ph_mid) and -140.0 <= ph_mid <= -40.0
                        and ph_nri is not None and math.isfinite(ph_nri) and -140.0 <= ph_nri <= -40.0):
                    fail("ol_noninverting_phase", f"{pt}: inverted differential polarity (ph@100k={ph_mid}/{ph_nri})")

                # 2. GBW & Stability (both mid-CM and NRI)
                for tag in ("mid", "nri"):
                    ugb, pm, hfp = r.get(f"ugb_{tag}_hz"), r.get(f"pm_{tag}_deg"), r.get(f"hfp_{tag}_db")
                    if not _ok_ge(ugb, UGB_NOM_MIN_HZ if nom else UGB_PVT_MIN_HZ):
                        fail("ol_ugb", f"{pt} {tag}: UGB {(ugb or 0)*1e-6:.1f} MHz")
                    if not _ok_ge(pm, PM_NOM_MIN_DEG if nom else PM_PVT_MIN_DEG):
                        fail("ol_phase_margin", f"{pt} {tag}: PM {pm:.1f} deg" if pm is not None else f"{pt} {tag}: missing PM")
                    if hfp is None:
                        if not (ugb is not None and math.isfinite(ugb) and 2 * ugb > sf.HFP_STOP_HZ):
                            fail("ol_hf_peaking", f"{pt} {tag}: missing HFP")
                    elif not _ok_le(hfp, HFP_MAX_DB):
                        fail("ol_hf_peaking", f"{pt} {tag}: HFP {hfp:.2f} dB")

                # 6. 100 kHz Noise
                vn = r.get("vn_100k_nv")
                if not _ok_le(vn, NOISE_NOM_MAX_NV if nom else NOISE_PVT_MAX_NV):
                    fail("noise_input_100khz", f"{pt}: vn@100k {vn:.2f} nV/rtHz" if vn is not None else f"{pt}: missing noise")

                # 9. Power-down DC & active enable
                isd0, isd07 = r.get("iq_sd0_a"), r.get("iq_sd07_a")
                isd_lim = ISD_DC_NOM_MAX_A if nom else ISD_DC_PVT_MAX_A
                if not (_ok_le(isd0, isd_lim) and _ok_ge(isd0, -1e-6) and _ok_le(isd07, isd_lim) and _ok_ge(isd07, -1e-6)):
                    fail("pd_shutdown_current", f"{pt}: I_SD(0/0.7V)={(isd0 or 0)*1e6:.2f}/{(isd07 or 0)*1e6:.2f} uA")
                s21 = r.get("s21_off_db")
                if not _ok_le(s21, S21_OFF_MAX_DB):
                    fail("pd_off_isolation_and_hiz", f"{pt}: S21_off {s21:.2f} dB" if s21 is not None else f"{pt}: missing S21_off")
                a_en = r.get("aol_en21_db")
                if not _ok_ge(a_en, AOL_MID_NOM_MIN_DB if nom else AOL_MID_PVT_MIN_DB):
                    fail("pd_enable_and_wakeup", f"{pt}: pd=2.1V AOL {a_en:.2f} dB" if a_en is not None else f"{pt}: missing pd=2.1V AOL")

                # 10. Active IQ & DC pin currents
                iq_lim = IQ_NOM_MAX_A if nom else IQ_PVT_MAX_A
                for tag in ("mid", "nri", "en21"):
                    iq = r.get(f"iq_{tag}_a")
                    if not (iq is not None and math.isfinite(iq) and 0.0 < iq <= iq_lim):
                        fail("power_active_iq", f"{pt} ol/{tag}: IQ {(iq or 0)*1e3:.3f} mA")
                pmax = r.get("max_dc_pin_a")
                if not _ok_le(pmax, IPIN_DC_MAX_A):
                    fail("pin_dc_and_tran_currents", f"{pt} ol: max DC pin current {(pmax or 0)*1e6:.3f} uA")

        elif kind == "cl":
            _, corner, tstr = label.split("/")
            t_exp = float(tstr[:-1])
            expected_vt = {(float(v), t_exp) for v in SUPPLIES}
            if set(m.keys()) != expected_vt:
                report["failed_runs"][label] = "incomplete PVT grid"
                for ck in ATOMIC_DEPENDENT_CHECKS["cl"]:
                    fail(ck, f"{label}: incomplete PVT grid ({len(m)}/{len(expected_vt)})")
                continue

            report["metrics"][label] = {
                "bw_cl_min_mhz": min(r.get("bw_cl_hz", 0) for r in m.values()) * 1e-6,
                "bw_0p1db_min_mhz": min(r.get("bw_0p1db_hz", 0) for r in m.values()) * 1e-6,
                **({"bw_0p1db_nom_mhz": m[(3.3, 27.0)].get("bw_0p1db_hz", 0) * 1e-6}
                   if corner == "tt" and (3.3, 27.0) in m else {}),
                "pk_cl_max_db": max(r.get("pk_cl_db", 999) for r in m.values()),
                "bal_1m_max_db": max(r.get("bal_1m_db", 999) for r in m.values()),
                "trk_max_mv": max(max(r.get("trk_lo_v", 9), r.get("trk_mid_v", 9), r.get("trk_hi_v", 9)) for r in m.values()) * 1e3,
                "cm_bw_min_mhz": min(min(r.get("cm_bw_2p_hz", 0), r.get("cm_bw_5p_hz", 0)) for r in m.values()) * 1e-6,
                "cm_pk_max_db": max(max(r.get("cm_pk_2p_db", 999), r.get("cm_pk_5p_db", 999)) for r in m.values()),
                "cmrr_dm_min_db": min(r.get("cmrr_dm_db", -999) for r in m.values()),
                "psrr_dm_min_db": min(r.get("psrr_dm_db", -999) for r in m.values()),
            }

            for (vdd, temp), r in m.items():
                pt = f"{corner}/{vdd:g}V/{temp:g}C"
                nom = _is_nom(corner, vdd, temp)

                # 3. Closed-loop G=1 BW, peaking, output balance
                gcl = r.get("gcl_db")
                if not _ok_le(abs(gcl) if gcl is not None else None, GCL_ERR_MAX_DB):
                    fail("cl_dc_gain_accuracy", f"{pt}: G_CL(10k) {gcl:.3f} dB" if gcl is not None else f"{pt}: missing G_CL")
                bw_cl = r.get("bw_cl_hz")
                if not _ok_ge(bw_cl, BW_CL_NOM_MIN_HZ if nom else BW_CL_PVT_MIN_HZ):
                    fail("cl_bandwidth_3db", f"{pt}: BW_CL {(bw_cl or 0)*1e-6:.1f} MHz")
                bw_01 = r.get("bw_0p1db_hz")
                if not _ok_ge(bw_01, BW_0P1DB_NOM_MIN_HZ if nom else BW_0P1DB_PVT_MIN_HZ):
                    fail("cl_bandwidth_0p1db", f"{pt}: BW_0.1dB {(bw_01 or 0)*1e-6:.2f} MHz")
                pk_cl = r.get("pk_cl_db")
                if not _ok_le(pk_cl, PK_CL_NOM_MAX_DB if nom else PK_CL_PVT_MAX_DB):
                    fail("cl_gain_peaking", f"{pt}: CL peaking {pk_cl:.2f} dB" if pk_cl is not None else f"{pt}: missing CL peaking")
                b100 = r.get("bal_100k_db")
                if not _ok_le(b100, BAL_100K_NOM_MAX_DB if nom else BAL_100K_PVT_MAX_DB):
                    fail("cl_output_balance", f"{pt}: balance@100k {b100:.2f} dB" if b100 is not None else f"{pt}: missing bal@100k")
                b1m = r.get("bal_1m_db")
                if not _ok_le(b1m, BAL_1M_NOM_MAX_DB if nom else BAL_1M_PVT_MAX_DB):
                    fail("cl_output_balance", f"{pt}: balance@1M {b1m:.2f} dB" if b1m is not None else f"{pt}: missing bal@1M")

                # 4. VOCM tracking & CMFB stability (2 pF & 5 pF)
                trk_lim = TRK_NOM_MAX_V if nom else TRK_PVT_MAX_V
                for tag in ("lo", "mid", "hi"):
                    tv = r.get(f"trk_{tag}_v")
                    if not _ok_le(tv, trk_lim):
                        fail("cmfb_vocm_tracking", f"{pt} {tag}: VOCM track err {(tv or 9)*1e3:.2f} mV")
                for tag in ("2p", "5p"):
                    cbw = r.get(f"cm_bw_{tag}_hz")
                    cpk = r.get(f"cm_pk_{tag}_db")
                    cg0 = r.get(f"cm_g0_{tag}_db")
                    if not _ok_ge(cbw, CM_BW_NOM_MIN_HZ if nom else CM_BW_PVT_MIN_HZ):
                        fail("cmfb_bandwidth", f"{pt} {tag}: CM_BW {(cbw or 0)*1e-6:.1f} MHz")
                    if not _ok_le(cpk, CM_PK_NOM_MAX_DB if nom else CM_PK_PVT_MAX_DB):
                        fail("cmfb_peaking_and_dc_gain", f"{pt} {tag}: CM peaking {cpk:.2f} dB" if cpk is not None else f"{pt} {tag}: missing CM peaking")
                    if not _ok_le(abs(cg0) if cg0 is not None else None, CM_G0_NOM_ERR_DB if nom else CM_G0_PVT_ERR_DB):
                        fail("cmfb_peaking_and_dc_gain", f"{pt} {tag}: CM DC gain {cg0:.3f} dB" if cg0 is not None else f"{pt} {tag}: missing CM DC gain")

                # 5. CMRR & PSRR at Vod = +1.0 V
                if not _ok_ge(r.get("cmrr_dm_db"), CMRR_DM_NOM_MIN_DB if nom else CMRR_DM_PVT_MIN_DB):
                    fail("ac_cmrr_dm", f"{pt}: CMRR_dm {r.get('cmrr_dm_db')} dB")
                if not _ok_le(r.get("cmrr_cm_db"), CMRR_CM_NOM_MAX_DB if nom else CMRR_CM_PVT_MAX_DB):
                    fail("ac_cmrr_cm", f"{pt}: CMRR_cm {r.get('cmrr_cm_db')} dB")
                if not _ok_ge(r.get("psrr_dm_db"), PSRR_DM_NOM_MIN_DB if nom else PSRR_DM_PVT_MIN_DB):
                    fail("ac_psrr_dm", f"{pt}: PSRR_dm {r.get('psrr_dm_db')} dB")
                if not _ok_le(r.get("psrr_cm_db"), PSRR_CM_NOM_MAX_DB if nom else PSRR_CM_PVT_MAX_DB):
                    fail("ac_psrr_cm", f"{pt}: PSRR_cm {r.get('psrr_cm_db')} dB")

                # 10. IQ across VOCM range & DC pin currents
                iq_lim = IQ_NOM_MAX_A if nom else IQ_PVT_MAX_A
                for tag in ("lo", "mid", "hi"):
                    iq = r.get(f"iq_{tag}_a")
                    if not (iq is not None and math.isfinite(iq) and 0.0 < iq <= iq_lim):
                        fail("power_active_iq", f"{pt} cl/{tag}: IQ {(iq or 0)*1e3:.3f} mA")
                pmax = r.get("max_dc_pin_a")
                if not _ok_le(pmax, IPIN_DC_MAX_A):
                    fail("pin_dc_and_tran_currents", f"{pt} cl: max DC pin current {(pmax or 0)*1e6:.3f} uA")

        elif kind == "rro":
            _, corner, tstr = label.split("/")
            t_exp = float(tstr[:-1])
            expected_vt = {(float(v), t_exp) for v in SUPPLIES}
            if set(m.keys()) != expected_vt:
                report["failed_runs"][label] = "incomplete PVT grid"
                for ck in ATOMIC_DEPENDENT_CHECKS["rro"]:
                    fail(ck, f"{label}: incomplete PVT grid ({len(m)}/{len(expected_vt)})")
                continue

            report["metrics"][label] = {
                "rro_hr_max_v": max(r.get("headroom_v", 99) for r in m.values()),
            }

            for (vdd, temp), r in m.items():
                pt = f"{corner}/{vdd:g}V/{temp:g}C"
                nom = _is_nom(corner, vdd, temp)
                hr = r.get("headroom_v")
                if not _ok_le(hr, RRO_HR_NOM_MAX_V if nom else RRO_HR_PVT_MAX_V):
                    fail("dc_rro_output_swing", f"{pt}: RRO headroom {hr:.3f} V (swing={r.get('swing_v', 0):.2f} Vppd)" if hr is not None else f"{pt}: missing RRO headroom")

        elif kind == "thd":
            _, corner, vstr, tstr = label.split("/")
            vdd, temp = float(vstr[:-1]), float(tstr[:-1])
            nom = _is_nom(corner, vdd, temp)
            report["metrics"][label] = {
                "vfund_v": m["vfund_v"],
                "hd2_dbc": m["hd2_dbc"],
                "hd3_dbc": m["hd3_dbc"],
                "thd_dbc": m["thd_dbc"],
                "idd_avg_ma": m["idd_avg_a"] * 1e3,
            }
            if not _ok_ge(m["vfund_v"], VFUND_MIN_V):
                fail("thd_fundamental_swing", f"{label}: vfund {m['vfund_v']:.4f} V")
            if not _ok_le(m["hd2_dbc"], HD2_NOM_MAX_DBC if nom else HD2_PVT_MAX_DBC):
                fail("thd_hd2", f"{label}: HD2 {m['hd2_dbc']:.2f} dBc")
            if not _ok_le(m["hd3_dbc"], HD3_NOM_MAX_DBC if nom else HD3_PVT_MAX_DBC):
                fail("thd_hd3", f"{label}: HD3 {m['hd3_dbc']:.2f} dBc")
            if not _ok_le(m["thd_dbc"], THD_NOM_MAX_DBC if nom else THD_PVT_MAX_DBC):
                fail("thd_total", f"{label}: THD {m['thd_dbc']:.2f} dBc")

            if not (m["idd_avg_a"] is not None and math.isfinite(m["idd_avg_a"]) and 0.0 < m["idd_avg_a"] <= (IDD_THD_NOM_MAX_A if nom else IDD_THD_PVT_MAX_A)):
                fail("power_dynamic_idd", f"{label}: I_DD,thd {m['idd_avg_a']*1e3:.3f} mA")
            if not (_ok_le(m["i_vocm_avg_a"], ICTL_TRAN_MAX_A) and _ok_le(m["i_pd_avg_a"], ICTL_TRAN_MAX_A)):
                fail("pin_dc_and_tran_currents", f"{label}: ctrl pin current vocm={m['i_vocm_avg_a']*1e6:.2f}u, pd={m['i_pd_avg_a']*1e6:.2f}u")
            if not _ok_le(m["i_in_avg_a"], IIN_TRAN_MAX_A):
                fail("pin_dc_and_tran_currents", f"{label}: input pin current {m['i_in_avg_a']*1e6:.2f} uA")

        elif kind == "tran":
            _, corner, vstr, tstr = label.split("/")
            vdd, temp = float(vstr[:-1]), float(tstr[:-1])
            nom = _is_nom(corner, vdd, temp)
            report["metrics"][label] = {
                "t_start_us": m["t_start_s"] * 1e6,
                "sr_min_vus": m["sr_min_vps"] * 1e-6,
                "ts_diff_ns": m["ts_diff_max_s"] * 1e9,
                "ts_cm_ns": m["ts_cm_max_s"] * 1e9,
                "isd_tran_ua": m["isd_tran_a"] * 1e6,
                "vod_sd_min_v": m["vod_sd_min_v"],
                "vod_sd_v": m["vod_sd_max_v"],
                "t_wake_ns": m["t_wake_s"] * 1e9,
                "idd_step_ma": m["idd_step_avg_a"] * 1e3,
                "idd_pk_ma": m["idd_pk_a"] * 1e3,
            }
            # 8. Cold-start OP-match, diff SR & settling, VOCM step settling
            if not _ok_le(m["t_start_s"], T_START_MAX_S):
                fail("tran_coldstart_op_match", f"{label}: cold-start {m['t_start_s']*1e6:.2f} us")
            iq_tol = OP_IQ_REL * abs(m["iq_ref_a"]) + OP_IQ_ABS_A
            if not (_ok_le(m["op_iq_diff_a"], iq_tol) and _ok_le(m["op_vod_diff_v"], OP_V_MATCH_V) and _ok_le(m["op_vcm_diff_v"], OP_V_MATCH_V)):
                fail("tran_coldstart_op_match", f"{label}: cold-start mismatches OP (dIQ={m['op_iq_diff_a']*1e6:.1f}uA, dVod={m['op_vod_diff_v']*1e3:.1f}mV, dVcm={m['op_vcm_diff_v']*1e3:.1f}mV)")
            if not _ok_ge(m["sr_min_vps"], SR_NOM_MIN_VPS if nom else SR_PVT_MIN_VPS):
                fail("tran_slew_rate", f"{label}: SR {m['sr_min_vps']*1e-6:.1f} V/us")
            if not (_ok_le(m["ts_diff_max_s"], TS_DIFF_NOM_MAX_S if nom else TS_DIFF_PVT_MAX_S)
                    and _ok_le(m["err_diff_end_v"], ERR_DIFF_END_MAX_V)):
                fail("tran_diff_step_settling", f"{label}: diff settle {m['ts_diff_max_s']*1e9:.1f} ns (err={m['err_diff_end_v']*1e3:.2f} mV)")
            if not (_ok_le(m["ts_cm_max_s"], TS_CM_NOM_MAX_S if nom else TS_CM_PVT_MAX_S)
                    and _ok_le(m["err_cm_end_v"], ERR_CM_END_MAX_V)):
                fail("tran_vocm_step_settling", f"{label}: VOCM settle {m['ts_cm_max_s']*1e9:.1f} ns (err={m['err_cm_end_v']*1e3:.2f} mV)")

            # 9. Transient PD shutdown & wake-up
            if not (_ok_le(m["isd_tran_a"], ISD_TRAN_NOM_MAX_A if nom else ISD_TRAN_PVT_MAX_A) and _ok_ge(m["isd_tran_a"], -1e-6)):
                fail("pd_shutdown_current", f"{label}: tran I_SD {m['isd_tran_a']*1e6:.2f} uA")
            if not (_ok_ge(m["vod_sd_min_v"], VOD_SD_MIN_V)
                    and _ok_le(m["vod_sd_max_v"], VOD_SD_NOM_MAX_V if nom else VOD_SD_PVT_MAX_V)):
                fail("pd_off_isolation_and_hiz", f"{label}: PD output out of high-Z band (|Vod|={m['vod_sd_min_v']:.3f}..{m['vod_sd_max_v']:.3f} V)")
            if not (_ok_le(m["t_wake_s"], T_WAKE_NOM_MAX_S if nom else T_WAKE_PVT_MAX_S)
                    and _ok_le(m["err_wake_v"], ERR_WAKE_MAX_V)):
                fail("pd_enable_and_wakeup", f"{label}: wake-up {m['t_wake_s']*1e9:.1f} ns (err={m['err_wake_v']*1e3:.2f} mV)")

            # 10. Active transient I(VDD) & pin currents
            idd_lim = IDD_TRAN_NOM_MAX_A if nom else IDD_TRAN_PVT_MAX_A
            pk_lim = IDD_PK_NOM_MAX_A if nom else IDD_PK_PVT_MAX_A
            if not (_ok_ge(m["idd_cold_avg_a"], 0.0) and _ok_le(m["idd_cold_avg_a"], idd_lim)):
                fail("power_dynamic_idd", f"{label}: cold-start avg I_DD {m['idd_cold_avg_a']*1e3:.3f} mA")
            if not (m["idd_step_avg_a"] is not None and math.isfinite(m["idd_step_avg_a"]) and 0.0 < m["idd_step_avg_a"] <= idd_lim):
                fail("power_dynamic_idd", f"{label}: step avg I_DD {m['idd_step_avg_a']*1e3:.3f} mA")
            if not (m["idd_wake_avg_a"] is not None and math.isfinite(m["idd_wake_avg_a"]) and 0.0 < m["idd_wake_avg_a"] <= idd_lim):
                fail("power_dynamic_idd", f"{label}: wake avg I_DD {m['idd_wake_avg_a']*1e3:.3f} mA")
            if not _ok_le(m["idd_pk_a"], pk_lim):
                fail("power_dynamic_idd", f"{label}: peak I_DD {m['idd_pk_a']*1e3:.3f} mA")
            if not (_ok_le(m["i_vocm_avg_a"], ICTL_TRAN_MAX_A) and _ok_le(m["i_pd_avg_a"], ICTL_TRAN_MAX_A)):
                fail("pin_dc_and_tran_currents", f"{label}: ctrl pin current vocm={m['i_vocm_avg_a']*1e6:.2f}u, pd={m['i_pd_avg_a']*1e6:.2f}u")
            if not _ok_le(m["i_in_avg_a"], IIN_TRAN_MAX_A):
                fail("pin_dc_and_tran_currents", f"{label}: input pin current {m['i_in_avg_a']*1e6:.2f} uA")

        elif kind == "mc":
            mc_samples.append({"label": label, **m})
            if not _ok_le(m["vos_in_mv"], MC_VOS_MAX_MV):
                fail("mc_input_offset", f"{label}: |Vos_in|={m['vos_in_mv']:.2f} mV > {MC_VOS_MAX_MV:.0f} mV")
            if not _ok_le(m["vcm_err_mv"], MC_VCM_ERR_MAX_MV):
                fail("mc_vocm_error", f"{label}: |Vcm_err|={m['vcm_err_mv']:.2f} mV > {MC_VCM_ERR_MAX_MV:.0f} mV")
            if not _ok_ge(m["cmrr_10k_db"], MC_CMRR_MIN_DB):
                fail("mc_cmrr_10khz", f"{label}: CMRR={m['cmrr_10k_db']:.1f} dB < {MC_CMRR_MIN_DB:.0f} dB")

    for missing, deps, name in (
        (expected_ol - seen, ATOMIC_DEPENDENT_CHECKS["ol"], "OL"),
        (expected_cl - seen, ATOMIC_DEPENDENT_CHECKS["cl"], "CL"),
        (expected_rro - seen, ATOMIC_DEPENDENT_CHECKS["rro"], "RRO"),
        (expected_thd - seen, ATOMIC_DEPENDENT_CHECKS["thd"], "THD"),
        (expected_tran - seen, ATOMIC_DEPENDENT_CHECKS["tran"], "TRAN"),
        (expected_mc - seen, ATOMIC_DEPENDENT_CHECKS["mc"], "MC"),
    ):
        if missing:
            for label in sorted(missing):
                report["failed_runs"].setdefault(label, "missing required run")
            for check in deps:
                fail(check, f"missing {name} runs: {sorted(missing)[:3]}")

    report["mismatch_mc_samples"] = sorted(mc_samples, key=lambda r: r["seed"])
    if mc_samples:
        report["metrics"]["mismatch_mc"] = {
            "completed": len(mc_samples),
            "total": len(MC_SEEDS),
            "max_vos_in_mv": max(r["vos_in_mv"] for r in mc_samples),
            "max_vcm_err_mv": max(r["vcm_err_mv"] for r in mc_samples),
            "min_cmrr_10k_db": min(r["cmrr_10k_db"] for r in mc_samples),
        }

    gate = utils.signoff_test(report)
    signoff_ok = (gate["status"] == "passed")
    if not signoff_ok:
        fail("signoff_rules", gate["message"])

    entries = []
    for cid, grp, wt, gated in RUBRIC_SPECS:
        ok, msgs = atomic[cid]
        detail = "; ".join(msgs[:3]) if msgs else "ok"
        entries.append({
            "id": cid,
            "group": grp,
            "weight": wt,
            "core_gated": gated,
            "raw_passed": ok,
            "detail": detail,
        })
    rubric = build_rubric(entries, core_functional_ok=core_functional_ok, signoff_ok=signoff_ok)

    report["checks"] = {
        c["id"]: {"passed": c["passed"], "failures": [c["detail"]] if not c["passed"] else []}
        for c in rubric["checks"]
    }
    atomic_checks = {c["id"]: [c["passed"], [c["detail"]] if not c["passed"] else []] for c in rubric["checks"]}
    return rubric, atomic_checks, rubric["reward"], report


def evaluate(results):
    """Evaluate all checks; returns legacy group-keyed checks dict for offline unit-test compatibility."""
    rubric, _atomic, reward, report = evaluate_rubric(results)
    by_group = {name: [True, []] for name in CHECKS}
    for c in rubric["checks"]:
        grp = c["group"]
        if grp in by_group and not c["passed"]:
            by_group[grp][0] = False
            if c["detail"]:
                by_group[grp][1].append(f"{c['id']}: {c['detail']}")
    return by_group, reward, report


def _finite_float(val):
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
        return float(val)
    return None


def build_power_metrics(results):
    """Build schema v1.0 power_metrics.json covering power_active_iq and power_dynamic_idd in unrounded uA."""
    expected_ol = {f"ol/{c}/{t:g}C" for c in CORNERS for t in TEMPS}
    expected_cl = {f"cl/{c}/{t:g}C" for c in CORNERS for t in TEMPS}
    expected_thd = {f"thd/{c}/{v:g}V/{t:g}C" for c, v, t in TRAN_POINTS}
    expected_tran = {f"tran/{c}/{v:g}V/{t:g}C" for c, v, t in TRAN_POINTS}

    track = {
        "iq_nom": {"val": None, "worst": None, "npf": False},
        "iq_pvt": {"val": None, "worst": None, "npf": False},
        "ol_iq_pvt": {"val": None, "worst": None, "npf": False},
        "thd_nom": {"val": None, "worst": None, "npf": False},
        "thd_pvt": {"val": None, "worst": None, "npf": False},
        "tran_avg_nom": {"val": None, "worst": None, "npf": False},
        "tran_avg_pvt": {"val": None, "worst": None, "npf": False},
        "tran_pk_nom": {"val": None, "worst": None, "npf": False},
        "tran_pk_pvt": {"val": None, "worst": None, "npf": False},
    }

    def rec(key, val_a, where, *, strict_pos=True):
        tr = track[key]
        fv = _finite_float(val_a)
        if fv is None:
            tr["npf"] = True
            return
        v_ua = fv * 1e6
        if (strict_pos and v_ua <= 0.0) or ((not strict_pos) and v_ua < 0.0):
            tr["npf"] = True
        if tr["val"] is None or v_ua > tr["val"]:
            tr["val"] = v_ua
            tr["worst"] = where

    seen = set()
    for label, m, _violations, error in results:
        seen.add(label)
        kind = label.split("/")[0]
        if error or m is None:
            if kind in ("ol", "cl"):
                track["iq_nom"]["npf"] = True
                track["iq_pvt"]["npf"] = True
                if kind == "ol":
                    track["ol_iq_pvt"]["npf"] = True
            elif kind == "thd":
                track["thd_nom"]["npf"] = True
                track["thd_pvt"]["npf"] = True
            elif kind == "tran":
                for k in ("tran_avg_nom", "tran_avg_pvt", "tran_pk_nom", "tran_pk_pvt"):
                    track[k]["npf"] = True
            continue

        if kind in ("ol", "cl"):
            _, corner, tstr = label.split("/")
            t_exp = float(tstr[:-1])
            expected_vt = {(float(v), t_exp) for v in SUPPLIES}
            if set(m.keys()) != expected_vt:
                track["iq_nom"]["npf"] = True
                track["iq_pvt"]["npf"] = True
                if kind == "ol":
                    track["ol_iq_pvt"]["npf"] = True
                continue
            tags = ("mid", "nri", "en21") if kind == "ol" else ("lo", "mid", "hi")
            for (vdd, temp), r in m.items():
                pt = f"{corner}/{vdd:g}V/{temp:g}C"
                nom = _is_nom(corner, vdd, temp)
                for tag in tags:
                    iq = r.get(f"iq_{tag}_a")
                    where = f"{pt} {kind}/{tag}"
                    if nom:
                        rec("iq_nom", iq, where, strict_pos=True)
                    rec("iq_pvt", iq, where, strict_pos=True)
                    if kind == "ol":
                        rec("ol_iq_pvt", iq, where, strict_pos=True)
        elif kind == "thd":
            _, corner, vstr, tstr = label.split("/")
            vdd, temp = float(vstr[:-1]), float(tstr[:-1])
            nom = _is_nom(corner, vdd, temp)
            if nom:
                rec("thd_nom", m.get("idd_avg_a"), label, strict_pos=True)
            rec("thd_pvt", m.get("idd_avg_a"), label, strict_pos=True)
        elif kind == "tran":
            _, corner, vstr, tstr = label.split("/")
            vdd, temp = float(vstr[:-1]), float(tstr[:-1])
            nom = _is_nom(corner, vdd, temp)
            for field, strict_pos in (
                ("idd_cold_avg_a", False),
                ("idd_step_avg_a", True),
                ("idd_wake_avg_a", True),
            ):
                if nom:
                    rec("tran_avg_nom", m.get(field), f"{label}/{field}", strict_pos=strict_pos)
                rec("tran_avg_pvt", m.get(field), f"{label}/{field}", strict_pos=strict_pos)
            if nom:
                rec("tran_pk_nom", m.get("idd_pk_a"), f"{label}/idd_pk_a", strict_pos=False)
            rec("tran_pk_pvt", m.get("idd_pk_a"), f"{label}/idd_pk_a", strict_pos=False)

    if (expected_ol - seen) or (expected_cl - seen):
        track["iq_nom"]["npf"] = True
        track["iq_pvt"]["npf"] = True
    if expected_ol - seen:
        track["ol_iq_pvt"]["npf"] = True
    if expected_thd - seen:
        track["thd_nom"]["npf"] = True
        track["thd_pvt"]["npf"] = True
    if expected_tran - seen:
        for k in ("tran_avg_nom", "tran_avg_pvt", "tran_pk_nom", "tran_pk_pvt"):
            track[k]["npf"] = True

    specs = (
        ("power_active_iq", "nom", "iq_nom", IQ_NOM_MAX_A * 1e6),
        ("power_active_iq", "pvt", "iq_pvt", IQ_PVT_MAX_A * 1e6),
        ("power_dynamic_idd", "thd_nom", "thd_nom", IDD_THD_NOM_MAX_A * 1e6),
        ("power_dynamic_idd", "thd_pvt", "thd_pvt", IDD_THD_PVT_MAX_A * 1e6),
        ("power_dynamic_idd", "tran_avg_nom", "tran_avg_nom", IDD_TRAN_NOM_MAX_A * 1e6),
        ("power_dynamic_idd", "tran_avg_pvt", "tran_avg_pvt", IDD_TRAN_PVT_MAX_A * 1e6),
        ("power_dynamic_idd", "tran_pk_nom", "tran_pk_nom", IDD_PK_NOM_MAX_A * 1e6),
        ("power_dynamic_idd", "tran_pk_pvt", "tran_pk_pvt", IDD_PK_PVT_MAX_A * 1e6),
    )
    pm_checks = []
    for chk, sub, tkey, lim_ua in specs:
        tr = track[tkey]
        val_ua = _finite_float(tr["val"])
        npf = bool(tr["npf"] or val_ua is None)
        pm_checks.append({
            "check": chk,
            "subcheck": sub,
            "measured": val_ua,
            "limit": float(lim_ua),
            "mode": "lower_ratio",
            "ceiling": None,
            "unit": "uA",
            "passed": bool((not npf) and (val_ua is not None) and (val_ua <= lim_ua)),
            "worst_case": tr["worst"],
            "non_power_failure": npf,
        })
    return {
        "schema_version": "1.0",
        "primary_power_value": _finite_float(track["ol_iq_pvt"]["val"]),
        "primary_power_unit": "uA",
        "checks": pm_checks,
    }


def main():
    t0 = time.monotonic()
    try:
        devices = sf.dut_devices(CIRCUIT)
        # Longest jobs first (tran, thd, cl, ol, rro) for optimal 4-worker load balancing.
        jobs = (
            [tran_job(c, v, t) for c, v, t in TRAN_POINTS]
            + [thd_job(c, v, t) for c, v, t in TRAN_POINTS]
            + [cl_job(c, t) for c in CORNERS for t in TEMPS]
            + [ol_job(c, t) for c in CORNERS for t in TEMPS]
            + [rro_job(c, t) for c in CORNERS for t in TEMPS]
            + [mc_job(seed) for seed in MC_SEEDS]
        )
        workers = utils.available_cpus()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda j: simulate(j, devices), jobs))
        rubric, checks, reward, report = evaluate_rubric(results)
        report["total_seconds"] = round(time.monotonic() - t0, 2)
        report["workers"] = workers
        utils.write_results(
            LOG_DIR,
            checks,
            reward,
            report,
            rubric=rubric,
            power_metrics=build_power_metrics(results),
        )
        passed = rubric["tests_passed"]
        total = rubric["tests_total"]
        print(
            f"reward={reward} score_100={rubric['score_100']} passed={passed}/{total} "
            f"violations={len(report['violations'])} workers={workers} time={report['total_seconds']:.1f}s"
        )
        for c in rubric["checks"]:
            status = "PASS" if c["passed"] else "FAIL"
            tail = "" if c["passed"] else f" ({c['detail']})"
            print(f"  {status}  {c['id']}{tail}")
    except Exception:
        traceback.print_exc()
        fallback_entries = [
            {
                "id": cid,
                "group": grp,
                "weight": wt,
                "core_gated": gated,
                "raw_passed": False,
                "detail": "verifier crashed",
            }
            for cid, grp, wt, gated in RUBRIC_SPECS
        ]
        rubric = build_rubric(fallback_entries, core_functional_ok=False, signoff_ok=False)
        checks = {c["id"]: (False, ["verifier crashed"]) for c in rubric["checks"]}
        utils.write_results(
            LOG_DIR,
            checks,
            0,
            {"error": traceback.format_exc(), "total_seconds": round(time.monotonic() - t0, 2)},
            rubric=rubric,
            power_metrics=build_power_metrics([]),
        )
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
