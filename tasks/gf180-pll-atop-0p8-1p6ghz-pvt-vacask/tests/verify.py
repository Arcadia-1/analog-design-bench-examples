#!/usr/bin/env python3
"""Hidden verifier of the GF180MCU PLL analog-top task (VACASK).

Runs the eligibility check, then every simulation of the check table of spec/README.md, judges the
checks and writes reward.json (0 or 1) and report.json. Environment variables for development:
PLL_DESIGN, PLL_CONFIG, PLL_LOG_DIR, PLL_WORK, PLL_JOBS, PLL_ONLY (comma-separated check ids).
"""
import json
import math
import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")      # before numpy: no idle worker threads
os.environ.setdefault("OMP_NUM_THREADS", "1")
import signal
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_circuit as cc
import pll_signoff as ps

DESIGN = os.environ.get("PLL_DESIGN", "/app/pll_blocks.sim")
CONFIG = os.environ.get("PLL_CONFIG", "/app/config.json")
LOG_DIR = os.environ.get("PLL_LOG_DIR", "/logs/verifier")
WORK = os.environ.get("PLL_WORK", "/tmp/pll_verify")

# ----------------------------------------------------------------------------- limits (spec/README.md, section 6)
LIM = dict(
    area=0.50e-6,
    hb_top=1.60e9, hb_bot=1.12e9, lb_top=1.20e9, lb_bot=0.80e9,
    overlap=0.20, kvco=(5e6, 50e6), klin=0.08, amp=0.20, tstart=100e-9,
    pn_tt=-128.0, pn_sh=-120.0, drift=0.005, psrr=35.0, stress=4.32, ktune=(0.7, 1.3), tune_lag=10.0,
    osc_dc=(0.25e-12, 0.25), osc_g=5e-6,
    hilo=1.0e-9, duty=(0.45, 0.55), duty1=(0.45, 0.55), edge=70e-12, same=0.20, runt=0.5, gate_pulses=5, gate_period=0.02,
    cin=40e-15, gin=200e-6, pfd_cin=20e-15, pfd_gin=10e-6,
    icp_tol=0.10, mism=0.018, leak=20e-9, gain=(0.75, 1.25), offset=100e-12, mc=0.018,
    rratio=0.03, force=0.015, force_pp=0.01, ext=0.010, atest_v=0.03, atest_i=(17e-6, 23e-6), atest_off=1e-6,
    vlock=(0.8, 2.5), bw=(0.4e6, 1.6e6), pm=58.0, tlock=6.0e-6, spur=-70.0, spur_ferr=10e-6,
    pn=(-110.0, -117.0, -140.0), jitter=400e-15, meas_rest=0.5,
    ftol=1e-3, fabs=0.005, power=25e-3, ioff=20e-6, off_level=0.1, vctrl_leak=20e-9, vctrl_osc=1e-6, vctrl_osc_settled=100e-9,
    chip_i=0.10, chip_amp=(0.85, 1.15), noise_f=0.005, cov_drift=0.005, cov_mid=0.20, cov_k=1.5,
    twin_abs=0.010, twin_rel=0.25, twin_resp=(0.3, 2.0), twin_shift=0.1e-9, mon_ratio=0.05, pin_power=10e-6,
    noise_power=0.05, noise_blk=(50e-6, 0.10), lf_power=1e-6, ibias_headroom=0.5,
)
CHECKS = (["E1", "E2"] + ["V%d" % k for k in range(1, 12)] + ["C%d" % k for k in range(1, 11)]
          + ["P%d" % k for k in range(1, 6)] + ["L1", "A1", "A2"] + ["S%d" % k for k in range(1, 9)]
          + ["T1", "T2", "T3", "T4", "T5"])

# ----------------------------------------------------------------------------- coverage
ALL = list(ps.CORNERS)
PAIRS = ((0, 1), (1, 2), (3, 4), (7, 8), (15, 16))                 # adjacent sub-bands checked for overlap: every bit transition
TUNE_CODES = (0, 1, 2, 3, 4, 7, 8, 15, 16, 31)                     # KVCO
KLIN_CODES = (0, 16, 31)
KLIN_V = (ps.VLO, 1.225, ps.VMID, 2.075, ps.VHI)
STRESS_CORNER = "FAST-COLD"
N_TT = (10, 12, 15, 16, 20, 21, 25, 26, 32, 35, 42, 52, 64, 80, 85, 106, 170, 213)
# feedback ratios at TT, 1.6 GHz: every N of the frequency points, and in each range 2^k to 2^(k+1) - 1 values
# that set every program bit (bits 0 to k - 1) both ways
N_SLOW = (10, 80, 255)                                             # at SLOW-HOT, 1.68 GHz
CM = {10: 1.1, 12: 0.6, 15: 2.4, 16: 0.6, 20: 1.1, 21: 2.4, 25: 0.6, 26: 1.1, 32: 0.6, 35: 1.1, 42: 0.6, 52: 2.4, 64: 1.1,
      80: 2.4, 85: 1.1, 106: 2.4, 170: 2.4, 213: 0.6, 255: 1.1}   # common-mode level of vcop / vcon per run
RP = ((1, 4, 0.5), (2, 1, 0.6), (3, 8, 0.4), (4, 2, 0.4))          # (R, P, FREF duty) at FREF = 160 MHz: the codes of
                                                                   # R and P differ in every run
RP_SLOW = (2, 3)                                                   # the R of the combinations also run at SLOW-HOT (P = 1, 8)
# lock runs: (point, start). lo / hi: from VCTRL = 0.8 / 2.5 V; far: from the window edge farther from the lock
# voltage; mid: from mid-point mode (vcforce released)
LOCK = (("F01", "lo"), ("F01", "hi"), ("F11", "mid"))
TOP_CORNERS = ("TT", "SLOW-HOT", "SLOW-COLD")                              # band tops (capb 0) are hardest slow
BOTTOM_CORNERS = ("TT", "FAST-COLD", "FAST-HOT")                           # band bottoms (capb 31) are hardest fast
LONG_ENDS = (tuple((c, 0, ps.VHI) for c in TOP_CORNERS if c != "TT")          # 1.0 us runs at the corners where each band
             + tuple((c, 31, ps.VLO) for c in BOTTOM_CORNERS if c != "TT"))      # end binds (TT lies between them)
CHIP_ENDS = (("SLOW-HOT", 0, ps.VHI), ("FAST-COLD", 31, ps.VLO))           # band tops at SLOW-HOT, bottoms at FAST-COLD
SPUR = ("F01", "F11")                                              # reference spur: runs that start in lock
GAIN = ("F01", "F11", "F16")                                       # measured loop gain
SEED = dict(vco=5, pn=7, push=5, cpn=9, mc=23, top=5)              # not the defaults of the public benches
GATE_SHIFT = 0.043                                                 # out_en phase offset (periods)
MC_SAMPLES = 24                                                    # P5: every one must give a value
F13_DTS = (-2e-9, -1e-9, -100e-12, -20e-12, 0.0, 20e-12, 100e-12, 1e-9, 2e-9)   # ckfb delays at 160 MHz
# rough CPU seconds per job, only used to order the queue (longest first)
COST = dict(vco_point=11, vco_noise=200, vco_push=170, vco_tune=180, vco_cctrl=2, cp_static=6, cp_phase=25, cp_noise=150, cp_mc=40,
            loop_z=7, atest_force=80, atest_current=1, clk_run=40, clk_gate=60, clk_cin=6, top_off=20, loop_lock=160, loop_spur=60,
            loop_gain=150, top_run=250, top_step=250, loop_twin=10, top_vco=80, top_noise=330, top_icp=5)


def load_config(path):
    """Read config.json: {"F01": {"band": .., "capb": .., "icp": .., "lfr": ..}, ...}. Returns (cfg, errors)."""
    try:
        with open(path) as handle:
            cfg = json.load(handle)
    except Exception as exc:
        return None, ["cannot read %s: %s" % (path, exc)]
    if not isinstance(cfg, dict):
        return None, ["config.json must be a JSON object"]
    errors = []
    rng = dict(band=(0, 1), capb=(0, 31), icp=(0, 15), lfr=(0, 7))
    for pt in ps.FPOINTS:
        c = cfg.get(pt)
        if not isinstance(c, dict):
            errors.append("config.json: %s is missing" % pt)
            continue
        for k, (lo, hi) in rng.items():
            v = c.get(k)
            if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
                errors.append("config.json: %s.%s must be an integer from %d to %d" % (pt, k, lo, hi))
    return (cfg if not errors else None), errors


# ----------------------------------------------------------------------------- job plan
def J(func, checks, deps=(), make=None, **kw):
    """A job: a function of pll_signoff, its arguments (or make(results) -> arguments or None, for a job that
    needs the results of the jobs `deps`), and the ids of the checks that use the result."""
    return dict(func=func, kw=kw, ids=set(checks.split()), deps=tuple(deps), make=make)


def fkey(c, v):
    return "vco:TT:%d:%d:%g" % (c["band"], c["capb"], v)


def fkeys(cfg, pt):
    return [fkey(cfg[pt], v) for v in (ps.VLO, ps.VMID, ps.VHI)]


def rget(res, key, field=None):
    r = res.get(key)
    if not isinstance(r, dict) or "error" in r:
        return None
    return r if field is None else r.get(field)


def lock(cfg, res, pt):
    """loop_point() of a frequency point without the loop gain (parabola, lock voltage, KVCO), or None."""
    f3 = [rget(res, k, "f") for k in fkeys(cfg, pt)]
    if None in f3:
        return None
    try:
        return ps.loop_point(pt, cfg[pt], f3)
    except Exception:
        return None


def vlock(cfg, res, pt):
    """Lock voltage of a point as the benches take it, or None."""
    m = lock(cfg, res, pt)
    return ps.vkey(m["vlock"]) if m and m["vlock"] == m["vlock"] else None


def case(result, key, fields):
    """The entries of a multi-case result (loop_z, vco_cctrl) for one case, or None."""
    if not isinstance(result, dict) or "error" in result or list(key) not in result.get("cases", []):
        return None
    k = result["cases"].index(list(key))
    return {f: result[f][k] for f in fields}


def point(cfg, res, pt):
    """loop_point() of a frequency point from the results (with the loop gain when its inputs exist), or None."""
    c = cfg[pt]
    m = lock(cfg, res, pt)
    if not m or m["vlock"] != m["vlock"]:
        return m
    v = ps.vkey(m["vlock"])
    cv = case(res.get("cctrl"), (c["band"], c["capb"], v), ("c",))
    lz = case(res.get("lz"), (c["lfr"], c["icp"], v), ("z", "r", "c1", "c2"))
    cps = [rget(res, "cps:TT:%d" % i) for i in (0, 7, 15)]
    own = rget(res, "cps:TT:%d" % c["icp"])
    if cv is None or lz is None or None in cps or own is None:
        return m
    try:
        return ps.loop_point(pt, c, [rget(res, k, "f") for k in fkeys(cfg, pt)], cv["c"],
                             [0.5 * (x["up"][1] + x["dn"][1]) for x in cps], dict(lz, f=res["lz"]["f"]),
                             i_cp=0.5 * (own["up"][1] + own["dn"][1]))
    except Exception:
        return m


def fb_shift(pre, post):
    """How far the last rising ckfb edge after the release lies from where the pre-release rate (a line fitted
    through the edges before the release) puts it (s); negative: the VCO has run faster."""
    pre = np.asarray(pre, float); post = np.asarray(post, float)
    if len(pre) < 3 or len(post) < 3:
        return float("nan")
    slope, icept = np.polyfit(np.arange(len(pre)), pre, 1)
    k0 = np.round((post[0] - icept) / slope)                        # the first edge after the release: hardly moved yet
    return float(post[-1] - (icept + (k0 + len(post) - 1) * slope))


def twin_rms(chip, twin):
    """RMS difference between the chip's VCTRL and the twin's from the release on, and the RMS excursion of the
    twin's VCTRL from its value at the release (V); None when the runs do not match."""
    if not chip or not twin or not len(twin.get("v_cl", [])) == len(chip.get("v_cl", [])) > 10:
        return None
    grid = chip["grid0"] + ps.CHIP_GRID * np.arange(len(chip["v_cl"]))
    sel = grid >= chip["stop"]
    vc, vt = np.asarray(chip["v_cl"])[sel], np.asarray(twin["v_cl"])[sel]
    return float(np.sqrt(np.mean((vc - vt) ** 2))), float(np.sqrt(np.mean((vt - vt[0]) ** 2)))


def p1_codes(cfg):
    """icp codes P1 runs at TT besides 0, 7 and 15: every code a frequency point uses and the one-hot codes."""
    return sorted(({cfg[pt]["icp"] for pt in ps.FPOINTS} | {1, 2, 4, 8}) - {0, 7, 15})


def p4_points(cfg):
    """Frequency points whose icp code gets a P4 run of its own: in order, the first point of every code that
    neither F01 nor F13 uses (those two have their own runs)."""
    done, pts = {cfg["F01"]["icp"], cfg["F13"]["icp"]}, []
    for pt in ps.FPOINTS:
        if cfg[pt]["icp"] not in done:
            done.add(cfg[pt]["icp"]); pts.append(pt)
    return pts


def lock_start(m, which):
    """Start voltage of a lock run, or None for a start from mid-point mode."""
    far = ps.VHI if m["vlock"] < ps.VMID else ps.VLO
    return {"lo": ps.VLO, "hi": ps.VHI, "far": far, "mid": None}[which]


def stress_keys(cfg):
    """The vco_point runs of the stress check: both ends of both bands and the F01 setting."""
    f01 = cfg["F01"]
    keys = {"vco:%s:%d:0:%g" % (STRESS_CORNER, band, ps.VHI): (band, 0, ps.VHI) for band in (1, 0)}
    keys.update({"vco:%s:%d:31:%g" % (STRESS_CORNER, band, ps.VLO): (band, 31, ps.VLO) for band in (1, 0)})
    keys["vco:%s:%d:%d:%g" % (STRESS_CORNER, f01["band"], f01["capb"], ps.VHI)] = (f01["band"], f01["capb"], ps.VHI)
    return keys


def tune_settings(cfg):
    """The distinct (band, capb) settings of the frequency points, in the order of the points."""
    out = []
    for pt in ps.FPOINTS:
        s = (cfg[pt]["band"], cfg[pt]["capb"])
        if s not in out:
            out.append(s)
    return out


def tune_point(cfg, band, capb):
    """The first frequency point that uses a band / sub-band: its lock voltage is where the tuning is measured."""
    return [pt for pt in ps.FPOINTS if (cfg[pt]["band"], cfg[pt]["capb"]) == (band, capb)][0]


def plan(cfg):
    """{key: job} for a configuration."""
    jobs = {}

    def add(key, job):
        if key in jobs:
            jobs[key]["ids"].update(job["ids"])
        else:
            jobs[key] = job

    f01 = cfg["F01"]
    late = "S2 S3 S4 S5 S6 S7 S8 T1 T2 T4 T5 P4"                   # checks that need the lock voltage of a point
    for pt in ps.FPOINTS:
        c = cfg[pt]
        ids = "S1 V8 V11 " + late + (" V9" if pt == "F01" else "")
        for v in (ps.VLO, ps.VMID, ps.VHI):
            add(fkey(c, v), J("vco_point", ids + " V6 V7", corner="TT", band=c["band"], capb=c["capb"], vctrl=v, seed=SEED["vco"]))
    for band in (1, 0):                                                        # band ends where each is hardest, with
        ids = ("V1" if band else "V2") + " V6 V7"                              # VCTRL 0.8, 1.65 and 2.5 V for the shape
        for corner in TOP_CORNERS:
            for v in (ps.VLO, ps.VMID, ps.VHI):
                add("vco:%s:%d:0:%g" % (corner, band, v), J("vco_point", ids, corner=corner, band=band, capb=0, vctrl=v, seed=SEED["vco"]))
        for corner in BOTTOM_CORNERS:
            for v in (ps.VLO, ps.VMID, ps.VHI):
                add("vco:%s:%d:31:%g" % (corner, band, v), J("vco_point", ids, corner=corner, band=band, capb=31, vctrl=v, seed=SEED["vco"]))
    for corner, capb, v in CHIP_ENDS:                                          # band ends in the full chip
        for band in (1, 0):
            add("chipend:%s:%d" % (corner, band), J("top_vco", "V1" if band else "V2", corner=corner, band=band, capb=capb, vtest=v,
                                                     seed=SEED["vco"]))
    for band in (1, 0):                                                        # band ends again, 1.0 us long, where graded
        for corner, capb, v in LONG_ENDS:
            add("vco:%s:%d:%d:%g:long" % (corner, band, capb, v), J("vco_point", ("V1" if band else "V2") + " V6 V7", corner=corner,
                                                                      band=band, capb=capb, vctrl=v, stop=1.0e-6, step=25e-12,
                                                                      seed=SEED["vco"]))
    for key, (band, capb, v) in stress_keys(cfg).items():
        add(key, J("vco_point", "V6 V7 V10", corner=STRESS_CORNER, band=band, capb=capb, vctrl=v, seed=SEED["vco"]))
        jobs[key]["kw"]["stress"] = True
        jobs[key]["ids"].add("V10")
    for band in (1, 0):
        for capb in TUNE_CODES:
            for v in (KLIN_V if capb in KLIN_CODES else (ps.VLO, ps.VHI)):
                ids = "V4 V6 V7" + (" V3" if any(capb in pr for pr in PAIRS) else "") + (" V5" if capb in KLIN_CODES else "")
                add("vco:TT:%d:%d:%g" % (band, capb, v), J("vco_point", ids, corner="TT", band=band, capb=capb, vctrl=v, seed=SEED["vco"]))
    add("push", J("vco_push", "V9", corner="TT", band=f01["band"], capb=f01["capb"], vctrl=ps.VMID, seed=SEED["push"]))
    for corner in ALL:
        for icp in (0, 7, 15):
            ids = "P1 P2" + (" P3" if corner in ("TT", "FAST-HOT") else "") + (" P4 S2 S3 S6 S7" if corner == "TT" else "")
            st = corner == STRESS_CORNER and icp == 15
            add("cps:%s:%d" % (corner, icp), J("cp_static", ids + (" V10" if st else ""), corner=corner, icp=icp, stress=st))
    for icp in p1_codes(cfg):                                               # every other code a point uses, one-hot codes
        add("cps:TT:%d" % icp, J("cp_static", "P1 P2 P4 S2 S3 S6 S7", corner="TT", icp=icp))
    add("cpp", J("cp_phase", "P4", corner="TT"))
    add("cpmc", J("cp_mc", "P5", seed=SEED["mc"], samples=MC_SAMPLES))
    add("cpmc15", J("cp_mc", "P5", icp=15, seed=SEED["mc"], samples=MC_SAMPLES))         # every group of units on
    add("cpcin", J("cp_cin", "C10"))
    add("lzmid", J("loop_z", "L1 T4", cases=[[code, 7, ps.VMID] for code in range(8)]))
    add("lzfh", J("loop_z", "P3", corner="FAST-HOT", cases=[[4, icp, v] for icp in (0, 7, 15) for v in (ps.VLO, ps.VMID, ps.VHI)]))
    for corner in ("TT", "SLOW-HOT"):
        for v0 in (ps.VLO, ps.VHI):
            add("force:%s:%g" % (corner, v0), J("atest_force", "A1" + (" A2 T2" if corner == "TT" else ""), corner=corner, v0=v0))
    add("atest_i", J("atest_current", "A2 T1"))
    for n in N_TT:
        add("clkn:TT:%d" % n, J("clk_run", "C1 C4 C5", corner="TT", fv=1.6e9, n=n, p=8, cm=CM[n], tag="_n", pts=32))
    for n in N_SLOW:
        add("clkn:SLOW-HOT:%d" % n, J("clk_run", "C2 C4 C5", corner="SLOW-HOT", fv=1.68e9, n=n, p=8, cm=CM[n], tag="_n", pts=32))
    for corner in ("TT", "SLOW-HOT"):
        for r, p, duty in RP:
            if corner == "TT" or r in RP_SLOW:
                add("clkrp:%s:%d" % (corner, r), J("clk_run", "C1 C3 C4 C5 C6 C7", corner=corner, fv=1.6e9, n=10, r=r, p=p,
                                                   fref=160e6, duty=duty, nper=3))
    add("clkrp20", J("clk_run", "C1 C3 C4", corner="TT", fv=0.8e9, n=10, r=2, p=1, fref=20e6, nper=1))
    add("clkstress", J("clk_run", "V10", corner=STRESS_CORNER, fv=1.6e9, n=10, tag="_s", stress=True))
    add("gate:1", J("clk_gate", "C8", corner="TT", fv=1.6e9, p=1, shift=GATE_SHIFT))
    add("gate:4", J("clk_gate", "C8", corner="TT", fv=1.6e9, p=4, slots=4, shift=GATE_SHIFT))
    add("byp:160", J("clk_gate", "C9", corner="TT", fv=0.2e9, p=1, byp=True, fref=160e6, slots=4, shift=GATE_SHIFT))
    add("byp:20", J("clk_gate", "C9", corner="TT", fv=0.2e9, p=1, byp=True, fref=20e6, slots=1, shift=GATE_SHIFT, en=False))
    add("cin", J("clk_cin", "C10"))
    add("off:reset", J("top_off", "T3", mode="reset"))
    add("off:shutdown", J("top_off", "T3", mode="shutdown"))
    add("off:bypass", J("top_off", "T3", mode="bypass"))

    # ---- jobs that need the lock voltages
    every = sorted({k for pt in ps.FPOINTS for k in fkeys(cfg, pt)})

    def cases(res, fields):
        got = sorted({tuple(cfg[pt][f] for f in fields) + (vlock(cfg, res, pt),) for pt in ps.FPOINTS if vlock(cfg, res, pt) is not None})
        return dict(cases=[list(c) for c in got]) if got else None

    add("lz", J("loop_z", "L1 S2 S3 S6 S7 T4", deps=every, make=lambda res: cases(res, ("lfr", "icp"))))
    edges = [[band, capb, v] for band in (1, 0) for capb in (0, 31) for v in (ps.VLO, ps.VMID, ps.VHI)]

    def cctrl_cases(res):
        c = cases(res, ("band", "capb"))
        return dict(cases=(c["cases"] if c else []) + [e for e in edges if not c or e not in c["cases"]])

    add("cctrl", J("vco_cctrl", "S2 S3 S4 S5 S6 S7 S8 T4", deps=every, make=cctrl_cases))

    def at_f01(name, **kw):
        def make(res):
            v = vlock(cfg, res, "F01")
            return None if v is None else dict(kw, **{name: v})
        return make

    k01 = fkeys(cfg, "F01")
    for corner, ids in (("TT", "V8 S6 S7 T5"), ("SLOW-HOT", "V8")):             # VCO noise in the full chip at F01's setting
        add("pn:%s" % corner, J("top_noise", ids, deps=k01, make=at_f01("vtest", corner=corner, cfg=f01, f_guess=ps.fvco("F01"),
                                                                       seed=SEED["pn"])))
    for band, capb in tune_settings(cfg):                                     # tuning response of every band / sub-band used
        pt = tune_point(cfg, band, capb)

        def make_tune(res, pt=pt, band=band, capb=capb):
            v = vlock(cfg, res, pt)
            return None if v is None else dict(corner="TT", band=band, capb=capb, vctrl=v, seed=SEED["push"])
        add("tune:%d:%d" % (band, capb), J("vco_tune", "V11 T4", deps=fkeys(cfg, pt) + ["cctrl"], make=make_tune))
    add("cpn", J("cp_noise", "S6 S7 T2", deps=k01, make=at_f01("vc", icp=f01["icp"], seed=SEED["cpn"])))               # 60 periods
    add("cpp:F01", J("cp_phase", "P4", deps=k01, make=at_f01("vc", corner="TT", tag="_f01", icp=f01["icp"], fpfd=ps.FPOINTS["F01"][0] / ps.FPOINTS["F01"][1])))

    def make_f13(res):                                       # the highest FPFD, with ckref / ckfb as narrow as allowed
        v = vlock(cfg, res, "F13")
        return None if v is None else dict(corner="TT", tag="_f13", icp=cfg["F13"]["icp"], vc=v, fpfd=160e6, width=1.0e-9, dts=list(F13_DTS))
    add("cpp:F13", J("cp_phase", "P4", deps=fkeys(cfg, "F13"), make=make_f13))

    def at_point(pt, **kw):                                  # the phase characteristic at every other icp code in use
        def make(res):
            v = vlock(cfg, res, pt)
            return None if v is None else dict(kw, vc=v)
        return make
    for pt in p4_points(cfg):
        add("cpp:%s" % pt, J("cp_phase", "P4", deps=fkeys(cfg, pt),
                             make=at_point(pt, corner="TT", tag="_" + pt.lower(), icp=cfg[pt]["icp"],
                                           fpfd=ps.FPOINTS[pt][0] / ps.FPOINTS[pt][1])))
    add("toprun", J("top_run", "T1 T2 T4 T5", deps=k01, make=at_f01("vtest", cfg=f01, seed=SEED["top"])))
    add("topicp", J("top_icp", "T1", deps=k01, make=at_f01("vtest", cfg=f01)))
    add("vcoref", J("vco_point", "T5", deps=k01, make=at_f01("vctrl", corner="TT", band=f01["band"], capb=f01["capb"], seed=SEED["vco"],
                                                             meter=True)))

    def loop(pt, which=None):
        def make(res):
            m = lock(cfg, res, pt)
            v = vlock(cfg, res, pt)
            cv = case(res.get("cctrl"), (cfg[pt]["band"], cfg[pt]["capb"], v), ("c",)) if v is not None else None
            if cv is None:
                return None
            kw = dict(point=pt, icp=cfg[pt]["icp"], lfr=cfg[pt]["lfr"], par=m["par"], cin=cv["c"])
            if which is not None:
                kw["v_start"] = lock_start(m, which)
            return kw
        return make

    for pt, which in LOCK:
        add("lock:%s:%s" % (pt, which), J("loop_lock", "S4" + (" T2" if pt == "F01" else ""), deps=fkeys(cfg, pt) + ["cctrl"],
                                          make=loop(pt, which)))
    def spur(pt):                                           # the VCO's own current while oscillating loads the node too
        base = loop(pt)
        tkey = "tune:%d:%d" % (cfg[pt]["band"], cfg[pt]["capb"])

        def make(res):
            kw = base(res); iv = rget(res, tkey, "i_vct")
            return None if kw is None or iv is None or iv != iv else dict(kw, leak=ps.LEAK + abs(iv))
        return make

    for pt in SPUR:
        add("spur:%s" % pt, J("loop_spur", "S5 T2", deps=fkeys(cfg, pt) + ["cctrl", "tune:%d:%d" % (cfg[pt]["band"], cfg[pt]["capb"])],
                              make=spur(pt)))
    for pt in GAIN:
        add("gain:%s" % pt, J("loop_gain", "S8" + (" T2" if pt == "F01" else ""), deps=fkeys(cfg, pt) + ["cctrl"], make=loop(pt)))

    def make_twin(res):                                      # the chip's closed-loop part again, with the model VCO
        ch, m, v = rget(res, "toprun"), lock(cfg, res, "F01"), vlock(cfg, res, "F01")
        cv = case(res.get("cctrl"), (f01["band"], f01["capb"], v), ("c",)) if v is not None else None
        if not ch or not m or cv is None or len(ch.get("fb_pre", [])) < 3 or len(ch.get("ref_rise", [])) < 3:
            return None
        return dict(icp=f01["icp"], lfr=f01["lfr"], par=m["par"], cin=cv["c"], vtest=ch["vtest"], vctrl_xt=ch["vctrl_xt"],
                    stop=ch["stop"], end=ch["end"], ref_rise=ch["ref_rise"], ref_fall=ch["ref_fall"], fb_pre=ch["fb_pre"], grid0=ch["grid0"])
    add("twin", J("loop_twin", "T1 T2", deps=k01 + ["toprun", "cctrl"], make=make_twin))

    def make_step(res):                                      # top_run again, the reference placed against ckfb
        ch, v = rget(res, "toprun"), vlock(cfg, res, "F01")
        if not ch or v is None or len(ch.get("fb_pre", [])) < 3 or not [x for x in ch.get("ref_rise", []) if x < ch["stop"]]:
            return None
        return dict(cfg=f01, vtest=v, seed=SEED["top"], fb_pre=ch["fb_pre"], ref_rise=ch["ref_rise"])
    add("topstep", J("top_step", "T1 T2", deps=k01 + ["toprun"], make=make_step))

    def make_twin2(res):
        kw = make_twin(dict(res, toprun=res.get("topstep")))
        return None if kw is None else dict(kw, tag="_step")
    add("twin2", J("loop_twin", "T1 T2", deps=k01 + ["topstep", "cctrl"], make=make_twin2))
    return jobs


def cost(job):
    func, kw = job["func"], job["kw"]
    if func == "clk_run":
        return COST[func] * max(1.0, kw.get("n", 10) / 60.0)
    if func == "vco_point":                                        # longer runs and other steps scale the cost
        return COST[func] * kw.get("stop", 150e-9) / 150e-9 * 15e-12 / kw.get("step", 15e-12)
    return COST.get(func, 10)


def _call(key, design, work, func, kw):
    t0 = time.time()
    return key, ps.run_job(func, design, work, kw), time.time() - t0


def run_plan(design, work, cfg, nproc, only=None, log=None):
    """Run the jobs of the plan (those the checks `only` use, with what they depend on). A job starts when the
    jobs it depends on are done; jobs that others wait for go first, then the longest. Every job is its own
    process (pll_signoff.run_job)."""
    jobs = plan(cfg)
    want = {k for k, j in jobs.items() if only is None or j["ids"] & only}
    todo = list(want)
    while todo:
        for dep in jobs[todo.pop()]["deps"]:
            if dep not in want:
                want.add(dep); todo.append(dep)
    waited = {dep for k in want for dep in jobs[k]["deps"]}
    res, flying, times = {}, {}, {}
    pending = set(want)
    with ThreadPoolExecutor(nproc) as pool:
        while pending or flying:
            ready = sorted((k for k in pending if all(dep in res for dep in jobs[k]["deps"])),
                           key=lambda k: (k not in waited, -cost(jobs[k]), k))
            for k in ready:
                if len(flying) >= nproc:
                    break
                pending.discard(k)
                kw = jobs[k]["kw"] if jobs[k]["make"] is None else jobs[k]["make"](res)
                if kw is None:
                    res[k] = dict(error="not run: a measurement it needs is missing"); times[k] = 0.0
                    continue
                flying[k] = pool.submit(_call, k, design, work, jobs[k]["func"], kw)
            for k in [k for k, a in flying.items() if a.done()]:
                key, out, el = flying.pop(k).result()
                res[key] = out; times[key] = round(el, 1)
                if log:
                    bad = isinstance(out, dict) and "error" in out
                    log("%-30s %7.1f s%s" % (key, el, "  ERROR " + out["error"][-200:].replace("\n", " | ") if bad else ""))
            time.sleep(0.1)
    return res, times


# ----------------------------------------------------------------------------- judging
def good(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf")


def evaluate(cfg, res, only=None):
    """Return the list of checks: {"id", "what", "value", "limit", "ok"}."""
    checks = []
    L = LIM

    def add(cid, what, value, limit, ok):
        if only is None or cid in only:
            checks.append(dict(id=cid, what=what, value=value, limit=limit, ok=bool(ok)))

    def get(key, field=None):
        return rget(res, key, field)

    rnd = lambda x, n: None if not good(x) else round(x, n)

    # ---- VCO
    for cid, band, top, bot in (("V1", 1, L["hb_top"], L["hb_bot"]), ("V2", 0, L["lb_top"], L["lb_bot"])):
        vals, ok = {}, True
        for corner in ALL:
            ft = get("vco:%s:%d:0:%g" % (corner, band, ps.VHI), "f") if corner in TOP_CORNERS else None
            fb = get("vco:%s:%d:31:%g" % (corner, band, ps.VLO), "f") if corner in BOTTOM_CORNERS else None
            vals[corner] = [rnd(ft / 1e9 if good(ft) else None, 4), rnd(fb / 1e9 if good(fb) else None, 4)]
            if corner in TOP_CORNERS:
                ok = ok and good(ft) and ft >= top
            if corner in BOTTOM_CORNERS:
                ok = ok and good(fb) and 0 < fb <= bot
        drifts = {}
        for corner, capb, v in LONG_ENDS:                                    # 1.0 us runs: late against early window
            r_ = get("vco:%s:%d:%d:%g:long" % (corner, band, capb, v))
            d_ = r_["f"] / r_["f_early"] - 1 if r_ and good(r_.get("f")) and good(r_.get("f_early")) and r_["f_early"] > 0 else None
            drifts["%s:capb %d" % (corner, capb)] = [rnd(100 * d_, 3) if d_ is not None else None, rnd(r_["f"] / 1e9 if r_ and good(r_.get("f")) else None, 4)]
            ok = ok and d_ is not None and abs(d_) <= L["cov_drift"] and (r_["f"] >= top if capb == 0 else 0 < r_["f"] <= bot)
        vals["1.0 us runs: drift % (last 30 ns against 120-150 ns), late f (GHz)"] = drifts
        shape = {}
        for corner in ALL:                                                    # capb 0 and 31 at 0.8, 1.65, 2.5 V
            for capb in [c_ for c_, cs in ((0, TOP_CORNERS), (31, BOTTOM_CORNERS)) if corner in cs]:
                fs = [get("vco:%s:%d:%d:%g" % (corner, band, capb, v), "f") for v in (ps.VLO, ps.VMID, ps.VHI)]
                ftt = [get("vco:TT:%d:%d:%g" % (band, capb, v), "f") for v in (ps.VLO, ps.VHI)]
                if not all(good(x) and x > 0 for x in fs + ftt) or fs[2] <= fs[0]:
                    shape["%s:%d" % (corner, capb)] = None; ok = False; continue
                k = (fs[2] - fs[0]) / (ps.VHI - ps.VLO); ktt = (ftt[1] - ftt[0]) / (ps.VHI - ps.VLO)
                mid = (fs[1] - 0.5 * (fs[0] + fs[2])) / (fs[2] - fs[0])
                shape["%s:%d" % (corner, capb)] = [round(k / 1e6, 2), round(mid, 3)]
                ok = ok and fs[0] < fs[1] < fs[2] and abs(mid) <= L["cov_mid"] and k <= min(L["kvco"][1], L["cov_k"] * ktt)
        vals["capb 0 / 31 per corner: slope 0.8-2.5 V (MHz/V), mid-point deviation"] = shape
        chip = {}
        for corner, capb, v in CHIP_ENDS:                                    # the same band ends in the full chip
            fc = get("chipend:%s:%d" % (corner, band), "f"); ac = get("chipend:%s:%d" % (corner, band), "amp_diff")
            chip["%s:capb %d" % (corner, capb)] = [rnd(fc / 1e9 if good(fc) else None, 4), rnd(ac, 3)]
            ok = (ok and good(fc) and fc > 0 and (fc >= top if capb == 0 else fc <= bot)
                  and good(ac) and ac >= 2 * L["amp"])                       # it must oscillate there
        vals["full chip, external tuning (GHz, differential amplitude V)"] = chip
        add(cid, "%s band: f(capb 0, 2.5 V) at TT and the slow corners, f(capb 31, 0.8 V) at TT and the fast corners (GHz); the "
            "same settings over 1.0 us runs (drift of the last 30 ns against 120 to 150 ns, and the last 30 ns against the band limit); "
            "the tuning of those settings through 0.8, 1.65 and 2.5 V; the full chip at f(capb 0, 2.5 V) at SLOW-HOT and f(capb 31, "
            "0.8 V) at FAST-COLD"
            % ("high" if band else "low"), vals,
            ">= %.2f and <= %.2f; drift within %.1f %%; rising, mid-point within %.0f %% of the span from the straight line, "
            "slope <= %.0f MHz/V and <= %.1f x the TT slope; chip as the band limits with a differential amplitude >= %.2f V"
            % (top / 1e9, bot / 1e9, 100 * L["cov_drift"], 100 * L["cov_mid"], L["kvco"][1] / 1e6, L["cov_k"], 2 * L["amp"]), ok)

    def fget(band, capb, v):
        x = get("vco:TT:%d:%d:%g" % (band, capb, v), "f")
        return x if good(x) and x > 0 else None

    ends = {(band, capb): (fget(band, capb, ps.VLO), fget(band, capb, ps.VHI)) for band in (1, 0) for capb in TUNE_CODES}
    ov, ok = {}, True
    for band in (1, 0):
        for c1, c2 in PAIRS:
            a, b = ends[(band, c1)], ends[(band, c2)]
            if None in a or None in b:
                ov["%d:%d,%d" % (band, c1, c2)] = None; ok = False; continue
            l1, u1, l2, u2 = min(a), max(a), min(b), max(b)
            d = abs(0.5 * (l1 + u1) - 0.5 * (l2 + u2))
            o = (min(u1, u2) - max(l1, l2)) / d if d > 0 else 0.0
            ov["%d:%d,%d" % (band, c1, c2)] = round(o, 3)
            ok = ok and o >= L["overlap"] and a[0] > b[0] and a[1] > b[1]
    add("V3", "sub-band overlap O/D (band:codes)", ov, ">= %.2f, frequency falls with capb" % L["overlap"], ok)
    kv, ok = {}, True
    for (band, capb), (flo, fhi) in ends.items():
        k = None if flo is None or fhi is None else (fhi - flo) / (ps.VHI - ps.VLO)
        kv["%d:%d" % (band, capb)] = None if k is None else round(k / 1e6, 2)
        ok = ok and k is not None and L["kvco"][0] <= k <= L["kvco"][1]
    add("V4", "KVCO (MHz/V, band:capb)", kv, "%g to %g" % (L["kvco"][0] / 1e6, L["kvco"][1] / 1e6), ok)
    kl, ok = {}, True
    for band in (1, 0):
        for capb in KLIN_CODES:
            fs = [fget(band, capb, v) for v in KLIN_V]
            if None in fs or fs[-1] == fs[0]:
                kl["%d:%d" % (band, capb)] = None; ok = False; continue
            line = [fs[0] + (fs[-1] - fs[0]) * (v - KLIN_V[0]) / (KLIN_V[-1] - KLIN_V[0]) for v in KLIN_V]
            k = max(abs(f - g) for f, g in zip(fs, line)) / abs(fs[-1] - fs[0])
            kl["%d:%d" % (band, capb)] = round(k, 4); ok = ok and k <= L["klin"]
    add("V5", "KLIN (band:capb)", kl, "<= %.2f" % L["klin"], ok)
    runs = [v for k, v in res.items() if k.startswith("vco:") or k == "vcoref"]
    fine = bool(runs) and all(isinstance(v, dict) and "error" not in v for v in runs)
    amps = [v.get("amp_se") for v in runs if isinstance(v, dict) and "error" not in v]
    tst = [v.get("tstart") for v in runs if isinstance(v, dict) and "error" not in v]
    ga = [a for a in amps if good(a)]
    add("V6", "smallest single-ended output amplitude over all VCO runs (V)", rnd(min(ga), 3) if ga else None,
        ">= %.2f" % L["amp"], fine and len(ga) == len(amps) and min(ga) >= L["amp"])
    nostart = sum(1 for x in tst if not good(x))
    add("V7", "longest start-up time over all VCO runs (ns)",
        None if not tst else (rnd(max(tst) * 1e9, 1) if not nostart else "%d run(s) never above 0.36 V" % nostart),
        "<= %.0f" % (L["tstart"] * 1e9), fine and bool(tst) and not nostart and max(tst) <= L["tstart"])
    ptt, psh = get("pn:TT"), get("pn:SLOW-HOT")
    lt = ptt["L1M"] if ptt and ptt.get("f0", 0) > 0 else None
    lh = psh["L1M"] if psh and psh.get("f0", 0) > 0 else None
    dr = [x.get("drift") if x else None for x in (ptt, psh)]
    add("V8", "VCO white-FM phase noise referred to 1 MHz in the full chip (top_noise) at the F01 setting and lock voltage (dBc/Hz, "
        "TT / SLOW-HOT); frequency drift over the run (%)",
        [rnd(lt, 2), rnd(lh, 2)] + [rnd(100 * x, 3) if good(x) else None for x in dr],
        "<= %.0f / <= %.0f; drift within %.1f %%" % (L["pn_tt"], L["pn_sh"], 100 * L["drift"]),
        good(lt) and good(lh) and lt <= L["pn_tt"] and lh <= L["pn_sh"] and all(good(x) and abs(x) <= L["drift"] for x in dr))
    f01 = cfg["F01"]
    fl, fh = get(fkey(f01, ps.VLO), "f"), get(fkey(f01, ps.VHI), "f")
    push = get("push"); psrr = None
    if push and good(fl) and good(fh) and fl > 0 and fh > 0 and fh != fl:
        kv01 = abs(fh - fl) / (ps.VHI - ps.VLO)
        psrr = [20 * math.log10(0.1 * kv01 / max(push[k], 1e-3)) if good(push.get(k)) else None for k in ("df_a", "df_d")]
    add("V9", "VCO supply rejection for ripple on VDDA / on VDDD (dB)", None if psrr is None else [rnd(x, 1) for x in psrr],
        ">= %.0f" % L["psrr"], psrr is not None and all(good(x) and x >= L["psrr"] for x in psrr))
    st = [get(k) for k in stress_keys(cfg)] + [get("cps:%s:15" % STRESS_CORNER), get("clkstress")]
    done = [r for r in st if r and good(r.get("stress"))]                    # a run that failed fails the check
    okst = len(done) == len(st)
    worst = max(done, key=lambda r: r["stress"]) if done else None
    add("V10", "largest device voltage in the stress runs (vco, pfd_cp, clock_path) at %s (V); runs that failed" % STRESS_CORNER,
        None if not worst else ["%.3f at %s" % (worst["stress"], worst["stress_at"]), len(st) - len(done)], "<= %.2f; none" % L["stress"],
        okst and worst["stress"] <= L["stress"])
    vt, okt = {}, True
    for band, capb in tune_settings(cfg):
        pt = tune_point(cfg, band, capb); m = lock(cfg, res, pt); tr = get("tune:%d:%d" % (band, capb))
        if not m or m["vlock"] != m["vlock"] or not tr or not good(tr.get("ktune")) or not good(tr.get("lag")):
            vt["%d:%d" % (band, capb)] = None; okt = False; continue
        f0, k1, k2 = m["par"]
        ks = k1 + 2 * k2 * (ps.vkey(m["vlock"]) - ps.VMID)                   # the KVCO the loop model uses there
        ratio = tr["ktune"] / ks if ks > 0 else 0.0
        cdc = case(res.get("cctrl"), (band, capb, ps.vkey(m["vlock"])), ("c",))
        co, go = tr.get("c_osc"), tr.get("g_osc")
        if cdc is None or not good(co) or not good(go):
            vt["%d:%d" % (band, capb)] = None; okt = False; continue
        vt["%d:%d" % (band, capb)] = [round(ratio, 3), round(tr["lag"], 1), round(co * 1e12, 3), round(cdc["c"] * 1e12, 3), round(go * 1e6, 2)]
        okt = (okt and L["ktune"][0] <= ratio <= L["ktune"][1] and abs(tr["lag"]) <= L["tune_lag"]
               and abs(co - cdc["c"]) <= max(L["osc_dc"][0], L["osc_dc"][1] * cdc["c"]) and abs(go) <= L["osc_g"])
    add("V11", "VCO tuning response at 2 MHz for every band / sub-band the frequency points use, at the lock voltage: gain relative "
        "to the KVCO of the loop model there (slope of the parabola), lag (degrees); capacitance at vctrl while oscillating and at rest "
        "(pF), conductance at vctrl while oscillating (uS) (band:capb)", vt,
        "%.1f to %.1f; lag within %.0f degrees; capacitances within %.2f pF or %.0f %%; conductance within %.0f uS"
        % (L["ktune"] + (L["tune_lag"], L["osc_dc"][0] * 1e12, L["osc_dc"][1] * 100, L["osc_g"] * 1e6)), okt)

    # ---- clock path
    def exact(counts, want, least=2):              # the first period after reset may still carry settling: 0.25
        return bool(counts) and len(counts) >= least and all(abs(c - want) < (0.25 if k == 0 else 0.05) for k, c in enumerate(counts))

    c1 = {n: get("clkn:TT:%d" % n) for n in N_TT}
    rpn = {"%s:R%d:P%d" % (c, r, p): get("clkrp:%s:%d" % (c, r)) for c in ("TT", "SLOW-HOT") for r, p, _ in RP if c == "TT" or r in RP_SLOW}
    rpn["TT:R2:P1@20MHz"] = get("clkrp20")
    v1 = {n: (None if not r else [round(x, 2) for x in r["n_counts"][:3]]) for n, r in c1.items()}
    v1.update({"N=10 " + k: (None if not r else [round(x, 2) for x in r["n_counts"][:3]]) for k, r in rpn.items()})
    add("C1", "feedback ratio at 1.6 GHz, TT (N: periods counted); N = 10 also in the runs of C3 and C5 (R = 1 to 4, P = 1 to 8)", v1, "exact",
        all(r and exact(r["n_counts"], n) and exact(r["mon_fb_counts"], n, least=1) for n, r in c1.items())
        and all(r and exact(r["n_counts"], 10, least=1) and exact(r["mon_fb_counts"], 10, least=1) for r in rpn.values()))
    c2 = {n: get("clkn:SLOW-HOT:%d" % n) for n in N_SLOW}
    add("C2", "feedback ratio at 1.68 GHz, SLOW-HOT",
        {n: (None if not r else [round(x, 2) for x in r["n_counts"][:3]]) for n, r in c2.items()}, "exact",
        all(r and exact(r["n_counts"], n) for n, r in c2.items()))
    rp = {(c, r): get("clkrp:%s:%d" % (c, r)) for c in ("TT", "SLOW-HOT") for r, _, _ in RP if c == "TT" or r in RP_SLOW}
    r20 = get("clkrp20")
    add("C3", "reference ratio R (corner:R), 160 MHz; R = 2 at 20 MHz",
        dict({"%s:%d" % k: (None if not r else [round(x, 2) for x in r["r_counts"][:3]]) for k, r in rp.items()},
             **{"TT:2@20MHz": None if not r20 else [round(x, 2) for x in r20["r_counts"][:3]]}), "exact",
        all(r and exact(r["r_counts"], k[1]) and exact(r["mon_ref_counts"], k[1]) for k, r in rp.items())
        and bool(r20) and exact(r20["r_counts"], 2, least=1) and exact(r20["mon_ref_counts"], 2, least=1))
    allclk = list(c1.values()) + list(c2.values()) + list(rp.values()) + [r20]
    widths = [x for r in allclk if r for x in (r["fb_hi"], r["fb_lo"], r["ref_hi"], r["ref_lo"])]
    gw = [x for x in widths if good(x)]
    add("C4", "shortest ckref / ckfb high or low time (ns); widths that cannot be measured (no complete pulse)",
        [rnd(min(gw) * 1e9, 3) if gw else None, len(widths) - len(gw)],
        ">= %.1f; none" % (L["hilo"] * 1e9), all(allclk) and bool(widths) and len(gw) == len(widths) and min(gw) >= L["hilo"])
    pv, duties, edges = {}, {}, []
    ok5 = ok6 = ok7 = True
    pof = dict((a, b) for a, b, _ in RP)
    for (c, r), rr in rp.items():
        p = pof[r]; tag = "%s:%d" % (c, p)
        if not rr:
            ok5 = ok6 = ok7 = False; pv[tag] = duties[tag] = None; continue
        pv[tag] = [round(x, 2) for x in rr["p_counts"][:3]]
        ok5 = ok5 and exact(rr["p_counts"], p) and good(rr.get("same_level")) and rr["same_level"] <= L["same"]
        lo, hi = L["duty1"] if p == 1 else L["duty"]
        dp, dn = rr.get("duty_p"), rr.get("duty_n")
        duties[tag] = [rnd(dp, 3), rnd(dn, 3)]
        ok6 = ok6 and good(dp) and good(dn) and lo <= dp <= hi and lo <= dn <= hi
        e = [rr["tr_p"], rr["tf_p"], rr["tr_n"], rr["tf_n"]]
        edges += e; ok7 = ok7 and all(good(x) for x in e) and max(e) <= L["edge"]
    other = dict({"TT:R2:P1@20MHz": (r20, 1)}, **{"TT:N%d:P8" % n: (r_, 8) for n, r_ in c1.items()},
                 **{"SLOW-HOT:N%d:P8" % n: (r_, 8) for n, r_ in c2.items()})
    bad1 = [k for k, (r_, p_) in other.items() if not (r_ and exact(r_["p_counts"], p_))]
    ok5 = ok5 and not bad1
    pv["P in every other clock_path run (clkrp20: 1, C1 and C2: 8): not exact"] = bad1
    add("C5", "output ratio P (corner:P, in runs whose R and P codes differ); P in every other clock_path run; outputs complementary",
        pv, "exact; same level <= 20 % of the time", ok5)
    add("C6", "output duty cycle FOUTP, FOUTN (corner:P)", duties, "45-55 %", ok6)
    add("C7", "longest output 20-80 % edge (ps)", rnd(max(edges) * 1e12, 1) if edges and all(good(x) for x in edges) else None,
        "<= %.0f" % (L["edge"] * 1e12), ok7)

    def gate_ok(r):
        ks = ("foutp_min_hi", "foutp_min_lo", "foutn_min_hi", "foutn_min_lo")
        return (bool(r) and min(r.get("foutp_pulses_min", 0), r.get("foutn_pulses_min", 0)) >= L["gate_pulses"] and all(good(r[k]) for k in ks)
                and all(good(r.get(k)) and r[k] <= L["gate_period"] for k in ("foutp_period_err", "foutn_period_err"))
                and min(r[k] for k in ks) >= L["runt"] and max(r["foutp_off_max"], r["foutn_off_max"]) <= L["off_level"] * 3.3
                and good(r.get("same_on")) and r["same_on"] <= L["same"])

    g = [get("gate:1"), get("gate:4")]
    mins = [r[k] for r in g if r for k in ("foutp_min_hi", "foutp_min_lo", "foutn_min_hi", "foutn_min_lo")]
    want = {"pfd_fb_o": 10, "ckfb": 10, "pfd_ref_o": 1, "ckref": 1}                  # N = 10, R = 1 in the gating runs
    mon = all(r and all(r.get(k + "_edges", 0) >= r.get(k + "_expected", 1e9) - 2 and exact(r.get(k + "_counts"), w_)
                        for k, w_ in want.items()) for r in g)
    perr = lambda rs: rnd(max(r[k] for r in rs for k in ("foutp_period_err", "foutn_period_err")), 4) \
        if all(good(r.get(k)) for r in rs for k in ("foutp_period_err", "foutn_period_err")) else None
    add("C8", "output gating: shortest pulse / nominal half period; fewest complete pulses in an on-interval; largest period error; "
        "edges seen / expected of pfd_fb_o, pfd_ref_o, ckfb, ckref",
        None if not all(g) else [rnd(min(mins), 3) if all(good(x) for x in mins) else None]
        + [min(r.get("foutp_pulses_min", 0), r.get("foutn_pulses_min", 0)) for r in g] + [perr(g)]
        + ["%d/%.0f" % (r.get(k + "_edges", 0), r.get(k + "_expected", 0)) for r in g for k in ("pfd_fb_o", "pfd_ref_o", "ckfb", "ckref")],
        ">= %.1f; >= %d; <= %.0f %%; outputs complementary, low when gated; monitors, ckfb and ckref keep running, every period exact"
        % (L["runt"], L["gate_pulses"], 100 * L["gate_period"]),
        gate_ok(g[0]) and gate_ok(g[1]) and mon)
    b = [get("byp:160"), get("byp:20")]
    add("C9", "bypass at 160 and 20 MHz (VCO inputs held, pll_en low in one run): fewest complete pulses in an on-interval, shortest pulse / "
        "half period, largest deviation of the output period from 1 / FREF",
        None if not all(b) else [min(r.get("foutp_pulses_min", 0), r.get("foutn_pulses_min", 0)) for r in b]
        + [rnd(min(r[k] for r in b for k in ("foutp_min_hi", "foutp_min_lo", "foutn_min_hi", "foutn_min_lo")), 3), perr(b)],
        "FOUT = FREF: >= %d pulses, no runt pulse, period within %.0f %%, complementary, low when gated"
        % (L["gate_pulses"], 100 * L["gate_period"]), gate_ok(b[0]) and gate_ok(b[1]))
    cin, pin = get("cin"), get("cpcin")
    okc = (bool(cin) and good(cin["c"]) and good(cin["g"]) and abs(cin["c"]) <= L["cin"] and abs(cin["g"]) <= L["gin"]
           and bool(pin) and all(good(x) for x in pin["c"] + pin["g"]) and max(abs(x) for x in pin["c"]) <= L["pfd_cin"]
           and max(abs(x) for x in pin["g"]) <= L["pfd_gin"])
    add("C10", "loads between blocks: clock path at vcop (fF, uS); pfd_cp at ckref and ckfb (fF, uS)",
        dict(vcop=None if not cin else [rnd(cin["c"] * 1e15, 1), rnd(cin["g"] * 1e6, 1)],
             ckref_ckfb=None if not pin else [[rnd(x * 1e15, 2) for x in pin["c"]], [rnd(x * 1e6, 3) for x in pin["g"]]]),
        "magnitudes: vcop <= %.0f fF and <= %.0f uS; ckref, ckfb <= %.0f fF and <= %.0f uS"
        % (L["cin"] * 1e15, L["gin"] * 1e6, L["pfd_cin"] * 1e15, L["pfd_gin"] * 1e6), okc)

    # ---- PFD / charge pump
    err, mm, lk = {}, {}, []
    ok1 = ok2 = True
    extra = p1_codes(cfg)
    for corner in ALL:
        for icp in (0, 7, 15) + (tuple(extra) if corner == "TT" else ()):
            r = get("cps:%s:%d" % (corner, icp)); tag = "%s:%d" % (corner, icp)
            if not r:
                ok1 = ok2 = False; err[tag] = mm[tag] = None; continue
            nom = 20e-6 * (icp + 1)
            e = [x / nom - 1 for x in r["up"] + r["dn"]]
            m = [abs(u - d) / (0.5 * (u + d)) if (u + d) > 0 else 9.9 for u, d in zip(r["up"], r["dn"])]
            err[tag] = [round(min(e), 4), round(max(e), 4)]; mm[tag] = round(max(m), 4)
            ok1 = ok1 and max(abs(x) for x in e) <= L["icp_tol"]; ok2 = ok2 and max(m) <= L["mism"]
            if corner in ("TT", "FAST-HOT") and icp in (0, 7, 15):
                lk += r["leak"]
    add("P1", "I_UP, I_DN relative error (corner:icp, min / max over VCTRL; at TT also every icp the frequency points use)", err,
        "within +-%.0f %%" % (L["icp_tol"] * 100), ok1)
    add("P2", "mismatch (corner:icp, worst over VCTRL)", mm, "<= %.1f %%" % (L["mism"] * 100), ok2)
    lzh = get("lzfh")
    lkn = [abs(x) for x in lzh.get("i_dc", [])] if lzh else []
    add("P3", "charge pump high-Z current in mid-point mode (nA, worst of TT and FAST-HOT); DC current of the loop node in "
        "closed-loop mode with the PFD idle at FAST-HOT (loop_z, icp 0 / 7 / 15 at 0.8 / 1.65 / 2.5 V)",
        [rnd(max(lk) * 1e9, 3) if lk else None, rnd(max(lkn) * 1e9, 3) if lkn and all(good(x) for x in lkn) else None],
        "<= %.0f each" % (L["leak"] * 1e9), len(lk) == 18 and max(lk) <= L["leak"]
        and len(lkn) == 9 and all(good(x) for x in lkn) and max(lkn) <= L["leak"])
    r3 = [get("cps:TT:%d" % i) for i in (0, 7, 15)]
    icp3 = [0.5 * (x["up"][1] + x["dn"][1]) for x in r3] if all(r3) else None
    okp, val4 = icp3 is not None and all(x > 0 for x in icp3), {}
    for tag, key, code, dts in ((("icp 7, 1.65 V", "cpp", 7, ps.CP_DTS), ("F01 setting", "cpp:F01", cfg["F01"]["icp"], ps.CP_DTS),
                                 ("F13 setting, 160 MHz, 1 ns pulses", "cpp:F13", cfg["F13"]["icp"], F13_DTS))
                                + tuple(("%s setting" % pt, "cpp:%s" % pt, cfg[pt]["icp"], ps.CP_DTS) for pt in p4_points(cfg))):
        q = get(key, "q")
        if not q or icp3 is None or any(not good(q.get("%g" % dt)) for dt in dts):
            okp = False; val4[tag] = None; continue
        pa, pb = ["%g" % x for x in sorted(x for x in dts if x > 0)[-2:]]
        na, nb = ["%g" % -x for x in sorted(x for x in dts if x > 0)[-2:]]
        own = get("cps:TT:%d" % code)
        im = 0.5 * (own["up"][1] + own["dn"][1]) if own else ps.icp_of(code, icp3)
        if not (good(im) and im > 0):
            okp = False; val4[tag] = None; continue
        gain = (q["1e-10"] - q["-1e-10"]) / 200e-12 / im
        fine = (q["2e-11"] - q["-2e-11"]) / 40e-12 / im
        off = -q["0"] / im
        val4[tag] = dict(gain=round(gain, 3), gain_20ps=round(fine, 3), offset_ps=round(off * 1e12, 1),
                         q_fC={k: round(v * 1e15, 2) for k, v in q.items()})
        okp = (okp and q[pa] > 0 > q[na] and q[pb] > q[pa] and q[nb] < q[na]
               and L["gain"][0] <= gain <= L["gain"][1] and L["gain"][0] <= fine <= L["gain"][1] and abs(off) <= L["offset"])
    add("P4", "phase characteristic at TT: icp 7 at 1.65 V, the F01 and F13 settings, and the first point of every other icp code "
        "in use", val4, "polarity; gain over +-100 ps and over +-20 ps 0.75-1.25; |offset| <= 100 ps", okp)
    v5 = {}
    for code, key in ((7, "cpmc"), (15, "cpmc15")):
        ms = get(key, "mism")
        v5[code] = float(np.mean(ms) + 3 * np.std(ms)) if ms and len(ms) == MC_SAMPLES and all(good(x) for x in ms) else None
    add("P5", "mismatch with device mismatch on, mean + 3 sigma over all %d samples, at icp 7 and icp 15" % MC_SAMPLES,
        {"icp %d" % c: rnd(x, 4) for c, x in v5.items()}, "<= %.1f %% each" % (L["mc"] * 100),
        all(x is not None and x <= L["mc"] for x in v5.values()))

    # ---- loop filter, analog test
    lf, lz = get("lzmid"), get("lz")
    v = [round(x / lf["r"][4], 4) for x in lf["r"]] if lf and len(lf["r"]) == 8 and all(good(x) and x > 0 for x in lf["r"]) else None
    plf = [x for r_ in (lf, lz) if r_ for x in r_.get("p_lf", [None])]
    pmax = max(abs(x) for x in plf) if plf and all(good(x) for x in plf) and lf and lz else None
    add("L1", "loop-filter resistor ratio R(lfr)/R(4) for lfr = 0 to 7; largest power loop_filter takes from its supply and lfr pins "
        "over the loop_z cases (uW)", [v, rnd(pmax * 1e6, 4) if pmax is not None else None],
        "0.7 + 0.075 lfr within +-3 %%; <= %g (a passive filter)" % (L["lf_power"] * 1e6),
        v is not None and all(abs(x / (0.7 + 0.075 * k) - 1) <= L["rratio"] for k, x in enumerate(v))
        and pmax is not None and pmax <= L["lf_power"])
    fr = {(c, v0): get("force:%s:%g" % (c, v0)) for c in ("TT", "SLOW-HOT") for v0 in (ps.VLO, ps.VHI)}
    fe = lambda r: r["v_force_mean"] / (r["vdd"] / 2) - 1
    fp = lambda r: r["v_force_pp"] / (r["vdd"] / 2)
    add("A1", "mid-point force with ckref and ckfb running (corner:start voltage): mean error of VCTRL from VDDA/2 and its "
        "peak-to-peak variation relative to VDDA/2, 4.5 to 5 us after the mode is entered",
        {"%s:%g" % k: (None if not r or "v_force_mean" not in r else [round(fe(r), 4), round(fp(r), 4)]) for k, r in fr.items()},
        "within +-%.1f %%; <= %.1f %%" % (L["force"] * 100, L["force_pp"] * 100),
        all(r and "v_force_mean" in r and abs(fe(r)) <= L["force"] and fp(r) <= L["force_pp"] for r in fr.values()))
    tt = [fr[("TT", ps.VLO)], fr[("TT", ps.VHI)]]; ia = get("atest_i", "i"); io = get("atest_i", "i_off"); im = get("atest_i", "i_mon")
    oka, val = all(tt) and good(ia) and good(io) and good(im), None
    if oka:
        e_ext = [max(abs(r["v_ext_mean"] - v0), r["v_ext_pp"]) for r, v0 in zip(tt, (ps.VLO, ps.VHI))]
        e_at = [r["atest_ext"] / r["v_ext"] - 1 if r["v_ext"] > 0 else 9.9 for r in tt]
        val = dict(vctrl_error_mV=[round(x * 1e3, 2) for x in e_ext], atest_error=[round(x, 4) for x in e_at], atest_uA=round(ia * 1e6, 2),
                   icp_mon_uA=round(im * 1e6, 2), atest_off_uA=round(io * 1e6, 4))
        oka = (max(abs(x) for x in e_ext) <= L["ext"] and max(abs(x) for x in e_at) <= L["atest_v"]
               and L["atest_i"][0] <= ia <= L["atest_i"][1] and L["atest_i"][0] <= im <= L["atest_i"][1]
               and abs(ia / im - 1) <= L["mon_ratio"] and abs(io) <= L["atest_off"])
    add("A2", "external tuning and test multiplexer (atest current with atsel = 10, and the icp_mon current pfd_cp sends into "
        "analog_test)", val, "10 mV; 3 %; both 20 uA +-15 %, equal within 5 %; off: 1 uA", oka)

    # ---- system
    vl, bw, pm, models = {}, {}, {}, {}
    ok1 = ok2 = ok3 = True
    for pt in ps.FPOINTS:
        m = point(cfg, res, pt)
        if not m:
            vl[pt] = bw[pt] = pm[pt] = None; ok1 = ok2 = ok3 = False; continue
        vl[pt] = rnd(m["vlock"], 3); bw[pt] = rnd(m["bw"] / 1e6, 3) if good(m["bw"]) else None; pm[pt] = rnd(m["pm"], 1)
        models[pt] = m
        ok1 = ok1 and good(m["vlock"]) and L["vlock"][0] <= m["vlock"] <= L["vlock"][1]
        ok2 = ok2 and good(m["bw"]) and L["bw"][0] <= m["bw"] <= L["bw"][1]
        ok3 = ok3 and good(m["pm"]) and m["pm"] >= L["pm"]
    add("S1", "lock voltage (V)", vl, "%.1f to %.1f" % L["vlock"], ok1)
    add("S2", "loop bandwidth (MHz)", bw, "0.4 to 1.6", ok2)
    add("S3", "phase margin (degrees)", pm, ">= %.0f" % L["pm"], ok3)
    lk = {"%s:%s" % k: get("lock:%s:%s" % k) for k in LOCK}
    add("S4", "lock time (us; point:start)", {k: (None if not r else round(r["tlock"] * 1e6, 2)) for k, r in lk.items()},
        "<= %.0f" % (L["tlock"] * 1e6), all(r and r["locked"] and r["tlock"] <= L["tlock"] for r in lk.values()))
    sp = {pt: get("spur:%s" % pt) for pt in SPUR}
    add("S5", "reference spur in lock (dBc)", {k: (None if not r else round(r["spur"], 1)) for k, r in sp.items()},
        "<= %.0f, frequency within %.0f ppm at the end" % (L["spur"], L["spur_ferr"] * 1e6),
        all(r and good(r.get("spur")) and r["spur"] <= L["spur"] and abs(r["ferr_end"]) <= L["spur_ferr"] for r in sp.values()))
    m = models.get("F01"); sq = get("cpn", "sigma_q")
    pn, jit = None, None
    if m and good(m["bw"]) and good(lt) and lt < 0 and good(sq) and m["kvco"] > 0 and all(good(m[k]) for k in ("R", "C1", "C2")):
        pn, jit = ps.system_noise(m, ps.fvco("F01"), lt, sq)
    add("S6", "closed-loop phase noise at F01 (dBc/Hz at 100 kHz / 1 MHz / 10 MHz)", None if pn is None else [round(x, 1) for x in pn],
        "<= %.0f / %.0f / %.0f" % L["pn"], pn is not None and all(a <= b for a, b in zip(pn, L["pn"])))
    add("S7", "RMS jitter at F01, 10 kHz to 30 MHz (fs)", rnd(jit * 1e15, 1) if jit is not None else None,
        "<= %.0f" % (L["jitter"] * 1e15), jit is not None and jit <= L["jitter"])
    v8, ok8 = {}, True
    for pt in GAIN:
        g = get("gain:%s" % pt)
        if not g or not good(g.get("bw")) or not good(g.get("pm")) or not good(g.get("resid")) or not good(g.get("ferr")):
            ok8 = False
            v8[pt] = None if not g else dict(T_abs=[round(x, 3) for x in g.get("t_mag", [])], rest=rnd(g.get("resid"), 3))
            continue
        v8[pt] = [round(g["bw"] / 1e6, 3), round(g["pm"], 1)]
        ok8 = (ok8 and L["bw"][0] <= g["bw"] <= L["bw"][1] and g["pm"] >= L["pm"]
               and g["resid"] <= L["meas_rest"] and abs(g["ferr"]) <= L["spur_ferr"])
    add("S8", "loop gain measured on the locked loop: bandwidth (MHz), phase margin (degrees)", v8,
        "0.4 to 1.6 MHz; >= %.0f; fit remainder <= %.1f, frequency within %.0f ppm" % (L["pm"], L["meas_rest"], L["spur_ferr"] * 1e6), ok8)

    # ---- full chip
    r = get("toprun"); fref, rr_, n, p = ps.FPOINTS["F01"]
    okt, val = False, None
    if r and r["fvco"] > 0 and r["ffb"] > 0 and r.get("fckfb", 0) > 0 and r.get("fckref", 0) > 0:
        val = dict(fvco_GHz=round(r["fvco"] / 1e9, 4), fout_over_fvco=round(r["fout"] / r["fvco"], 5),
                   fvco_over_fb=round(r["fvco"] / r["ffb"], 3), ref_o_over_fref=round(r["fref_o"] / (fref / rr_), 5),
                   fvco_over_ckfb=round(r["fvco"] / r["fckfb"], 3), ckref_over_fref=round(r["fckref"] / (fref / rr_), 5),
                   ck_hilo_ns=rnd(r["ck_hilo"] * 1e9, 3))
        okt = (abs(r["fout"] / r["fvco"] - 1) <= L["ftol"] and abs(r["fvco"] / r["ffb"] / n - 1) <= L["ftol"]
               and abs(r["fref_o"] / (fref / rr_) - 1) <= L["ftol"] and abs(r["fvco"] / ps.fvco("F01") - 1) <= L["fabs"]
               and abs(r["fvco"] / r["fckfb"] / n - 1) <= L["ftol"] and abs(r["fckref"] / (fref / rr_) - 1) <= L["ftol"]
               and good(r["ck_hilo"]) and r["ck_hilo"] >= L["hilo"]
               and all(good(r.get(k_)) for k_ in ("duty_p", "duty_n", "same_level", "edge"))
               and L["duty1"][0] <= r["duty_p"] <= L["duty1"][1] and L["duty1"][0] <= r["duty_n"] <= L["duty1"][1]
               and r["same_level"] <= L["same"] and r["edge"] <= L["edge"])
        val.update(duty=[rnd(r.get("duty_p"), 3), rnd(r.get("duty_n"), 3)], same_level=rnd(r.get("same_level"), 3),
                   edge_ps=rnd(r["edge"] * 1e12, 1) if good(r.get("edge")) else None)
    tw = get("twin")                                          # the closed-loop part against its mixed-level replica
    ok_tw = False
    rs, tws = get("topstep"), get("twin2")
    cmp1, cmp2 = twin_rms(r, tw), twin_rms(rs, tws)
    if okt and cmp1 and cmp2:
        d_rms, exc = cmp1
        d_rms2, exc2 = cmp2
        sh_c, sh_t = fb_shift(r["fb_pre"], r.get("fb_post", [])), fb_shift(r["fb_pre"], tw.get("fb_post", []))
        resp = sh_c / sh_t if good(sh_c) and good(sh_t) and abs(sh_t) > 0 else float("nan")
        p4c = sum(r["p_blk_xt"][x] for x in "bpft") if isinstance(r.get("p_blk_xt"), dict) else float("nan")
        p4t = tw.get("p_sup_xt", float("nan"))
        ic, ib = get("topicp", "i"), get("atest_i", "i")
        ok_tw = (d_rms <= max(L["twin_abs"], L["twin_rel"] * exc) and good(resp)
                 and d_rms2 <= max(L["twin_abs"], L["twin_rel"] * exc2)
                 and (L["twin_resp"][0] <= resp <= L["twin_resp"][1] if abs(sh_t) >= L["twin_shift"] else abs(sh_c - sh_t) <= L["twin_shift"])
                 and good(p4c) and good(p4t) and abs(p4c - p4t) <= L["noise_blk"][0] + L["noise_blk"][1] * p4t
                 and good(ic) and good(ib) and ib > 0 and abs(ic / ib - 1) <= L["mon_ratio"])
        val.update(closed_loop_mV=dict(rms_chip_minus_twin=round(d_rms * 1e3, 1), twin_excursion=round(exc * 1e3, 1)),
                   aligned_step_mV=dict(rms_chip_minus_twin=round(d_rms2 * 1e3, 1), twin_excursion=round(exc2 * 1e3, 1)),
                   ckfb_shift_ns=[rnd(sh_c * 1e9, 3), rnd(sh_t * 1e9, 3)],
                   loop_blocks_supply_mW=[rnd(p4c * 1e3, 3), rnd(p4t * 1e3, 3)],
                   icp_mon_uA=[rnd(ic * 1e6, 2) if good(ic) else None, rnd(ib * 1e6, 2) if good(ib) else None])
    elif val is not None:
        val.update(closed_loop_mV=None)
    add("T1", "full chip at the F01 setting, VCTRL at the lock voltage: output, monitors, ckref and ckfb (into the real pfd_cp); "
        "then closed loop with a reference phase step: VCTRL against loop_twin; top_step (the reference placed against ckfb): VCTRL "
        "against its loop_twin", val,
        "ratios within 0.1 %%, FVCO within 0.5 %% of 1.28 GHz; ckref, ckfb high and low >= 1.0 ns; FOUTP, FOUTN duty 45-55 %%, "
        "same level <= 20 %%, 20-80 %% edges <= 70 ps; RMS difference <= max(%.0f mV, %.0f %% of the twin's RMS excursion), in "
        "top_run and in top_step; shift of the ckfb edges against the pre-release rate, chip / twin, %.1f to %.1f; supply power of "
        "bias_gen, pfd_cp, loop_filter and analog_test before the release, chip against loop_twin, within %.0f uW + %.0f %%; icp_mon "
        "current in the chip (top_icp) against atest_current within %.0f %%"
        % ((L["twin_abs"] * 1e3, L["twin_rel"] * 100) + L["twin_resp"] + (L["noise_blk"][0] * 1e6, L["noise_blk"][1] * 100,
                                                                             L["mon_ratio"] * 100)), okt and ok_tw)
    pw, val2 = None, None
    if r and r["fvco"] > 0 and isinstance(r.get("p_blk_xt"), dict):
        bx = r["p_blk_xt"]; lowf, cpg = sum(bx[x] for x in "bpft"), bx["b"] + bx["p"]
        cands = {"chip external tuning": r["power"], "chip closed loop": r.get("power_cl"),
                 "chip closed loop, top_step": get("topstep", "power_cl")}
        for name, key, field, grp in (("loop_spur F01 external tuning", "spur:F01", "p_xt", lowf), ("loop_spur F01 locked", "spur:F01", "p_cl", lowf),
                                      ("loop_twin external tuning", "twin", "p_xt", lowf), ("loop_twin closed loop", "twin", "p_cl", lowf),
                                      ("loop_twin of top_step, closed loop", "twin2", "p_cl", lowf),
                                      ("loop_gain F01", "gain:F01", "p_cl", lowf),
                                      ("loop_lock F01 from 0.8 V, before", "lock:F01:lo", "p_pre", lowf), ("loop_lock F01 from 0.8 V, last 1 us", "lock:F01:lo", "p_cl", lowf),
                                      ("loop_lock F01 from 2.5 V, before", "lock:F01:hi", "p_pre", lowf), ("loop_lock F01 from 2.5 V, last 1 us", "lock:F01:hi", "p_cl", lowf),
                                      ("cp_noise", "cpn", "p_cl", cpg),
                                      ("atest_force 0.8 V", "force:TT:%g" % ps.VLO, "p_xt", lowf), ("atest_force 2.5 V", "force:TT:%g" % ps.VHI, "p_xt", lowf)):
            x = get(key, field)
            cands[name] = r["power"] - grp + x if good(x) else None
        if all(good(x) for x in cands.values()):
            src = max(cands, key=lambda k_: cands[k_]); pw = cands[src]
            val2 = dict(total=round(pw * 1e3, 2), source=src, chip_external_tuning=round(r["power"] * 1e3, 2),
                        chip_closed_loop=round(r["power_cl"] * 1e3, 2), chip_four_blocks_external_tuning=round(lowf * 1e3, 3))
        else:
            val2 = dict(missing=[k_ for k_, x in cands.items() if not good(x)])
    add("T2", "total power (mW): the largest of the full chip in external tuning and in closed loop (top_run; top_step closed loop), and of the chip in "
        "external tuning with the supply power of bias_gen, pfd_cp, loop_filter and analog_test (of bias_gen and pfd_cp for "
        "cp_noise) replaced by the power of all sources of each F01 bench of those blocks: loop_spur, loop_twin, loop_gain, "
        "loop_lock (F01), cp_noise, atest_force (TT)", val2, "<= %.0f" % (L["power"] * 1e3), pw is not None and 0 < pw <= L["power"])
    d = [get("off:reset"), get("off:shutdown")]; byp = get("off:bypass")
    offs = [x for x in d + [byp] if x]
    vib = [x.get("v_ibias_max") for x in offs]
    okib = len(offs) == 3 and all(good(v_) and v_ <= x["vdd"] - L["ibias_headroom"] for v_, x in zip(vib, offs))
    add("T3", "current from all sources in reset / shutdown with FREF running (uA), outputs low; in bypass with out_en high, the "
        "same without the clock path's supply (uA); highest voltage of the bias input in reset / shutdown / bypass (V)",
        None if not all(d) else [round(x["i"] * 1e6, 3) for x in d] + [rnd(byp["i_core"] * 1e6, 3) if byp and good(byp.get("i_core")) else None]
        + [[rnd(v_, 3) for v_ in vib]],
        "<= %.0f; <= VDDA - %.1f V (the bias input keeps sinking its current)" % (L["ioff"] * 1e6, L["ibias_headroom"]),
        all(d) and all(x["i"] <= L["ioff"] and max(x["foutp"], x["foutn"]) <= L["off_level"] * x["vdd"] for x in d)
        and abs(d[0]["vctrl"] / (d[0]["vdd"] / 2) - 1) <= 0.03 and bool(byp) and good(byp.get("i_core")) and byp["i_core"] <= L["ioff"]
        and okib)
    iv = r["i_vctrl_dc"] if r else None
    it = r.get("i_vctrl_tr") if r else None
    cc = get("cctrl")
    ivco = [abs(x) for x in cc["i_dc"]] if cc else []
    tunes = [get("tune:%d:%d" % s_) for s_ in tune_settings(cfg)]
    iosc = [abs(x["i_vct"]) for x in tunes if x and good(x.get("i_vct"))]
    lzs = [get(k) for k in ("lz", "lzmid")]
    inode = [abs(x) for r_ in lzs if r_ for x in r_.get("i_dc", [])]
    w = lambda xs, n: rnd(max(xs) * 1e9, n) if xs and all(good(x) for x in xs) else None
    ok4 = (good(iv) and abs(iv) <= L["vctrl_leak"] and good(it) and abs(it) <= L["vctrl_osc"]
           and bool(ivco) and all(good(x) for x in ivco) and max(ivco) <= L["vctrl_leak"]
           and len(iosc) == len(tunes) and max(iosc) <= L["vctrl_osc_settled"]
           and all(lzs) and bool(inode) and all(good(x) for x in inode) and max(inode) <= L["vctrl_leak"])
    add("T4", "current drawn from the loop node (nA): chip from vctrl_test at the operating point; VCO vctrl pin, worst over "
        "the vco_cctrl cases; loop node without the VCO in closed-loop mode with the PFD idle, worst over the loop_z cases; "
        "chip from vctrl_test averaged over whole VCO periods while it oscillates (200 ns run); VCO vctrl pin while it oscillates, "
        "settled (last 0.5 us of the 2.3 us vco_tune runs), worst over them",
        [rnd(iv * 1e9, 3) if good(iv) else None, w(ivco, 3), w(inode, 3), rnd(it * 1e9, 1) if good(it) else None, w(iosc, 1)],
        "magnitude <= %.0f; <= %.0f; <= %.0f; <= %.0f; <= %.0f" % ((L["vctrl_leak"] * 1e9,) * 3 + (L["vctrl_osc"] * 1e9, L["vctrl_osc_settled"] * 1e9)), ok4)
    b = get("vcoref"); nz = get("pn:TT"); ok5, val = False, None
    if (r and b and nz and good(r.get("i_vco")) and good(b.get("i_vco")) and good(nz.get("i_vco")) and good(nz.get("f0"))
            and b["i_vco"] > 0 and b["amp_diff"] > 0 and r["i_vco"] > 0):
        bias_chip = r["p_blk_xt"]["b"] / r["vdd"] if isinstance(r.get("p_blk_xt"), dict) else float("nan")
        bias_bench = b.get("i_bias", float("nan"))           # what VDDA and VDDD deliver in the VCO bench minus the VCO's
        pins_chip = r["power"] - r["vdd"] * r["i_supply"]     # all but the two supplies: control pins, vctrl_test, FREF, IBIAS
        pins_bench = b.get("p_pins", float("nan"))
        bx = r.get("p_blk_xt") or {}; nb = nz.get("p_blk") or {}
        blk_err = max([abs(nb.get(x, float("nan")) - bx[x]) - L["noise_blk"][1] * bx[x] for x in bx] or [float("nan")])
        val = dict(current=round(r["i_vco"] / b["i_vco"], 4), amplitude=round(r["amp_diff"] / b["amp_diff"], 4),
                   noise_run_current=round(nz["i_vco"] / r["i_vco"], 4), noise_run_f=round(nz["f0"] / ps.fvco("F01") - 1, 5),
                   chip_mA=round(r["i_vco"] * 1e3, 3), block_mA=round(b["i_vco"] * 1e3, 3),
                   bias_gen_uA=[rnd(bias_chip * 1e6, 2), rnd(bias_bench * 1e6, 2)],
                   pin_power_uW=[rnd(pins_chip * 1e6, 2), rnd(pins_bench * 1e6, 2)],
                   noise_run_power=rnd(nz.get("power", float("nan")) / r["power"], 4) if r["power"] > 0 else None,
                   noise_run_amplitude=rnd(nz.get("amp_diff", float("nan")) / r["amp_diff"], 4) if r["amp_diff"] > 0 else None,
                   noise_run_bias=rnd(nz.get("i_bias", float("nan")) / bias_chip, 4) if good(bias_chip) and bias_chip > 0 else None,
                   noise_run_blocks_excess_mW=rnd(blk_err * 1e3, 4))
        ok5 = (abs(val["current"] - 1) <= L["chip_i"] and val["amplitude"] >= L["chip_amp"][0]
               and abs(val["noise_run_current"] - 1) <= L["chip_i"] and abs(val["noise_run_f"]) <= L["noise_f"]
               and good(bias_chip) and good(bias_bench) and bias_chip >= (1 - L["chip_i"]) * bias_bench
               and good(pins_chip) and good(pins_bench) and pins_bench <= pins_chip + L["pin_power"]
               and all(good(val[k]) for k in ("noise_run_power", "noise_run_amplitude", "noise_run_bias", "noise_run_blocks_excess_mW"))
               and abs(val["noise_run_power"] - 1) <= L["noise_power"] and L["chip_amp"][0] <= val["noise_run_amplitude"] <= L["chip_amp"][1]
               and abs(val["noise_run_bias"] - 1) <= L["chip_i"] and blk_err <= L["noise_blk"][0])
    add("T5", "VCO in the full chip relative to the VCO bench at the same setting: supply current, differential amplitude; the "
        "chip's phase-noise run (TT) against top_run before the release: VCO supply current, its frequency against 1.28 GHz, total "
        "power of all sources, VCO amplitude, bias_gen current, supply power of each block; supply current of bias_gen in the chip and "
        "in the VCO bench (uA); power of everything but the supplies in the chip and of the control pins in the VCO bench (uW)", val,
        "within +-%.0f %%; >= %.2f; noise run: within +-%.0f %%, within +-%.1f %%, within +-%.0f %%, %.2f to %.2f, within +-%.0f %%, "
        "each block within %.0f uW + %.0f %%; chip >= %.0f %% of the VCO bench; bench <= chip + %.0f uW"
        % ((L["chip_i"] * 100, L["chip_amp"][0]) + (L["chip_i"] * 100, L["noise_f"] * 100, L["noise_power"] * 100) + L["chip_amp"]
           + (L["chip_i"] * 100, L["noise_blk"][0] * 1e6, L["noise_blk"][1] * 100, 100 - L["chip_i"] * 100, L["pin_power"] * 1e6)), ok5)
    return checks


def available_cpus():
    """CPUs this process may use: the cgroup quota and the affinity mask."""
    count = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    try:
        text = open("/sys/fs/cgroup/cpu.max").read().split()
        if text[0] != "max":
            count = min(count, max(1, int(int(text[0]) / int(text[1]) + 0.999)))
    except (OSError, ValueError, IndexError):
        pass
    return max(1, count)


def main():
    os.makedirs(LOG_DIR, exist_ok=True)
    t0 = time.time()
    only = set(os.environ["PLL_ONLY"].split(",")) if os.environ.get("PLL_ONLY") else None
    ids = [c for c in CHECKS if only is None or c in only]
    report = {"checks": [], "results": {}, "seconds": {}}
    subckts, errors = cc.check_netlist(DESIGN)
    area = None
    if not errors:
        per, total, _ = cc.area(subckts)
        area = total
        report["area_mm2"] = {k: round(v * 1e6, 5) for k, v in per.items()}
    cfg, cfg_errors = load_config(CONFIG)
    errors = errors + cfg_errors
    checks = []
    if only is None or "E1" in only:
        checks.append(dict(id="E1", what="netlist and config.json eligibility", value="; ".join(errors[:4]) or "ok",
                           limit="no error", ok=not errors))
    if only is None or "E2" in only:
        checks.append(dict(id="E2", what="planning area (mm2)", value=None if area is None else round(area * 1e6, 4),
                           limit="<= %.2f" % (LIM["area"] * 1e6), ok=area is not None and area <= LIM["area"] * (1 + 1e-9)))
    if not errors and area is not None and area <= LIM["area"] * (1 + 1e-9):
        nproc = int(os.environ.get("PLL_JOBS", "0")) or available_cpus()
        res, times = run_plan(DESIGN, WORK, cfg, nproc, only, log=lambda s: print(s, flush=True))
        checks += evaluate(cfg, res, only)
        report["results"], report["seconds"] = res, times
    done = {c["id"]: c for c in checks}
    for cid in ids:                                              # checks that were not reached fail
        if cid not in done:
            checks.append(dict(id=cid, what="not evaluated: the submission is not eligible", value=None, limit="", ok=False))
    checks.sort(key=lambda c: CHECKS.index(c["id"]))
    passed = sum(c["ok"] for c in checks)
    reward = 1.0 if passed == len(ids) else 0.0                  # 0 or 1: every check must pass
    for c in checks:
        print("%s %-4s %s: %s  [%s]" % ("PASS" if c["ok"] else "FAIL", c["id"], c["what"], json.dumps(c["value"]), c["limit"]))
    print("checks passed %d of %d, reward %.1f, %.0f s" % (passed, len(ids), reward, time.time() - t0))
    report["checks"] = checks
    report["elapsed_s"] = round(time.time() - t0, 1)
    with open(os.path.join(LOG_DIR, "report.json"), "w") as handle:
        json.dump(report, handle, indent=1, default=str)
    with open(os.path.join(LOG_DIR, "reward.json"), "w") as handle:
        json.dump({"reward": reward, "tests_total": len(ids), "tests_passed": passed, "partial": passed / len(ids)}, handle)
    return 0


def supervise():
    """Run the verifier in a child process; if the interpreter is killed (seen under CPU emulation) start it
    again: finished simulations are cached. A Python error or a normal exit is final."""
    code = 1
    for _ in range(3):
        p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--run"], start_new_session=True)
        code = p.wait()
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        if code >= 0:
            break
    return code


if __name__ == "__main__":
    if "--run" not in sys.argv:
        sys.exit(supervise())
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
