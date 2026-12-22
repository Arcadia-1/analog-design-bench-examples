#!/usr/bin/env python3
"""Verifier for the 7-bit 300 MS/s IHP SG13G2 asynchronous SAR ADC task."""

from __future__ import annotations

import concurrent.futures as cf
import json
import math
import os
from pathlib import Path

import check_circuit
import run_bench
from utils import build_rubric, write_rubric_results

CANDIDATE = Path(os.environ.get("SAR_ADC_CANDIDATE", "/app/circuit.spi"))
DETAILS = Path(os.environ.get("SAR_ADC_DETAILS", "/tmp/sar7-details"))
OUTPUT = Path(os.environ.get("VERIFIER_LOG_DIR", "/logs/verifier"))

ENOB_MIN_NOMINAL = 6.90    # 256-point nominal (-0.5 dBFS, seed=0, IEEE Std 1241)
ENOB_MIN_MISMATCH = 6.80   # 128-point Pelgrom mismatch (-1.0 dBFS, seed>0, IEEE Std 1241)
SFDR_MIN_DB = 50.0         # 256-point nominal SFDR
POWER_MAX_W = 2000e-6      # 2 mW (2000 uW) max(P_kept, P_full) across VDD + 50-ohm sources
FS_VPP_MIN = 2.80
FS_VPP_MAX = 3.15
POLARITY_CORR_MIN = 0.99
SIM_TIMEOUT_S = 2400

# Core functional anti-cheat gate thresholds (distinguish real ADC conversion from dead/stub netlists)
CORE_ENOB_MIN = 3.0
CORE_FS_VPP_MIN = 1.0
CORE_FS_VPP_MAX = 5.0

# Hidden verifier records: (key, corner, temp_c, bin, phase_deg, seed, points)
RECORDS = (
    ("tt_nyquist", "tt", 27.0, 125, 211.7, 0, 256),
    ("ss_nyquist", "ss", 85.0, 61, 211.7, 6, 128),
    ("ff_nyquist", "ff", -40.0, 61, 211.7, 8, 128),
    ("tt_low", "tt", 27.0, 5, 96.4, 1, 128),
)

RUBRIC_SPEC: dict[str, tuple[str, float, bool]] = {
    "netlist_rules": ("signoff", 4.0, True),
    "device_soa": ("signoff", 4.0, True),
    "reset_control": ("integrity", 4.0, True),
    **{f"closed_loop_{k}": ("integrity", 3.0, True) for k, *_ in RECORDS},
    **{f"fs_vpp_{k}": ("full_scale", 3.0, False) for k, *_ in RECORDS},
    "polarity_tt_low": ("polarity", 4.0, False),
    "enob_tt_nyquist": ("dynamic_perf", 15.0, False),
    "sfdr_tt_nyquist": ("dynamic_perf", 8.0, False),
    "enob_ss_nyquist": ("dynamic_perf", 7.0, False),
    "enob_ff_nyquist": ("dynamic_perf", 7.0, False),
    "enob_tt_low": ("dynamic_perf", 7.0, False),
    **{f"power_{k}": ("power", 4.0, True) for k, *_ in RECORDS},
}


def _ncpu() -> int:
    n = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    for qf, pf in (
        ("/sys/fs/cgroup/cpu.max", None),
        ("/sys/fs/cgroup/cpu/cpu.cfs_quota_us", "/sys/fs/cgroup/cpu/cpu.cfs_period_us"),
    ):
        try:
            q, per = (
                open(qf).read().split()
                if pf is None
                else (open(qf).read().strip(), open(pf).read().strip())
            )
            if q not in ("max", "-1"):
                n = min(n, max(1, int(int(q) // int(per))))
            break
        except (OSError, ValueError):
            continue
    return n


def _is_finite(val: object) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def run_netlist_check() -> tuple[bool, str]:
    errs: list[str] = []
    check_circuit.check_circuit(str(CANDIDATE), errs)
    if not errs:
        return True, "netlist rules: clean"
    return False, "; ".join(errs[:5])


def _run_one(rec: tuple[str, str, float, int, float, int, int]) -> tuple[str, dict]:
    key, corner, temp, b, phase, seed, points = rec
    try:
        r = run_bench.run_record(
            str(CANDIDATE),
            corner=corner,
            temp=temp,
            b=b,
            phase=phase,
            seed=seed,
            points=points,
            jobs=4,
            threads=1,
            timeout=SIM_TIMEOUT_S,
        )
        return key, r
    except Exception as exc:  # noqa: BLE001
        return key, {"error": str(exc)}


def _run_control_safe() -> dict:
    try:
        return run_bench.run_control(str(CANDIDATE), timeout=SIM_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


def _run_soa_safe() -> dict:
    try:
        return run_bench.run_soa(str(CANDIDATE), jobs=min(3, _ncpu()), timeout=SIM_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


def run_all_records() -> dict[str, dict]:
    out: dict[str, dict] = {}
    with cf.ThreadPoolExecutor(max_workers=2) as ex:
        f_ctrl = ex.submit(_run_control_safe)
        f_soa = ex.submit(_run_soa_safe)
        out["reset_control"] = f_ctrl.result()
        out["device_soa"] = f_soa.result()
    par = max(1, _ncpu() // 4)
    batches = [RECORDS[i : i + par] for i in range(0, len(RECORDS), par)]
    for batch in batches:
        with cf.ThreadPoolExecutor(max_workers=len(batch)) as ex:
            for key, r in ex.map(_run_one, batch):
                out[key] = r
    DETAILS.mkdir(parents=True, exist_ok=True)
    summary = {
        k: {
            m: v.get(m)
            for m in (
                "enob", "sfdr_db", "power_uw", "power_kept_uw", "power_full_uw",
                "hd2_dbc", "hd3_dbc", "mean_code_error_lsb",
                "kcl_residual_ua", "signal_dbfs", "fs_vpp", "polarity_corr",
                "max_vterm_v", "max_pn_fwd_v", "active_codes", "active_power_uw", "elapsed_s", "error",
            )
            if m in v
        }
        for k, v in out.items()
    }
    (DETAILS / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "sar7-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return out


def evaluate_rubric(
    rules_ok: bool,
    rules_msg: str,
    results: dict[str, dict] | None,
) -> dict:
    """Evaluate all 21 atomic checks and build the anti-cheat core-gated 0-100 rubric."""
    raw: list[tuple[str, bool, str]] = [("netlist_rules", rules_ok, rules_msg)]

    if not rules_ok or results is None:
        reason = "skipped: netlist_rules failed" if not rules_ok else "simulation failed"
        raw.append(("device_soa", False, reason))
        raw.append(("reset_control", False, reason))
        for key, *_ in RECORDS:
            raw.append((f"closed_loop_{key}", False, reason))
        for key, *_ in RECORDS:
            raw.append((f"fs_vpp_{key}", False, reason))
        raw.append(("polarity_tt_low", False, reason))
        raw.append(("enob_tt_nyquist", False, reason))
        raw.append(("sfdr_tt_nyquist", False, reason))
        for key in ("ss_nyquist", "ff_nyquist", "tt_low"):
            raw.append((f"enob_{key}", False, reason))
        for key, *_ in RECORDS:
            raw.append((f"power_{key}", False, reason))
        specs = [
            {
                "id": cid,
                "group": RUBRIC_SPEC[cid][0],
                "weight": RUBRIC_SPEC[cid][1],
                "core_gated": RUBRIC_SPEC[cid][2],
                "raw_passed": ok,
                "detail": msg,
            }
            for cid, ok, msg in raw
        ]
        return build_rubric(specs, core_functional_ok=False, signoff_ok=False)

    # Device SOA signoff check across tt/ss/ff
    r_soa = results.get("device_soa") or {"error": "missing device_soa result"}
    if "error" in r_soa:
        soa_ok = False
        raw.append(("device_soa", False, str(r_soa["error"])[:240]))
    else:
        soa_ok = True
        raw.append(
            (
                "device_soa",
                True,
                f"max|Vterm|={r_soa.get('max_vterm_v', 0.0):.3f} V (<= {run_bench.SOA_VTERM_MAX_V:g} V), "
                f"max pn-fwd={r_soa.get('max_pn_fwd_v', 0.0):.3f} V (<= {run_bench.SOA_PN_FWD_MAX_V:g} V)",
            )
        )

    # Active-low reset / start / re-reset handshake check
    r_ctrl = results.get("reset_control") or {"error": "missing reset_control result"}
    if "error" in r_ctrl:
        raw.append(("reset_control", False, str(r_ctrl["error"])[:240]))
    else:
        raw.append(
            (
                "reset_control",
                True,
                f"rst_n=0/start=1 silent & CMOS 0, active codes={r_ctrl.get('active_codes')}, "
                f"KCL={r_ctrl.get('kcl_residual_ua', 0.0):.2f} uA",
            )
        )

    # Integrity checks (4 closed-loop records)
    for key, corner, temp, b, _phase, seed, points in RECORDS:
        r = results.get(key) or {"error": "missing record"}
        if "error" in r:
            err_lines = [ln.strip() for ln in str(r["error"]).splitlines() if ln.strip()]
            err_msg = next(
                (ln for ln in err_lines if "error" in ln.lower() or "mismatch" in ln.lower()),
                err_lines[-1] if err_lines else "simulation failed",
            )
            raw.append((f"closed_loop_{key}", False, err_msg[:240]))
        else:
            raw.append(
                (
                    f"closed_loop_{key}",
                    True,
                    f"{points}pt {corner} {temp:g}C seed={seed} b={b} in {r['elapsed_s']:.1f}s "
                    f"(codes [{r['code_min']}, {r['code_max']}], KCL={r['kcl_residual_ua']:.2f} uA)",
                )
            )

    # Effective differential full scale (all 4 records)
    for key, *_ in RECORDS:
        r = results.get(key) or {"error": "missing record"}
        if "error" in r or not _is_finite(r.get("fs_vpp")):
            raw.append((f"fs_vpp_{key}", False, "simulation failed or non-finite"))
        else:
            fs = float(r["fs_vpp"])
            ok = FS_VPP_MIN <= fs <= FS_VPP_MAX
            raw.append(
                (
                    f"fs_vpp_{key}",
                    ok,
                    f"fs_vpp={fs:.7f} Vpp (sig={r['signal_dbfs']:.2f} dBFS; limit [{FS_VPP_MIN}, {FS_VPP_MAX}])",
                )
            )

    # Low-frequency input-to-code polarity
    r_low = results.get("tt_low") or {"error": "missing record"}
    if "error" in r_low or not _is_finite(r_low.get("polarity_corr")):
        raw.append(("polarity_tt_low", False, "simulation failed or non-finite"))
    else:
        corr = float(r_low["polarity_corr"])
        raw.append(
            (
                "polarity_tt_low",
                corr >= POLARITY_CORR_MIN,
                f"polarity_corr={corr:+.7f} at {r_low.get('latency_cycles')} cycles latency (limit >= {POLARITY_CORR_MIN})",
            )
        )

    # Nominal 256-point ENOB and SFDR
    r_nom = results.get("tt_nyquist") or {"error": "missing record"}
    if "error" in r_nom or not _is_finite(r_nom.get("enob")):
        raw.append(("enob_tt_nyquist", False, "simulation failed or non-finite"))
    else:
        raw.append(
            (
                "enob_tt_nyquist",
                float(r_nom["enob"]) >= ENOB_MIN_NOMINAL,
                f"ENOB={r_nom['enob']:.7f} b (SNDR={r_nom['sndr_db']:.2f} dB; limit >= {ENOB_MIN_NOMINAL})",
            )
        )
    if "error" in r_nom or not _is_finite(r_nom.get("sfdr_db")):
        raw.append(("sfdr_tt_nyquist", False, "simulation failed or non-finite"))
    else:
        raw.append(
            (
                "sfdr_tt_nyquist",
                float(r_nom["sfdr_db"]) >= SFDR_MIN_DB,
                f"SFDR={r_nom['sfdr_db']:.6f} dB (limit >= {SFDR_MIN_DB} dB)",
            )
        )

    # Mismatch 128-point ENOB (3 records)
    for key in ("ss_nyquist", "ff_nyquist", "tt_low"):
        r = results.get(key) or {"error": "missing record"}
        if "error" in r or not _is_finite(r.get("enob")):
            raw.append((f"enob_{key}", False, "simulation failed or non-finite"))
        else:
            raw.append(
                (
                    f"enob_{key}",
                    float(r["enob"]) >= ENOB_MIN_MISMATCH,
                    f"ENOB={r['enob']:.7f} b (SNDR={r['sndr_db']:.2f} dB; limit >= {ENOB_MIN_MISMATCH})",
                )
            )

    # Power (all 4 records: max of kept-window and full-[0, tstop] unsigned power)
    for key, *_ in RECORDS:
        r = results.get(key) or {"error": "missing record"}
        if "error" in r or not _is_finite(r.get("power_w")):
            raw.append((f"power_{key}", False, "simulation failed or non-finite"))
        else:
            pw_w = float(r["power_w"])
            raw.append(
                (
                    f"power_{key}",
                    pw_w <= POWER_MAX_W,
                    f"power={r['power_uw']:.6f} uW (kept={r['power_kept_uw']:.6f}, full={r['power_full_uw']:.6f}; limit <= {POWER_MAX_W * 1e6:.0f} uW)",
                )
            )

    core_functional_ok = (
        "error" not in r_nom
        and _is_finite(r_nom.get("enob"))
        and float(r_nom["enob"]) >= CORE_ENOB_MIN
        and _is_finite(r_nom.get("fs_vpp"))
        and CORE_FS_VPP_MIN <= float(r_nom["fs_vpp"]) <= CORE_FS_VPP_MAX
    )
    kcl_violation = any(
        "kcl" in str((results.get(key) or {}).get("error", "")).lower()
        for key in [k for k, *_ in RECORDS] + ["reset_control"]
    )
    signoff_ok = bool(rules_ok) and bool(soa_ok) and not kcl_violation

    specs = [
        {
            "id": cid,
            "group": RUBRIC_SPEC[cid][0],
            "weight": RUBRIC_SPEC[cid][1],
            "core_gated": RUBRIC_SPEC[cid][2],
            "raw_passed": ok,
            "detail": msg,
        }
        for cid, ok, msg in raw
    ]
    return build_rubric(specs, core_functional_ok=core_functional_ok, signoff_ok=signoff_ok)


def build_power_metrics(rules_ok: bool, results: dict[str, dict] | None) -> dict:
    """Build schema v1.0 power_metrics.json with unrounded power (mW) across all 4 SAR ADC records."""
    lim_mw = float(POWER_MAX_W * 1e3)
    pm_checks: list[dict] = []
    vals: list[float] = []
    for key, *_ in RECORDS:
        chk_name = f"power_{key}"
        r = (results or {}).get(key) if (rules_ok and results is not None) else None
        if not rules_ok or r is None or "error" in r or not _is_finite(r.get("power_w")):
            measured = None
            non_power = True
            passed = False
        else:
            pw_w = float(r["power_w"])
            measured = pw_w * 1e3
            non_power = measured < 0.0
            passed = (not non_power) and (pw_w <= POWER_MAX_W)
            vals.append(measured)
        pm_checks.append({
            "check": chk_name,
            "subcheck": key,
            "measured": measured,
            "limit": lim_mw,
            "mode": "lower_ratio",
            "ceiling": None,
            "unit": "mW",
            "passed": bool(passed),
            "worst_case": key,
            "non_power_failure": bool(non_power),
        })
    return {
        "schema_version": "1.0",
        "primary_power_value": max(vals) if vals else None,
        "primary_power_unit": "mW",
        "checks": pm_checks,
    }


def _write_power_metrics(payload: dict, output: Path = OUTPUT) -> None:
    output.mkdir(parents=True, exist_ok=True)
    (output / "power_metrics.json").write_text(
        json.dumps(payload, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    rules_ok, rules_msg = run_netlist_check()
    if not rules_ok:
        rubric = evaluate_rubric(rules_ok, rules_msg, None)
        _write_power_metrics(build_power_metrics(rules_ok, None), OUTPUT)
        write_rubric_results(rubric, OUTPUT)
        return

    results = run_all_records()
    rubric = evaluate_rubric(rules_ok, rules_msg, results)
    _write_power_metrics(build_power_metrics(rules_ok, results), OUTPUT)
    write_rubric_results(rubric, OUTPUT)


if __name__ == "__main__":
    main()
