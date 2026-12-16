#!/usr/bin/env python3
"""Electrical signoff for the IHP SG13G2 CML-to-CMOS converter.

Every check comes from the transients of tb_clk.spi (2.0 GHz differential clock across 0.80/0.88/0.96 V CM at
200 mVppd and 600 mVppd overdrive at 0.88 V) and tb_prbs.spi (4.0 Gb/s 127-bit PRBS7 at 0.88 V CM, 200 mVppd)
across the 30-point PVT grid (nominal + 7 MOS/R/C corners x 2 supplies x 2 temperatures + 1 unpublished interior
point). Every ngspice run goes through ihp_signoff, enforcing netlist legality and transient MOS SOA ratings on the
exact same waveform data measured by cml_measure.
"""

import json
import math
import subprocess
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cml_measure
import ihp_signoff
from utils import write_results

HERE = Path(__file__).resolve().parent
OUTPUT = Path("/logs/verifier")
MODELS = "/opt/ihp/pdk/ihp-sg13g2/libs.tech/ngspice/models"
JOBS = 4  # verifier container has 4 CPUs; each ngspice run is single-threaded
STARTED = time.monotonic()

# Declared PVT coverage (30 points):
# - Nominal: tt/typ/typ at 1.20 V, 27 C
# - Complete 7 x 2 x 2 = 28 bounding-box corners over 7 process sections x {1.08, 1.32 V} x {-40, 125 C}
# - One unpublished interior point inside the declared 1.08-1.32 V, -40-125 C operating box
PROCESS_CORNERS = (
    ("tt_typ", "mos_tt", "res_typ", "cap_typ"),
    ("ff_bcs", "mos_ff", "res_bcs", "cap_bcs"),
    ("ss_wcs", "mos_ss", "res_wcs", "cap_wcs"),
    ("fs_typ", "mos_fs", "res_typ", "cap_typ"),
    ("sf_typ", "mos_sf", "res_typ", "cap_typ"),
    ("tt_hl",  "mos_tt", "res_wcs", "cap_bcs"),
    ("tt_lh",  "mos_tt", "res_bcs", "cap_wcs"),
)
NOMINAL_PVT = ("tt_typ_1.20v_27c", "mos_tt", "res_typ", "cap_typ", 1.20, 27)
INTERIOR_PVT = ("ss_typ_1.14v_70c", "mos_ss", "res_typ", "cap_typ", 1.14, 70)
PVT_POINTS = (
    (NOMINAL_PVT,)
    + tuple(
        (f"{label}_{supply:.2f}v_{temp}c", mos, res, cap, supply, temp)
        for label, mos, res, cap in PROCESS_CORNERS
        for supply in (1.08, 1.32)
        for temp in (-40, 125)
    )
    + (INTERIOR_PVT,)
)

RUNS = (
    ("clk", "tb_clk.spi"),
    ("prbs", "tb_prbs.spi"),
)
COMPLETION_MARKER = "CML2CMOS_BENCH_COMPLETE"

# Natural engineering specification limits (documented in /app/spec/README.md)
DCD_MAX_PCT = 5.0
SKEW_MAX_S = 25e-12
TPD_CLK_MAX_S = 400e-12
TRISE_MAX_S = 80e-12
TFALL_MAX_S = 80e-12
VOH_MIN = 0.95
VOL_MAX = 0.05
PRBS_NERR_MAX = 0.0
PRBS_TJ_MAX_S = 30e-12
PRBS_TDEL_MAX_S = 400e-12
PRBS_TDEL_SPREAD_MAX_S = 160e-12
POWER_MAX_W = 2.0e-3
CIN_MAX_F = 60e-15
IDC_IN_MAX_A = 5.0e-6
IBIAS_MIN_V = 0.15
IBIAS_HEADROOM_MIN_V = 0.20


class SimulationError(Exception):
    pass


def substitutions(pvt):
    _name, mos, res, cap, supply, temperature = pvt
    return {
        f'.lib "{MODELS}/cornerMOSlv.lib" mos_tt\n': f'.lib "{MODELS}/cornerMOSlv.lib" {mos}\n',
        f'.lib "{MODELS}/cornerRES.lib" res_typ\n': f'.lib "{MODELS}/cornerRES.lib" {res}\n',
        f'.lib "{MODELS}/cornerCAP.lib" cap_typ\n': f'.lib "{MODELS}/cornerCAP.lib" {cap}\n',
        ".param supply=1.2\n": f".param supply={supply:.12g}\n",
        ".param temperature=27\n": f".param temperature={temperature}\n",
    }


def run_one(pvt, run):
    name, bench = run
    row = {"pvt": pvt[0], "run": name}
    started = time.monotonic()
    try:
        source = (HERE / "benches" / bench).read_text()
        for old, new in substitutions(pvt).items():
            if source.count(old) != 1:
                raise SimulationError(f"bench substitution not unique: {old!r}")
            source = source.replace(old, new)
        with tempfile.TemporaryDirectory(prefix="cml2cmos-") as work:
            deck = Path(work) / bench
            deck.write_text(source)
            result = ihp_signoff.run(
                ["ngspice", "-b", str(deck)],
                cwd=work,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            output = result.stdout or ""
            if result.returncode != 0:
                rule = next((line for line in output.splitlines() if line.startswith("SIGNOFF RULE:")), "")
                raise SimulationError(rule or f"ngspice exited {result.returncode}: {output.strip()[-300:]}")
            if [line.strip() for line in output.splitlines()].count(COMPLETION_MARKER) != 1:
                raise SimulationError("missing or duplicate bench completion marker")
            raw = getattr(result, "raw", {}).get("signoff_tran")
            if raw is None:
                raise SimulationError("missing signoff_tran rawfile")
            row.update(cml_measure.measure(source, raw))
            row.update({f"peak_{k}": v for k, v in ihp_signoff.PEAK.pop(str(work), {}).items()})
    except (OSError, SimulationError, cml_measure.MeasureError, ihp_signoff.RuleError, ValueError) as error:
        row["error"] = str(error)
    except Exception as error:
        row["error"] = f"unexpected {type(error).__name__}: {error}"
    row["seconds"] = round(time.monotonic() - started, 1)
    return row


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def clk_ok_row(row):
    if "error" in row:
        return False, row["error"]
    nerr = row.get("clk_nerr")
    if not finite(nerr) or nerr > 0.0:
        return False, f"clk_nerr={nerr}"
    return True, ""


def prbs_ok_row(row):
    if "error" in row:
        return False, row["error"]
    nerr, eerr = row.get("nerr"), row.get("prbs_edge_err")
    if not (finite(nerr) and finite(eerr)):
        return False, "non-finite nerr or prbs_edge_err"
    if nerr > PRBS_NERR_MAX or eerr > 0.0:
        return False, f"nerr={nerr:g}, edge_err={eerr:g}"
    return True, ""


def nominal_gate(rows):
    """Fast fail-closed function gate on nominal clk and prbs runs."""
    crow = rows.get((NOMINAL_PVT[0], "clk"))
    if crow is None:
        return "missing nominal clk run"
    ok, why = clk_ok_row(crow)
    if not ok:
        return f"nominal clk: {why}"
    prow = rows.get((NOMINAL_PVT[0], "prbs"))
    if prow is None:
        return "missing nominal prbs run"
    ok, why = prbs_ok_row(prow)
    if not ok:
        return f"nominal prbs: {why}"
    return None


def run_all():
    """Run nominal first as a fast fail-closed gate; if nominal toggles cleanly with 0 PRBS errors, run all 30 PVTs."""
    rows_list = []
    with ThreadPoolExecutor(min(JOBS, 2)) as pool:
        nom_rows = list(pool.map(lambda r: run_one(NOMINAL_PVT, r), RUNS))
    rows_list.extend(nom_rows)
    row_map = {(r["pvt"], r["run"]): r for r in rows_list}
    if nominal_gate(row_map) is None and not ihp_signoff.VIOLATIONS:
        remaining_pvts = [p for p in PVT_POINTS if p[0] != NOMINAL_PVT[0]]
        # Longest runs (clk) first so the 4-worker pool stays balanced
        jobs = [(pvt, run) for run in (("clk", "tb_clk.spi"), ("prbs", "tb_prbs.spi")) for pvt in remaining_pvts]
        with ThreadPoolExecutor(JOBS) as pool:
            rows_list.extend(pool.map(lambda job: run_one(*job), jobs))
        row_map = {(r["pvt"], r["run"]): r for r in rows_list}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "signoff.json").write_text(json.dumps(rows_list, indent=0, sort_keys=True) + "\n")
    for row in rows_list:
        compact = {k: (float(f"{v:.4g}") if isinstance(v, float) else v) for k, v in row.items()}
        print(json.dumps(compact, sort_keys=True), flush=True)
    return row_map


def check_clock_function(rows):
    failures = []
    for pvt in PVT_POINTS:
        row = rows.get((pvt[0], "clk"))
        where = f"{pvt[0]}/clk"
        if row is None:
            failures.append(f"{where}: not simulated (nominal gate failed)")
            continue
        ok, why = clk_ok_row(row)
        if not ok:
            failures.append(f"{where}: {why}")
    if failures:
        return False, f"{len(failures)} failure(s), e.g. {failures[0]}"
    return True, f"exact 1:1 toggling and zero missing/extra full-swing edges across 4 conditions at {len(PVT_POINTS)} PVT points"


def check_clock_dcd(rows):
    failures, vals = [], []
    for pvt in PVT_POINTS:
        row = rows.get((pvt[0], "clk"))
        where = f"{pvt[0]}/clk"
        if row is None:
            failures.append(f"{where}: not simulated (nominal gate failed)")
            continue
        ok, why = clk_ok_row(row)
        if not ok:
            failures.append(f"{where}: {why}")
            continue
        d = row.get("dcd")
        if not finite(d) or d > DCD_MAX_PCT or d < 0.0:
            failures.append(f"{where}: dcd={d:.2f}% (max {DCD_MAX_PCT:g}%)")
        else:
            vals.append(d)
    if failures:
        return False, f"{len(failures)} failure(s), e.g. {failures[0]}"
    return True, f"worst clock DCD {max(vals):.2f}% (range {min(vals):.2f}-{max(vals):.2f}%, max {DCD_MAX_PCT:g}%)"


def check_complementary_skew(rows):
    failures, c_max, p_max = [], 0.0, 0.0
    for pvt in PVT_POINTS:
        crow = rows.get((pvt[0], "clk"))
        if crow is None:
            failures.append(f"{pvt[0]}/clk: not simulated (nominal gate failed)")
        else:
            ok, why = clk_ok_row(crow)
            if not ok:
                failures.append(f"{pvt[0]}/clk: {why}")
            else:
                sk = crow.get("skew")
                if not finite(sk) or sk > SKEW_MAX_S or sk < 0.0:
                    failures.append(f"{pvt[0]}/clk: skew={sk * 1e12:.1f} ps (max {SKEW_MAX_S * 1e12:g} ps)")
                else:
                    c_max = max(c_max, sk)
        prow = rows.get((pvt[0], "prbs"))
        if prow is None:
            failures.append(f"{pvt[0]}/prbs: not simulated (nominal gate failed)")
        else:
            ok, why = prbs_ok_row(prow)
            if not ok:
                failures.append(f"{pvt[0]}/prbs: {why}")
            else:
                sk = prow.get("skew")
                if not finite(sk) or sk > SKEW_MAX_S or sk < 0.0:
                    failures.append(f"{pvt[0]}/prbs: skew={sk * 1e12:.1f} ps (max {SKEW_MAX_S * 1e12:g} ps)")
                else:
                    p_max = max(p_max, sk)
    if failures:
        return False, f"{len(failures)} failure(s), e.g. {failures[0]}"
    return True, f"worst complementary skew: clk {c_max * 1e12:.1f} ps, prbs {p_max * 1e12:.1f} ps (max {SKEW_MAX_S * 1e12:g} ps)"


def check_clock_delay_and_slew(rows):
    failures, td_max, tr_max, tf_max = [], 0.0, 0.0, 0.0
    for pvt in PVT_POINTS:
        row = rows.get((pvt[0], "clk"))
        where = f"{pvt[0]}/clk"
        if row is None:
            failures.append(f"{where}: not simulated (nominal gate failed)")
            continue
        ok, why = clk_ok_row(row)
        if not ok:
            failures.append(f"{where}: {why}")
            continue
        td, tr, tf = row.get("tpd_max"), row.get("trise"), row.get("tfall")
        if not (finite(td) and finite(tr) and finite(tf)):
            failures.append(f"{where}: non-finite tpd_max/trise/tfall")
        elif td > TPD_CLK_MAX_S or td <= 0.0:
            failures.append(f"{where}: tpd_max={td * 1e12:.1f} ps (max {TPD_CLK_MAX_S * 1e12:g} ps)")
        elif tr > TRISE_MAX_S or tr <= 0.0:
            failures.append(f"{where}: trise={tr * 1e12:.1f} ps (max {TRISE_MAX_S * 1e12:g} ps)")
        elif tf > TFALL_MAX_S or tf <= 0.0:
            failures.append(f"{where}: tfall={tf * 1e12:.1f} ps (max {TFALL_MAX_S * 1e12:g} ps)")
        else:
            td_max, tr_max, tf_max = max(td_max, td), max(tr_max, tr), max(tf_max, tf)
    if failures:
        return False, f"{len(failures)} failure(s), e.g. {failures[0]}"
    return True, (
        f"worst clock tpd={td_max * 1e12:.1f} ps (<= {TPD_CLK_MAX_S * 1e12:g}), "
        f"trise={tr_max * 1e12:.1f} ps, tfall={tf_max * 1e12:.1f} ps (<= {TRISE_MAX_S * 1e12:g})"
    )


def check_output_levels(rows):
    failures, voh_min, vol_max = [], 1.0, 0.0
    for pvt in PVT_POINTS:
        crow = rows.get((pvt[0], "clk"))
        if crow is None:
            failures.append(f"{pvt[0]}/clk: not simulated (nominal gate failed)")
        else:
            ok, why = clk_ok_row(crow)
            if not ok:
                failures.append(f"{pvt[0]}/clk: {why}")
            else:
                vh, vl = crow.get("voh"), crow.get("vol")
                if not (finite(vh) and finite(vl)) or vh < VOH_MIN or vl > VOL_MAX:
                    failures.append(f"{pvt[0]}/clk: voh={vh:.3f}, vol={vl:.3f} (req >= {VOH_MIN:g}, <= {VOL_MAX:g})")
                else:
                    voh_min, vol_max = min(voh_min, vh), max(vol_max, vl)
        prow = rows.get((pvt[0], "prbs"))
        if prow is None:
            failures.append(f"{pvt[0]}/prbs: not simulated (nominal gate failed)")
        else:
            ok, why = prbs_ok_row(prow)
            if not ok:
                failures.append(f"{pvt[0]}/prbs: {why}")
            else:
                vh, vl = prow.get("vhi"), prow.get("vlo")
                if not (finite(vh) and finite(vl)) or vh < VOH_MIN or vl > VOL_MAX:
                    failures.append(f"{pvt[0]}/prbs: vhi={vh:.3f}, vlo={vl:.3f} (req >= {VOH_MIN:g}, <= {VOL_MAX:g})")
                else:
                    voh_min, vol_max = min(voh_min, vh), max(vol_max, vl)
    if failures:
        return False, f"{len(failures)} failure(s), e.g. {failures[0]}"
    return True, f"worst clamped rails across clk+prbs: voh={voh_min:.3f} (>= {VOH_MIN:g}), vol={vol_max:.3f} (<= {VOL_MAX:g})"


def check_prbs_bit_errors(rows):
    failures = []
    for pvt in PVT_POINTS:
        row = rows.get((pvt[0], "prbs"))
        where = f"{pvt[0]}/prbs"
        if row is None:
            failures.append(f"{where}: not simulated (nominal gate failed)")
            continue
        ok, why = prbs_ok_row(row)
        if not ok:
            failures.append(f"{where}: {why}")
    if failures:
        return False, f"{len(failures)} failure(s), e.g. {failures[0]}"
    return True, f"0 bit errors (of 254 samples) and exact PRBS7 edge counts at all {len(PVT_POINTS)} PVT points"


def check_prbs_jitter(rows):
    failures, vals = [], []
    for pvt in PVT_POINTS:
        row = rows.get((pvt[0], "prbs"))
        where = f"{pvt[0]}/prbs"
        if row is None:
            failures.append(f"{where}: not simulated (nominal gate failed)")
            continue
        ok, why = prbs_ok_row(row)
        if not ok:
            failures.append(f"{where}: {why}")
            continue
        tj = row.get("tj")
        if not finite(tj) or tj > PRBS_TJ_MAX_S or tj < 0.0:
            failures.append(f"{where}: tj={tj * 1e12:.1f} ps (max {PRBS_TJ_MAX_S * 1e12:g} ps)")
        else:
            vals.append(tj)
    if failures:
        return False, f"{len(failures)} failure(s), e.g. {failures[0]}"
    return True, f"worst PRBS7 DDJ {max(vals) * 1e12:.1f} ps (range {min(vals) * 1e12:.1f}-{max(vals) * 1e12:.1f} ps, max {PRBS_TJ_MAX_S * 1e12:g} ps)"


def check_prbs_delay_and_spread(rows):
    failures, tdels = [], []
    for pvt in PVT_POINTS:
        row = rows.get((pvt[0], "prbs"))
        where = f"{pvt[0]}/prbs"
        if row is None:
            failures.append(f"{where}: not simulated (nominal gate failed)")
            continue
        ok, why = prbs_ok_row(row)
        if not ok:
            failures.append(f"{where}: {why}")
            continue
        td = row.get("tdel")
        if not finite(td) or td > PRBS_TDEL_MAX_S or td <= 0.0:
            failures.append(f"{where}: tdel={td * 1e12:.1f} ps (max {PRBS_TDEL_MAX_S * 1e12:g} ps)")
        else:
            tdels.append(td)
    if failures:
        return False, f"{len(failures)} failure(s), e.g. {failures[0]}"
    span = max(tdels) - min(tdels)
    if span > PRBS_TDEL_SPREAD_MAX_S:
        return False, f"PRBS7 tdel PVT spread {span * 1e12:.1f} ps exceeds {PRBS_TDEL_SPREAD_MAX_S * 1e12:g} ps"
    return True, (
        f"PRBS7 tdel {min(tdels) * 1e12:.1f}-{max(tdels) * 1e12:.1f} ps "
        f"(spread {span * 1e12:.1f} ps <= {PRBS_TDEL_SPREAD_MAX_S * 1e12:g} ps)"
    )


def check_power(rows):
    failures, c_vals, p_vals = [], [], []
    for pvt in PVT_POINTS:
        crow = rows.get((pvt[0], "clk"))
        if crow is None:
            failures.append(f"{pvt[0]}/clk: not simulated (nominal gate failed)")
        else:
            ok, why = clk_ok_row(crow)
            if not ok:
                failures.append(f"{pvt[0]}/clk: {why}")
            else:
                p = crow.get("power")
                if not finite(p) or p > POWER_MAX_W or p < 0.0:
                    failures.append(f"{pvt[0]}/clk: power={p * 1e3:.3f} mW (max {POWER_MAX_W * 1e3:g} mW)")
                else:
                    c_vals.append(p)
        prow = rows.get((pvt[0], "prbs"))
        if prow is None:
            failures.append(f"{pvt[0]}/prbs: not simulated (nominal gate failed)")
        else:
            ok, why = prbs_ok_row(prow)
            if not ok:
                failures.append(f"{pvt[0]}/prbs: {why}")
            else:
                p = prow.get("power")
                if not finite(p) or p > POWER_MAX_W or p < 0.0:
                    failures.append(f"{pvt[0]}/prbs: power={p * 1e3:.3f} mW (max {POWER_MAX_W * 1e3:g} mW)")
                else:
                    p_vals.append(p)
    if failures:
        return False, f"{len(failures)} failure(s), e.g. {failures[0]}"
    return True, (
        f"clk {min(c_vals) * 1e3:.2f}-{max(c_vals) * 1e3:.2f} mW, "
        f"prbs {min(p_vals) * 1e3:.2f}-{max(p_vals) * 1e3:.2f} mW (max {POWER_MAX_W * 1e3:g} mW)"
    )


def check_input_and_bias_integrity(rows):
    failures, cins, idcs, ib_lo, ib_head = [], [], [], math.inf, math.inf
    for pvt in PVT_POINTS:
        crow = rows.get((pvt[0], "clk"))
        if crow is None:
            failures.append(f"{pvt[0]}/clk: not simulated (nominal gate failed)")
        elif "error" in crow:
            failures.append(f"{pvt[0]}/clk: {crow['error']}")
        else:
            c = crow.get("cin")
            idc = crow.get("idc_in")
            ib = crow.get("ibias_min")
            ih = crow.get("ibias_headroom")
            if not (finite(c) and finite(idc) and finite(ib) and finite(ih)):
                failures.append(f"{pvt[0]}/clk: non-finite input/bias integrity value")
            else:
                reasons = []
                if c > CIN_MAX_F or c < 0.0:
                    reasons.append(f"cin={c * 1e15:.2f} fF (max {CIN_MAX_F * 1e15:g} fF)")
                if idc > IDC_IN_MAX_A or idc < 0.0:
                    reasons.append(f"|I_in_dc|={idc * 1e6:.2f} uA (max {IDC_IN_MAX_A * 1e6:g} uA)")
                if ib < IBIAS_MIN_V or ih < IBIAS_HEADROOM_MIN_V:
                    reasons.append(f"ibias out of compliance (min={ib:.3f} V, vdd-ib={ih:.3f} V)")
                if reasons:
                    failures.append(f"{pvt[0]}/clk: " + "; ".join(reasons))
                else:
                    cins.append(c)
                    idcs.append(idc)
                    ib_lo = min(ib_lo, ib)
                    ib_head = min(ib_head, ih)
        prow = rows.get((pvt[0], "prbs"))
        if prow is None:
            failures.append(f"{pvt[0]}/prbs: not simulated (nominal gate failed)")
        elif "error" in prow:
            failures.append(f"{pvt[0]}/prbs: {prow['error']}")
        else:
            idc = prow.get("idc_in")
            ib = prow.get("ibias_min")
            ih = prow.get("ibias_headroom")
            if not (finite(idc) and finite(ib) and finite(ih)):
                failures.append(f"{pvt[0]}/prbs: non-finite input/bias integrity value")
            elif idc > IDC_IN_MAX_A or idc < 0.0:
                failures.append(f"{pvt[0]}/prbs: |I_in_dc|={idc * 1e6:.2f} uA (max {IDC_IN_MAX_A * 1e6:g} uA)")
            elif ib < IBIAS_MIN_V or ih < IBIAS_HEADROOM_MIN_V:
                failures.append(
                    f"{pvt[0]}/prbs: ibias out of compliance (min={ib:.3f} V, vdd-ib={ih:.3f} V)"
                )
            else:
                idcs.append(idc)
                ib_lo = min(ib_lo, ib)
                ib_head = min(ib_head, ih)
    if failures:
        return False, f"{len(failures)} failure(s), e.g. {failures[0]}"
    return True, (
        f"cin {min(cins) * 1e15:.1f}-{max(cins) * 1e15:.1f} fF (<= {CIN_MAX_F * 1e15:g}), "
        f"|I_in_dc| <= {max(idcs) * 1e6:.2f} uA (<= {IDC_IN_MAX_A * 1e6:g}), "
        f"ibias min={ib_lo:.2f} V, headroom={ib_head:.2f} V"
    )


CHECKS = {
    "clock_function": check_clock_function,
    "clock_dcd": check_clock_dcd,
    "complementary_skew": check_complementary_skew,
    "clock_delay_and_slew": check_clock_delay_and_slew,
    "output_levels": check_output_levels,
    "prbs_bit_errors": check_prbs_bit_errors,
    "prbs_jitter": check_prbs_jitter,
    "prbs_delay_and_spread": check_prbs_delay_and_spread,
    "power": check_power,
    "input_and_bias_integrity": check_input_and_bias_integrity,
}
INTEGRITY_CHECKS = ("input_and_bias_integrity",)


def evaluate(rows):
    results = []
    gate = nominal_gate(rows)
    for name, fn in CHECKS.items():
        try:
            results.append((name, *fn(rows)))
        except (KeyError, TypeError, ValueError) as error:
            results.append((name, False, f"evaluation error: {type(error).__name__}: {error}"))
    zero = f"nominal function gate: {gate}" if gate else None
    failed_int = [name for name, ok, _ in results if not ok and name in INTEGRITY_CHECKS]
    if failed_int and not zero:
        zero = f"integrity check failed: {', '.join(failed_int)}"
    return results, zero


def finish(results, processes, zero=None):
    write_results(results, OUTPUT, zero)
    print(
        f"graded_points={len(PVT_POINTS)} ngspice_processes={processes} "
        f"wall_clock_s={time.monotonic() - STARTED:.1f}",
        flush=True,
    )


def main():
    try:
        rows = run_all()
        results, zero = evaluate(rows)
        finish(results, len(rows), zero)
    except Exception as error:
        traceback.print_exc()
        reason = f"verifier error: {type(error).__name__}: {error}"
        finish([(name, False, reason) for name in CHECKS], 0)


if __name__ == "__main__":
    main()
