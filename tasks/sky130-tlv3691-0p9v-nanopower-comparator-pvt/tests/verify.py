#!/usr/bin/env python3
"""Hidden PVT + Monte Carlo verifier for sky130-tlv3691-0p9v-nanopower-comparator-pvt.

Evaluates the complete 45-corner PVT Cartesian product:
  - Process (5): tt, ff, ss, fs, sf
  - Supply VDD (3): 0.90 V, 1.20 V, 1.80 V
  - Temperature (3): -40 C, 27 C, 85 C

Plus 20 Sky130 tt_mm Monte Carlo mismatch runs at VDD = 0.90 V, 27 C, Vcm = 0.45 V.

Each (process, VDD) group runs six multi-channel hidden benches sweeping all 3 temperatures:
  1. tb_static_dc.spi  (6 unloaded RRIO DC points, IQ, total static power, |I_in|, loaded VOH/VOL, SOA)
  2. tb_rrio_tran.spi  (uic 0->VDD cold-start both polarities, 50 mV OD RRIO delay/skew/edges/rails/
                        kickback/P_in_dyn, symmetric vinn step on HI, post-startup IQ_tran,
                        30 mV vs 100 mV overdrive dispersion, SOA)
  3. tb_toggle.spi     (4.0 kHz continuous RRIO toggle into CL = 15 pF with active IQ_tog, P_in_dyn, SOA)
  4. tb_hyst.spi       (5.0 mV/ms quasi-DC RRIO hysteresis & systematic VOS sweeps + active IQ_ramp, SOA)
  5. tb_dwell.spi      (2.0 ms static deadband dwell at Vdiff=0 + 20 kHz +/-1.5 mV noise burst + IQ_dwell, SOA)
  6. tb_hys_dc.spi     (100.0 s DC bistability hold at Vdiff=0 across all 3 Vcm + IQ_hold, SOA)
And 20 parallel tt_mm runs of:
  7. tb_offset_mc.spi  (5.0 mV/ms quasi-DC mismatch offset & hysteresis at 0.90 V, 27 C)

Strict binary reward: 1.0 only when all 8 scored checks pass across all 45 corners and 20 MC seeds
with finite measurements; 0.0 otherwise.
"""
from __future__ import annotations

import concurrent.futures
import math
import os
import re

_PARAM_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _resolve_param(val: str, env: dict[str, str]) -> str:
    s = val.strip()
    if len(s) >= 3 and s[0] == "{" and s[-1] == "}":
        inner = s[1:-1]
        if _PARAM_IDENT_RE.fullmatch(inner) and inner.lower() in env:
            return env[inner.lower()]
        return val
    return env.get(s.lower(), val)

import subprocess
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path

import numpy as np
try:
    from numpy import trapezoid as _trapezoid
except ImportError:  # NumPy 1.x
    from numpy import trapz as _trapezoid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import utils  # noqa: E402
from utils import write_results  # noqa: E402

MODEL_LIB = "/opt/sky130/continuous/sky130.lib.spice"
# Spawned workers import this module afresh. Both PVT and MC must read the
# same diffusion-annotated netlist even when the process pool does not fork.
DUT_FILE = "/tmp/tlv3691_dut_signoff.spi"
BENCHES = HERE / "benches"
SPICEINIT = "set ngbehavior=hsa\nset num_threads=1\n"
SIM_TIMEOUT_S = 120

# Complete declared 45-corner PVT Cartesian product
PROCESS_CORNERS = ("tt", "ff", "ss", "fs", "sf")
VDD_POINTS = (0.90, 1.20, 1.80)
TEMPS = (-40, 27, 85)

# Monte Carlo parameters (20 independent tt_mm seeds @ 0.90 V, 27 C)
MC_SEEDS = tuple(range(7001, 7021))

# Published specification limits (/app/spec/README.md)
TPD_MIN_S = 1.0e-9
TPD_MAX_PVT_S = 80.0e-6
TPD_MAX_27C_S = 35.0e-6
SKEW_MAX_S = 30.0e-6
DISP_MAX_S = 50.0e-6
TPD30_MAX_S = 110.0e-6

TOGGLE_SWING_MIN_FRAC = 0.90
TOGGLE_DUTY_MIN = 0.30
TOGGLE_DUTY_MAX = 0.70
TOGGLE_EXPECTED_CYCLES = 5
IQ_TOG_MAX_A = 1500.0e-9

HYST_MIN_V = 5.0e-3
HYST_MAX_V = 35.0e-3
VOS_SYS_MAX_V = 5.0e-3
DWELL_LOW_MAX_FRAC = 0.05
DWELL_HIGH_MIN_FRAC = 0.95

MC_VOS_SIGMA_MAX_V = 6.0e-3
MC_VOS_ABS_MAX_V = 15.0e-3
MC_HYST_MIN_V = 5.0e-3
MC_HYST_MAX_V = 35.0e-3

VOH_DROP_0P9_MAX_V = 100.0e-3
VOH_DROP_HI_MAX_V = 50.0e-3
VOL_MAX_V = 50.0e-3
SETTLED_LOW_MIN_FRAC = -0.01
SETTLED_LOW_MAX_FRAC = 0.01
SETTLED_HIGH_MIN_FRAC = 0.99
SETTLED_HIGH_MAX_FRAC = 1.01
OVERSHOOT_MAX_FRAC = 0.05
EDGE_MAX_S = 2.0e-6

IQ_MAX_PVT_A = 150.0e-9
IQ_MAX_27C_A = 100.0e-9
SOA_VMIN_V = -0.15
SOA_VMAX_V = 1.95
SOA_SPAN_MAX_V = 1.95

IBIAS_MAX_A = 2.0e-9
DYN_IN_POWER_MAX_W = 20.0e-9
KICKBACK_MAX_V = 10.0e-3

# The .control block can write partial raw files and still quit successfully.
TRANSIENT_END_S = {
    "tb_rrio_tran.spi": 1350e-6, "tb_toggle.spi": 1650e-6, "tb_hyst.spi": 43e-3,
    "tb_dwell.spi": 3350e-6, "tb_hys_dc.spi": 100.0021, "tb_offset_mc.spi": 51e-3,
}
TOKEN_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
WORKERS = min(4, len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 4))


def render(template: str, tokens: dict[str, object]) -> str:
    def repl(m: re.Match[str]) -> str:
        key = m.group(1)
        if key not in tokens:
            raise KeyError(f"unresolved template token {key}")
        val = tokens[key]
        return f"{val:.10g}" if isinstance(val, float) else str(val)
    return TOKEN_RE.sub(repl, template)


class RawPlot(dict[str, np.ndarray]):
    """Dictionary of ngspice raw vectors with tracked voltage-node keys for SOA checks."""

    def __init__(self, data: dict[str, np.ndarray], voltage_keys: list[str]) -> None:
        super().__init__(data)
        self.voltage_keys = voltage_keys


def read_raw(path: Path, *, stop_s: float | None = None) -> RawPlot:
    """Read an ngspice binary raw file into a lowercase name -> 1D float64 array dict."""
    raw = path.read_bytes()
    marker = b"Binary:\n"
    idx = raw.find(marker)
    if idx < 0:
        raise RuntimeError(f"missing Binary header in {path}")
    header = raw[:idx].decode("ascii", errors="replace").splitlines()
    payload = raw[idx + len(marker):]
    n_vars = 0
    n_pts = 0
    is_complex = False
    names: list[str] = []
    v_keys: list[str] = []
    in_vars = False
    for line in header:
        low = line.strip().lower()
        if low.startswith("no. variables:"):
            n_vars = int(line.split(":", 1)[1].strip())
        elif low.startswith("no. points:"):
            n_pts = int(line.split(":", 1)[1].strip())
        elif low.startswith("flags:"):
            is_complex = "complex" in low
        elif low.startswith("variables:"):
            in_vars = True
        elif in_vars and line.strip():
            parts = line.split()
            if len(parts) >= 2 and parts[0].isdigit():
                vname = parts[1].lower()
                names.append(vname)
                if len(parts) >= 3 and parts[2].lower() == "voltage":
                    v_keys.append(vname)
    if n_vars <= 0 or n_pts <= 0 or len(names) != n_vars:
        raise RuntimeError(f"malformed raw file {path}: vars={n_vars}, pts={n_pts}, parsed={len(names)}")
    dtype = np.complex128 if is_complex else np.float64
    arr = np.frombuffer(payload, dtype=dtype, count=n_pts * n_vars).reshape((n_pts, n_vars))
    if not np.isfinite(arr).all() or ("time" in names and np.any(np.diff(arr[:, names.index("time")].real) < 0)):
        raise RuntimeError(f"non-finite or time-reversed waveform in {path}")
    if stop_s is not None:
        if is_complex or names.count("time") != 1 or n_pts < 2:
            raise RuntimeError(f"missing transient time axis in {path}")
        end = float(arr[-1, names.index("time")])
        if not math.isclose(end, stop_s, rel_tol=1e-12):
            raise RuntimeError(f"incomplete {path.name}: ended at {end} s, expected {stop_s} s")
    if is_complex:
        arr = arr.real
    return RawPlot({names[k]: arr[:, k].copy() for k in range(n_vars)}, v_keys)


def soa_bounds(raw: RawPlot) -> tuple[float, float, float]:
    """Return (min_V, max_V, max_instantaneous_span_V) across every saved node voltage."""
    if not raw.voltage_keys:
        raise RuntimeError("no voltage vectors found for SOA check")
    mat = np.vstack([raw[k] for k in raw.voltage_keys])
    vmin = float(np.min(mat))
    vmax = float(np.max(mat))
    vspan = float(np.max(np.max(mat, axis=0) - np.min(mat, axis=0)))
    return vmin, vmax, vspan


def get_v(vecs: dict[str, np.ndarray], node: str) -> np.ndarray:
    n = node.lower()
    for key in (f"v({n})", n):
        if key in vecs:
            return vecs[key]
    raise KeyError(f"voltage vector {node} not found in {list(vecs.keys())[:10]}")


def get_i(vecs: dict[str, np.ndarray], src: str) -> np.ndarray:
    s = src.lower()
    for key in (f"i({s})", f"{s}#branch", s):
        if key in vecs:
            return vecs[key]
    raise KeyError(f"current vector {src} not found in {list(vecs.keys())[:10]}")


def rail_extrema(t, low, high, start, stop, vdd):
    """Low maximum and high minimum including interpolated window boundaries."""
    inside = (t >= start) & (t <= stop)
    if t[0] > start or (t[-1] < stop and not math.isclose(t[-1], stop, rel_tol=1e-12)) or not np.any(inside):
        raise RuntimeError(f"missing latch output window {start:g}..{stop:g} s")
    times = np.r_[start, t[inside], stop]
    lo = np.r_[np.interp(start, t, low), low[inside], np.interp(stop, t, low)]
    hi = np.r_[np.interp(start, t, high), high[inside], np.interp(stop, t, high)]
    i, j = int(np.argmax(lo)), int(np.argmin(hi))
    def fraction(volts, limit):
        # Compare in volts first. At 0.9 V the float just above 45 mV
        # also divides to 0.05. Retain its side of the bound in the ratio.
        threshold = float(Decimal(str(vdd)) * Decimal(str(limit)))
        if volts == threshold:
            return limit
        ratio = volts / vdd
        if ratio == limit:
            return math.nextafter(limit, math.inf if volts > threshold else -math.inf)
        return ratio

    return (fraction(float(lo[i]), DWELL_LOW_MAX_FRAC), fraction(float(hi[j]), DWELL_HIGH_MIN_FRAC),
            float(times[i]), float(times[j]))


def crossings(t: np.ndarray, y: np.ndarray, thresh: float, t0: float, t1: float) -> tuple[list[float], list[float]]:
    """Return linearly interpolated (rising_times, falling_times) of y crossing thresh in [t0, t1]."""
    left = max(0, np.searchsorted(t, t0) - 1)
    right = np.searchsorted(t, t1, side="right") + 1
    ts, ys = t[left:right], y[left:right]
    if len(ts) < 2:
        return [], []
    d = ys - thresh
    rises: list[float] = []
    falls: list[float] = []
    for k in range(len(d) - 1):
        d0, d1 = float(d[k]), float(d[k + 1])
        if d0 < 0.0 <= d1 and d1 != d0:
            rises.append(float(ts[k] + (-d0) / (d1 - d0) * (ts[k + 1] - ts[k])))
        elif d0 > 0.0 >= d1 and d1 != d0:
            falls.append(float(ts[k] + (-d0) / (d1 - d0) * (ts[k + 1] - ts[k])))
    return [x for x in rises if t0 <= x <= t1], [x for x in falls if t0 <= x <= t1]


def _toggle_cycles(t, y, vdd, start, stop):
    """Check both high and low pulses in each complete steady-state period."""
    if not len(t) or t[0] > start or t[-1] < stop:
        return None
    rises, falls = crossings(t, y, 0.5 * vdd, start, stop)
    # Each period starts at the beginning of an input rising ramp. Allow phase
    # delay within the period, but never let an extra pulse replace a missing one.
    bounds = np.linspace(start, stop, TOGGLE_EXPECTED_CYCLES + 1)
    for times in (rises, falls):
        if np.any(np.diff(np.searchsorted(times, bounds)) != 1):
            return None
    # Adjacent input periods are half-open, so a crossing at stop belongs to the next period.
    edges = sorted((x, up) for times, up in ((rises, True), (falls, False)) for x in times if x < stop)
    swings, duties = [], []
    # Include the first and last half-cycles by considering periods between
    # successive rising edges and between successive falling edges.
    for (a, up), (b, mid_up), (c, last_up) in zip(edges, edges[1:], edges[2:]):
        if not a < b < c or up == mid_up or up != last_up:
            return None
        samples = y[(t >= a) & (t <= c)]
        if len(samples) < 2:
            return None
        swings.append(float(np.ptp(samples)) / vdd)
        duties.append(((b - a) if up else (c - b)) / (c - a))
    # Suppress floating-point noise at the inclusive duty/swing bounds.
    return round(min(swings), 14), round(min(duties), 14), round(max(duties), 14)


def _channel_averages(raw, start, stop, channels):
    """Time-average each branch separately after verifying common-rail KCL."""
    t = raw["time"]
    if not len(t) or t[0] > start or t[-1] < stop:
        raise RuntimeError("missing supply current window")
    inside = (t > start) & (t < stop)
    tw = np.r_[start, t[inside], stop]
    branches = [-get_i(raw, f"vdd_{ch}") for ch in channels]
    if not np.allclose(sum(branches), -get_i(raw, "vdd"), rtol=1e-7, atol=1e-13):
        raise RuntimeError("current probes violate supply KCL")
    averages = []
    for current in branches:
        iw = np.r_[np.interp(start, t, current), current[inside], np.interp(stop, t, current)]
        averages.append(float(_trapezoid(iw, tw) / (stop - start)))
    return dict(zip(channels, averages))


def _channel_current(raw, start, stop, channels):
    return round(max(_channel_averages(raw, start, stop, channels).values()), 20)


def _post_startup_current(raw):
    """Return the worst single-DUT mean and its actual channel and window."""
    channels = ("lo", "md", "hi", "cs", "dp")
    readings = []
    for start, stop in ((240e-6, 295e-6), (540e-6, 595e-6), (840e-6, 895e-6)):
        for ch, current in _channel_averages(raw, start, stop, channels).items():
            readings.append((current, f"{ch} {start*1e6:.0f}-{stop*1e6:.0f} us"))
    value, location = max(readings, key=lambda item: item[0])
    return round(value, 20), location


def check_run(proc, deck_name):
    if proc.returncode != 0:
        raise RuntimeError(f"ngspice failed ({proc.returncode}) on {deck_name}: {proc.stdout[-400:]}")
    fatal = re.search(r"timestep too small|simulation(?:\(s\)|s)? aborted|analysis aborted", proc.stdout, re.I)
    if fatal:
        raise RuntimeError(f"{deck_name} aborted: {fatal.group()}")


def run_deck(
    deck_name: str, tokens: dict[str, object], work: Path, raw_names: tuple[str, ...]
) -> dict[str, RawPlot]:
    tpl = (BENCHES / deck_name).read_text()
    deck_path = work / deck_name
    deck_path.write_text(render(tpl, tokens))
    for r in raw_names:
        p = work / r
        if p.exists():
            p.unlink()
    proc = subprocess.run(
        ["ngspice", "-b", deck_name],
        cwd=work,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=SIM_TIMEOUT_S,
    )
    check_run(proc, deck_name)
    out: dict[str, dict[str, np.ndarray]] = {}
    for r in raw_names:
        rp = work / r
        if not rp.is_file():
            raise RuntimeError(f"missing raw output {r} from {deck_name}")
        try:
            out[r] = read_raw(rp, stop_s=TRANSIENT_END_S.get(deck_name))
        except (RuntimeError, OSError, ValueError) as exc:
            raise RuntimeError(f"{deck_name} {r}: {exc}") from exc
    return out


def corner_tokens(corner: str, vdd: float) -> dict[str, object]:
    vcm_lo = 0.05 * vdd
    vcm_md = 0.50 * vdd
    vcm_hi = 0.95 * vdd
    iload_dc = 15e-6 if vdd < 1.0 else 50e-6
    return {
        "MODEL_LIB": MODEL_LIB,
        "DUT_FILE": DUT_FILE,
        "CORNER": corner,
        "VDD": vdd,
        "ILOAD_DC": iload_dc,
        "VCM_LO": vcm_lo,
        "VCM_MD": vcm_md,
        "VCM_HI": vcm_hi,
        "LO_P50": vcm_lo + 0.050,
        "LO_M50": vcm_lo - 0.050,
        "MD_P50": vcm_md + 0.050,
        "MD_M50": vcm_md - 0.050,
        "HI_P50": vcm_hi + 0.050,
        "HI_M50": vcm_hi - 0.050,
        "MD_P30": vcm_md + 0.030,
        "MD_M30": vcm_md - 0.030,
        "MD_P100": vcm_md + 0.100,
        "MD_M100": vcm_md - 0.100,
    }


def eval_pv_group(args: tuple[str, float]) -> list[dict[str, object]]:
    """Run all 6 PVT benches once per (process_corner, VDD) across all 3 temperatures."""
    corner, vdd = args
    tok = corner_tokens(corner, vdd)
    out_raws = tuple(f"out_{tc}.raw" for tc in TEMPS)
    op_raws = tuple(f"op_{tc}.raw" for tc in TEMPS)
    results: list[dict[str, object]] = []
    try:
        with tempfile.TemporaryDirectory(prefix=f"npcomp-{corner}-") as td:
            work = Path(td)
            (work / ".spiceinit").write_text(SPICEINIT)

            op_all = run_deck("tb_static_dc.spi", tok, work, op_raws)
            rrio_all = run_deck("tb_rrio_tran.spi", tok, work, out_raws)
            tog_all = run_deck("tb_toggle.spi", tok, work, out_raws)
            hyst_all = run_deck("tb_hyst.spi", tok, work, out_raws)
            dwell_all = run_deck("tb_dwell.spi", tok, work, out_raws)
            hys_dc_all = run_deck("tb_hys_dc.spi", tok, work, out_raws)

            for temp in TEMPS:
                tag = f"{corner}_{vdd:.2f}V_{temp}C"
                res: dict[str, object] = {"tag": tag, "vdd": vdd, "temp": temp, "ok": True, "err": ""}
                op1 = op_all[f"op_{temp}.raw"]
                b2 = rrio_all[f"out_{temp}.raw"]
                b3 = tog_all[f"out_{temp}.raw"]
                b4a = hyst_all[f"out_{temp}.raw"]
                b4b = dwell_all[f"out_{temp}.raw"]
                b4c = hys_dc_all[f"out_{temp}.raw"]

                # ---- Bench 1: Static DC (IQ, P_tot, I_in, unloaded rails, loaded VOH/VOL) ----
                iq_dc_max = 0.0
                p_static_min = 1e9
                p_static_max = -1e9
                ibias_max = 0.0
                dc_rail_ok = True
                for suf, expect_hi in (("lh", True), ("ll", False), ("mh", True), ("ml", False), ("hh", True), ("hl", False)):
                    vo = float(get_v(op1, f"out_{suf}")[0]) / vdd
                    if expect_hi and not (SETTLED_HIGH_MIN_FRAC <= vo <= SETTLED_HIGH_MAX_FRAC):
                        dc_rail_ok = False
                    if (not expect_hi) and not (SETTLED_LOW_MIN_FRAC <= vo <= SETTLED_LOW_MAX_FRAC):
                        dc_rail_ok = False
                    idd = float(-get_i(op1, f"vdd_{suf}")[0])
                    iinp = float(get_i(op1, f"vinp_{suf}")[0])
                    iinn = float(get_i(op1, f"vinn_{suf}")[0])
                    iq_dc_max = max(iq_dc_max, idd)
                    ibias_max = max(ibias_max, abs(iinp), abs(iinn))
                    p_tot = (
                        float(get_v(op1, f"vdd_{suf}")[0]) * idd
                        - float(get_v(op1, f"inp_{suf}_s")[0]) * iinp
                        - float(get_v(op1, f"inn_{suf}_s")[0]) * iinn
                    )
                    p_static_min = min(p_static_min, p_tot)
                    p_static_max = max(p_static_max, p_tot)

                voh_drop = vdd - float(get_v(op1, "out_oh")[0])
                vol_val = float(get_v(op1, "out_ol")[0])

                # ---- Bench 2: Cold-start uic + RRIO delay/skew/edges/rails/kickback/dispersion ----
                t2 = b2["time"]
                tpd_vals: list[float] = []
                skew_vals: list[float] = []
                edge_vals: list[float] = []
                kb_vals: list[float] = []
                dyn_in_pwr_vals: list[float] = []
                settled_low_min, settled_low_max = 1e9, -1e9
                settled_high_min, settled_high_max = 1e9, -1e9
                overshoot_max = 0.0
                rrio_edges_ok = True

                # Cold-start HIGH polarity verification
                out_cs = get_v(b2, "out_cs")
                m_cs = (t2 >= 240e-6) & (t2 <= 295e-6)
                settled_high_min = min(settled_high_min, float(np.min(out_cs[m_cs])) / vdd)
                settled_high_max = max(settled_high_max, float(np.max(out_cs[m_cs])) / vdd)

                for ch, vcm in (("lo", 0.05 * vdd), ("md", 0.50 * vdd), ("hi", 0.95 * vdd)):
                    inps = get_v(b2, f"inp_{ch}_s")
                    inpp = get_v(b2, f"inp_{ch}")
                    inns = get_v(b2, f"inn_{ch}_s")
                    innp = get_v(b2, f"inn_{ch}")
                    outv = get_v(b2, f"out_{ch}")

                    # Cold-start LOW settled check before first step
                    settled_low_min = min(settled_low_min, float(np.min(outv[m_cs])) / vdd)
                    settled_low_max = max(settled_low_max, float(np.max(outv[m_cs])) / vdd)

                    if ch == "hi":
                        # Channel HI steps VINN symmetrically (falling VINN -> rising VOUT)
                        _, in_r = crossings(t2, inns, vcm, 299.5e-6, 300.5e-6)
                        in_f, _ = crossings(t2, inns, vcm, 599.5e-6, 600.5e-6)
                    else:
                        in_r, _ = crossings(t2, inps, vcm, 299.5e-6, 300.5e-6)
                        _, in_f = crossings(t2, inps, vcm, 599.5e-6, 600.5e-6)
                    out_r, out_r_false = crossings(t2, outv, 0.5 * vdd, 299.5e-6, 540.0e-6)
                    out_f_false, out_f = crossings(t2, outv, 0.5 * vdd, 599.5e-6, 840.0e-6)

                    if (
                        len(in_r) != 1 or len(out_r) != 1 or len(out_r_false) != 0
                        or len(in_f) != 1 or len(out_f) != 1 or len(out_f_false) != 0
                    ):
                        rrio_edges_ok = False
                    else:
                        tlh = out_r[0] - in_r[0]
                        thl = out_f[0] - in_f[0]
                        tpd_vals.extend([tlh, thl])
                        skew_vals.append(abs(tlh - thl))

                    r10, _ = crossings(t2, outv, 0.1 * vdd, 299.5e-6, 540.0e-6)
                    r90, _ = crossings(t2, outv, 0.9 * vdd, 299.5e-6, 540.0e-6)
                    _, f90 = crossings(t2, outv, 0.9 * vdd, 599.5e-6, 840.0e-6)
                    _, f10 = crossings(t2, outv, 0.1 * vdd, 599.5e-6, 840.0e-6)
                    if (
                        len(r10) == 1 and len(r90) == 1 and r90[0] > r10[0]
                        and len(f90) == 1 and len(f10) == 1 and f10[0] > f90[0]
                    ):
                        edge_vals.extend([r90[0] - r10[0], f10[0] - f90[0]])
                    else:
                        rrio_edges_ok = False

                    m_hi = (t2 >= 540e-6) & (t2 <= 595e-6)
                    m_lo = (t2 >= 840e-6) & (t2 <= 895e-6)
                    m_act = (t2 >= 240e-6) & (t2 <= 895e-6)
                    settled_high_min = min(settled_high_min, float(np.min(outv[m_hi])) / vdd)
                    settled_high_max = max(settled_high_max, float(np.max(outv[m_hi])) / vdd)
                    settled_low_min = min(settled_low_min, float(np.min(outv[m_lo])) / vdd)
                    settled_low_max = max(settled_low_max, float(np.max(outv[m_lo])) / vdd)
                    overshoot_max = max(
                        overshoot_max,
                        float(np.max(outv[m_act]) - vdd) / vdd,
                        float(-np.min(outv[m_act])) / vdd,
                    )

                    m_sw = (t2 >= 290e-6) & (t2 <= 895e-6)
                    kb_vals.append(float(np.max(np.abs(inpp[m_sw] - inps[m_sw]))))
                    kb_vals.append(float(np.max(np.abs(innp[m_sw] - inns[m_sw]))))

                    m_p = (t2 >= 250e-6) & (t2 <= 895e-6)
                    tp = t2[m_p]
                    p_inst = (
                        -inps[m_p] * get_i(b2, f"vinp_{ch}")[m_p]
                        - inns[m_p] * get_i(b2, f"vinn_{ch}")[m_p]
                    )
                    dyn_in_pwr_vals.append(float(_trapezoid(p_inst, tp) / (tp[-1] - tp[0])))

                # Dual-overdrive dispersion (30 mV OD vs 100 mV OD at Vcm_md)
                inpd = get_v(b2, "inp_dp_s")
                outd = get_v(b2, "out_dp")
                vcm_m = 0.50 * vdd
                d30_ir, _ = crossings(t2, inpd, vcm_m, 299.5e-6, 300.5e-6)
                d30_or, d30_or_f = crossings(t2, outd, vcm_m, 299.5e-6, 580.0e-6)
                _, d30_if = crossings(t2, inpd, vcm_m, 599.5e-6, 600.5e-6)
                d30_of_r, d30_of = crossings(t2, outd, vcm_m, 599.5e-6, 880.0e-6)
                d100_ir, _ = crossings(t2, inpd, vcm_m, 899.5e-6, 900.5e-6)
                d100_or, d100_or_f = crossings(t2, outd, vcm_m, 899.5e-6, 1080.0e-6)
                _, d100_if = crossings(t2, inpd, vcm_m, 1099.5e-6, 1100.5e-6)
                d100_of_r, d100_of = crossings(t2, outd, vcm_m, 1099.5e-6, 1340.0e-6)
                disp_ok = (
                    len(d30_ir) == 1 and len(d30_or) == 1 and len(d30_or_f) == 0
                    and len(d30_if) == 1 and len(d30_of) == 1 and len(d30_of_r) == 0
                    and len(d100_ir) == 1 and len(d100_or) == 1 and len(d100_or_f) == 0
                    and len(d100_if) == 1 and len(d100_of) == 1 and len(d100_of_r) == 0
                )
                if disp_ok:
                    t30_r = d30_or[0] - d30_ir[0]
                    t30_f = d30_of[0] - d30_if[0]
                    t100_r = d100_or[0] - d100_ir[0]
                    t100_f = d100_of[0] - d100_if[0]
                    tpd30_max = max(t30_r, t30_f)
                    disp_val = max(abs(t30_r - t100_r), abs(t30_f - t100_f))
                else:
                    tpd30_max = float("nan")
                    disp_val = float("nan")

                # Post-startup settled quiescent current across uic cold-start bench (5 channels on VDD)
                iq_tran_max, iq_tran_location = _post_startup_current(b2)

                # ---- Bench 3: 4.0 kHz continuous RRIO toggle ----
                t3 = b3["time"]
                m_tog = (t3 >= 300e-6) & (t3 <= 1550e-6)
                tt3 = t3[m_tog]
                tog_currents = _channel_averages(b3, 300e-6, 1550e-6, ("lo", "md", "hi"))
                iq_tog = round(max(tog_currents.values()), 20)
                tog_sw_min = 1e9
                tog_duty_min, tog_duty_max = 1e9, -1e9
                tog_cycles_ok = True
                for ch in ("lo", "md", "hi"):
                    ov = get_v(b3, f"out_{ch}")
                    timing = _toggle_cycles(t3, ov, vdd, 300e-6, 1550e-6)
                    if timing is None:
                        tog_cycles_ok = False
                    else:
                        sw, duty_lo, duty_hi = timing
                        tog_sw_min = min(tog_sw_min, sw)
                        tog_duty_min = min(tog_duty_min, duty_lo)
                        tog_duty_max = max(tog_duty_max, duty_hi)
                    p_tog_in = (
                        -get_v(b3, f"inp_{ch}_s")[m_tog] * get_i(b3, f"vinp_{ch}")[m_tog]
                        - get_v(b3, f"inn_{ch}_s")[m_tog] * get_i(b3, f"vinn_{ch}")[m_tog]
                    )
                    dyn_in_pwr_vals.append(float(_trapezoid(p_tog_in, tt3) / (tt3[-1] - tt3[0])))

                # ---- Bench 4a: Quasi-DC slow hysteresis + offset ramp (5 mV/ms) + active IQ_ramp ----
                t4a = b4a["time"]
                iq_ramp = _channel_current(b4a, 1e-3, 42e-3, ("lo", "md", "hi"))
                hyst_min, hyst_max = 1e9, -1e9
                vos_max = 0.0
                mono_ok = True
                for ch, vcm in (("lo", 0.05 * vdd), ("md", 0.50 * vdd), ("hi", 0.95 * vdd)):
                    inps = get_v(b4a, f"inp_{ch}_s")
                    outv = get_v(b4a, f"out_{ch}")
                    r_up, f_up = crossings(t4a, outv, 0.5 * vdd, 1e-3, 21.5e-3)
                    r_dn, f_dn = crossings(t4a, outv, 0.5 * vdd, 22e-3, 42.5e-3)
                    if len(r_up) != 1 or len(f_up) != 0 or len(f_dn) != 1 or len(r_dn) != 0:
                        mono_ok = False
                    else:
                        vtp = float(np.interp(r_up[0], t4a, inps))
                        vtn = float(np.interp(f_dn[0], t4a, inps))
                        hyst = vtp - vtn
                        vos = abs(0.5 * (vtp + vtn) - vcm)
                        hyst_min = min(hyst_min, hyst)
                        hyst_max = max(hyst_max, hyst)
                        vos_max = max(vos_max, vos)

                # ---- Bench 4b: 2 ms static deadband dwell + 20 kHz +/-1.5 mV noise burst + active IQ_dwell ----
                t4b = b4b["time"]
                out_dwh = get_v(b4b, "out_dwh")
                out_dwl = get_v(b4b, "out_dwl")
                # The input reaches the deadband at 301 us. Only current
                # averaging starts at 400 us per the public definition.
                dwell_lo_max, dwell_hi_min, _, _ = rail_extrema(t4b, out_dwl, out_dwh, 301e-6, 3301e-6, vdd)
                iq_dwell = _channel_current(b4b, 400e-6, 3300e-6, ("h", "l"))

                # ---- Bench 4c: 100.0 s DC bistability hold across all 3 Vcm + IQ_hold ----
                t4c = b4c["time"]
                iq_hold = _channel_current(b4c, 10., 100., ("loh", "lol", "mdh", "mdl", "hih", "hil"))
                hold_hi_min = 1e9
                hold_lo_max = -1e9
                for ch in ("lo", "md", "hi"):
                    oh = get_v(b4c, f"out_{ch}_h")
                    ol = get_v(b4c, f"out_{ch}_l")
                    lo, hi, _, _ = rail_extrema(t4c, ol, oh, 10., 100., vdd)
                    hold_hi_min = min(hold_hi_min, hi)
                    hold_lo_max = max(hold_lo_max, lo)

                # ---- 01v8 Safe Operating Area across all 6 static and transient decks ----
                soa_vmin = 1e9
                soa_vmax = -1e9
                soa_span = 0.0
                for raw_blk in (op1, b2, b3, b4a, b4b, b4c):
                    bn_min, bn_max, bn_span = soa_bounds(raw_blk)
                    soa_vmin = min(soa_vmin, bn_min)
                    soa_vmax = max(soa_vmax, bn_max)
                    soa_span = max(soa_span, bn_span)

                res.update({
                    "rrio_edges_ok": rrio_edges_ok,
                    "tpd_min_s": min(tpd_vals) if tpd_vals else float("nan"),
                    "tpd_max_s": max(tpd_vals) if tpd_vals else float("nan"),
                    "skew_max_s": max(skew_vals) if skew_vals else float("nan"),
                    "disp_ok": disp_ok,
                    "tpd30_max_s": tpd30_max,
                    "disp_max_s": disp_val,
                    "tog_cycles_ok": tog_cycles_ok,
                    "tog_sw_min": tog_sw_min,
                    "tog_duty_min": tog_duty_min,
                    "tog_duty_max": tog_duty_max,
                    "iq_tog_a": iq_tog,
                    "iq_tog_detail": ", ".join(f"{ch}={v*1e9:.3f}" for ch, v in tog_currents.items()),
                    "mono_ok": mono_ok,
                    "hyst_min_v": hyst_min if mono_ok else float("nan"),
                    "hyst_max_v": hyst_max if mono_ok else float("nan"),
                    "vos_max_v": vos_max if mono_ok else float("nan"),
                    "dwell_lo_max": dwell_lo_max,
                    "dwell_hi_min": dwell_hi_min,
                    "hold_lo_max": hold_lo_max,
                    "hold_hi_min": hold_hi_min,
                    "voh_drop_v": voh_drop,
                    "vol_v": vol_val,
                    "dc_rail_ok": dc_rail_ok,
                    "settled_low_min": settled_low_min,
                    "settled_low_max": settled_low_max,
                    "settled_high_min": settled_high_min,
                    "settled_high_max": settled_high_max,
                    "overshoot_max": overshoot_max,
                    "edge_max_s": max(edge_vals) if edge_vals else float("nan"),
                    "iq_dc_max_a": iq_dc_max,
                    "iq_tran_max_a": iq_tran_max,
                    "iq_tran_location": iq_tran_location,
                    "iq_ramp_a": iq_ramp,
                    "iq_dwell_a": iq_dwell,
                    "iq_hold_a": iq_hold,
                    "soa_vmin_v": soa_vmin,
                    "soa_vmax_v": soa_vmax,
                    "soa_span_v": soa_span,
                    "p_static_min_w": p_static_min,
                    "p_static_max_over_lim": p_static_max / (vdd * IQ_MAX_PVT_A),
                    "ibias_max_a": ibias_max,
                    "dyn_in_pwr_max_w": max(dyn_in_pwr_vals) if dyn_in_pwr_vals else float("nan"),
                    "kb_max_v": max(kb_vals) if kb_vals else float("nan"),
                })
                results.append(res)
    except Exception as exc:
        if len(results) == len(TEMPS):
            raise
        # A deck runs all three temperatures. Its timeout cannot identify which one failed.
        group = f"{corner}_{vdd:.2f}V"
        for temp in TEMPS[len(results):]:
            results.append({"tag": f"{group}_{temp}C", "vdd": vdd, "temp": temp,
                            "ok": False, "err": str(exc)})
    return results


def eval_mc_seed(seed: int) -> dict[str, object]:
    """Run one Sky130 tt_mm Monte Carlo mismatch seed at 0.90 V, 27 C, Vcm = 0.45 V."""
    tok = {"MODEL_LIB": MODEL_LIB, "DUT_FILE": DUT_FILE, "SEED": seed}
    try:
        with tempfile.TemporaryDirectory(prefix=f"npmc-{seed}-") as td:
            work = Path(td)
            (work / ".spiceinit").write_text(SPICEINIT)
            raw = run_deck("tb_offset_mc.spi", tok, work, ("mc.raw",))["mc.raw"]
            th = raw["time"]
            vi = get_v(raw, "inp_s")
            vo = get_v(raw, "out")
            ru, fu = crossings(th, vo, 0.45, 1e-3, 25.5e-3)
            rd, fd = crossings(th, vo, 0.45, 26e-3, 50.5e-3)
            if len(ru) != 1 or len(fu) != 0 or len(fd) != 1 or len(rd) != 0:
                return {"seed": seed, "ok": False, "err": f"non-monotonic MC crossings ({len(ru)},{len(fu)},{len(rd)},{len(fd)})"}
            vtp = float(np.interp(ru[0], th, vi))
            vtn = float(np.interp(fd[0], th, vi))
            return {
                "seed": seed,
                "ok": True,
                "hyst_v": vtp - vtn,
                "vos_v": 0.5 * (vtp + vtn) - 0.45,
                "err": "",
            }
    except Exception as exc:
        return {"seed": seed, "ok": False, "err": str(exc)}


def finite(x: object) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))


def _specialize_parameterized_subckts(circuit_text: str) -> str | None:
    """Specialize parameterized local .subckt definitions into concrete parameter-free subcircuits
    with resolved numeric leaf parameters, or return None when no parameterized helpers exist."""
    logical: list[str] = []
    for raw in circuit_text.splitlines():
        ln = re.split(r"(?:^|(?<=\s))\$", raw.split(";", 1)[0], maxsplit=1)[0].strip()
        if not ln or ln.startswith("*"):
            continue
        if ln.startswith("+") and logical:
            logical[-1] += " " + ln[1:].strip()
        else:
            logical.append(ln)
    logical = [re.sub(r"\s*=\s*", "=", ln) for ln in logical]

    def _x_parts(words: list[str]) -> tuple[list[str], str]:
        plain = []
        for w in words[1:]:
            if "=" in w or w.lower() == "params:":
                break
            plain.append(w)
        return (plain[:-1], plain[-1].lower()) if plain else ([], "")

    sub_defs: dict[str, dict] = {}
    sub_order: list[str] = []
    top_other: list[str] = []
    current: str | None = None
    has_any_param = False

    for line in logical:
        words = line.split()
        if not words:
            continue
        low = words[0].lower()
        if low == ".subckt" and len(words) >= 2:
            orig_name = words[1]
            name = orig_name.lower()
            pins: list[str] = []
            defaults: dict[str, str] = {}
            in_params = False
            for w in words[2:]:
                if w.lower() == "params:":
                    in_params = True
                    continue
                if "=" in w:
                    in_params = True
                    k, v = w.split("=", 1)
                    defaults[k.lower()] = v
                elif not in_params:
                    pins.append(w)
            has_hdr = bool(defaults) or in_params
            if has_hdr:
                has_any_param = True
            current = name
            sub_defs[name] = {
                "orig_name": orig_name,
                "pins": pins,
                "defaults": defaults,
                "has_header_params": has_hdr,
                "lines": [],
            }
            sub_order.append(name)
        elif low == ".ends":
            current = None
        elif current is not None:
            sub_defs[current]["lines"].append(words)
        else:
            top_other.append(line)

    if not has_any_param:
        for sc in sub_defs.values():
            for words in sc["lines"]:
                if words[0][0] in "xX":
                    nodes, target = _x_parts(words)
                    if target in sub_defs:
                        tail = words[1 + len(nodes) + 1:]
                        if any(t.lower() == "params:" or ("=" in t and t.split("=", 1)[0].lower() not in ("m", "mult")) for t in tail):
                            has_any_param = True
                            break
            if has_any_param:
                break
    if not has_any_param:
        return None

    used_names: set[str] = set(sub_defs.keys())
    spec_map: dict[tuple[str, tuple[tuple[str, str], ...]], str] = {}
    spec_counter: dict[str, int] = {}
    emitted_blocks: list[list[str]] = []

    def alloc_name(base_low: str) -> str:
        idx = spec_counter.get(base_low, 0) + 1
        cand = f"{base_low}__p{idx}"
        while cand in used_names:
            idx += 1
            cand = f"{base_low}__p{idx}"
        spec_counter[base_low] = idx
        used_names.add(cand)
        return cand

    def sub_leaf(words: list[str], env: dict[str, str]) -> str:
        if not env:
            return " ".join(words)
        out_w = [words[0]]
        for tok in words[1:]:
            if "=" in tok:
                k, v = tok.split("=", 1)
                out_w.append(f"{k}={_resolve_param(v, env)}")
            else:
                out_w.append(tok)
        return " ".join(out_w)

    def specialize(name: str, env: dict[str, str], keep_orig: bool, stack: tuple[str, ...]) -> str:
        env_key = tuple(sorted(env.items()))
        ckey = (name, env_key)
        if ckey in spec_map:
            return spec_map[ckey]
        sc = sub_defs[name]
        emit_name = sc["orig_name"] if keep_orig else alloc_name(name)
        spec_map[ckey] = emit_name
        if name in stack or len(stack) > 32:
            return emit_name
        body_out: list[str] = []
        for words in sc["lines"]:
            if words[0][0] in "xX":
                nodes, target = _x_parts(words)
                if target in sub_defs:
                    tail_tokens = words[1 + len(nodes) + 1:]
                    raw_kv = {
                        tok.split("=", 1)[0].lower(): tok.split("=", 1)[1]
                        for tok in tail_tokens if "=" in tok
                    }
                    res_kv = {k: _resolve_param(v, env) for k, v in raw_kv.items()}
                    child_sc = sub_defs[target]
                    child_env = dict(child_sc["defaults"])
                    for k, rv in res_kv.items():
                        if k in child_env:
                            child_env[k] = rv
                    if child_sc["has_header_params"] or child_env:
                        concrete = specialize(target, child_env, False, stack + (name,))
                    else:
                        concrete = specialize(target, {}, True, stack + (name,))
                    keep_tail = []
                    if "m" in res_kv:
                        keep_tail.append(f"m={res_kv['m']}")
                    if "mult" in res_kv:
                        keep_tail.append(f"mult={res_kv['mult']}")
                    body_out.append(" ".join([words[0], *nodes, concrete, *keep_tail]))
                    continue
            body_out.append(sub_leaf(words, env))
        header = " ".join([".subckt", emit_name, *sc["pins"]])
        emitted_blocks.append([header, *body_out, f".ends {emit_name}"])
        return emit_name

    for name in sub_order:
        if not sub_defs[name]["has_header_params"]:
            specialize(name, {}, True, ())

    out_lines: list[str] = list(top_other)
    for blk in emitted_blocks:
        out_lines.extend(blk)
    return "\n".join(out_lines) + "\n"


def _inject_diffusion_and_mult(src: Path, dst: Path) -> Path:
    """Inject minimum xschem SKY130 drawn diffusion geometry (ad/as/pd/ps) and mult=m on every PDK MOS."""
    DIFF_UM = 0.29
    SCALE = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}
    NUM_RE = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)(meg|[tgkmunpf])?[a-z]*$", re.I)

    def _num(tok: str) -> float | None:
        m = NUM_RE.match(tok.strip())
        if not m:
            return None
        v = float(m.group(1)) * SCALE.get((m.group(2) or "").lower(), 1.0)
        return v * 1e6 if (m.group(2) and m.group(2).lower() in ("u", "n", "m")) else v

    raw_text = src.read_text(errors="replace")
    specialized = _specialize_parameterized_subckts(raw_text)
    raw_lines = (specialized if specialized is not None else raw_text).splitlines()
    groups: list[list[str]] = []
    for ln in raw_lines:
        if ln.lstrip().startswith("+") and groups and not groups[-1][0].lstrip().startswith("*"):
            groups[-1].append(ln)
        else:
            groups.append([ln])
    out: list[str] = []
    for grp in groups:
        if grp[0].lstrip().startswith("*") or not grp[0].strip():
            out.extend(grp)
            continue
        joined = grp[0].strip() + "".join(" " + g.lstrip()[1:].strip() for g in grp[1:])
        code = joined.split(";")[0].strip()
        if code and code[0] in "xX":
            words = re.sub(r"\s*=\s*", "=", code).split()
            pos = []
            for w in words[1:]:
                if "=" in w or w.lower() == "params:":
                    break
                pos.append(w)
            target = pos[-1].lower() if pos else ""
            if target.startswith("sky130_fd_pr__") and ("nfet" in target or "pfet" in target):
                given = {w.split("=", 1)[0].lower(): w.split("=", 1)[1] for w in words[1:] if "=" in w}
                add: dict[str, str] = {}
                w = _num(given.get("w", "1"))
                nf = _num(given.get("nf", "1"))
                if w and nf and nf >= 1:
                    drains, sources, finger = int((nf + 1) / 2), int((nf + 2) / 2), w / nf
                    geom = {
                        "ad": drains * finger * DIFF_UM,
                        "as": sources * finger * DIFF_UM,
                        "pd": 2 * drains * (finger + DIFF_UM),
                        "ps": 2 * sources * (finger + DIFF_UM),
                    }
                    for k, v in geom.items():
                        if (_num(given.get(k, "")) or 0.0) < v * (1 - 1e-6):
                            add[k] = f"{v:.6g}"
                if "m" in given and "mult" not in given:
                    add["mult"] = given["m"]
                if add:
                    kept = [x for x in words if "=" not in x or x.split("=", 1)[0].lower() not in add]
                    out.append(" ".join(kept + [f"{k}={v}" for k, v in add.items()]))
                    continue
            elif target.startswith("sky130_fd_pr__") and ("res_" in target or "cap_mim_" in target):
                given = {w.split("=", 1)[0].lower(): w.split("=", 1)[1] for w in words[1:] if "=" in w}
                if "m" in given and "mult" not in given:
                    out.append(" ".join(words + [f"mult={given['m']}"]))
                    continue
        out.extend(grp)
    dst.write_text("\n".join(out) + "\n")
    return dst


def pvt_extreme(rows, key, op):
    """A non-leading NaN can be ignored by Python min/max. Check every corner first."""
    values = [r.get(key) for r in rows]
    return op(values) if values and all(finite(v) for v in values) else math.nan


def pvt_problem(rows):
    expected = {f"{c}_{v:.2f}V_{t}C" for c in PROCESS_CORNERS for v in VDD_POINTS for t in TEMPS}
    if len(rows) != len(expected) or {row.get("tag") for row in rows} != expected:
        return "incomplete or duplicate PVT conditions"
    failed = [row for row in rows if not row.get("ok")]
    if not failed:
        return None
    first = failed[0]
    groups = {row["tag"].rsplit("_", 1)[0] for row in failed}
    return (f"PVT measurements unavailable for {len(failed)}/{len(expected)} corners in {len(groups)} "
            f"process/supply groups. First group {first['tag'].rsplit('_', 1)[0]}: {first.get('err', 'unknown error')}")


def main() -> int:
    t0 = time.monotonic()
    _inject_diffusion_and_mult(Path("/app/circuit.spi"), Path(DUT_FILE))
    pv_groups = [(c, v) for c in PROCESS_CORNERS for v in VDD_POINTS]
    with concurrent.futures.ProcessPoolExecutor(max_workers=WORKERS) as ex:
        pvt_fut = [ex.submit(eval_pv_group, g) for g in pv_groups]
        mc_fut = [ex.submit(eval_mc_seed, s) for s in MC_SEEDS]
        rows = [r for f in pvt_fut for r in f.result()]
        mc_rows = [f.result() for f in mc_fut]

    specs, core_functional_ok, signoff_ok = evaluate_records(rows, mc_rows)
    power_metrics = build_power_metrics(rows)
    utils.write_rubric_results(
        specs,
        core_functional_ok=core_functional_ok,
        signoff_ok=signoff_ok,
        output=Path(os.environ.get("VERIFIER_OUT", "/logs/verifier")),
        power_metrics=power_metrics,
    )
    print(f"Signoff elapsed: {time.monotonic() - t0:.1f}s")
    return 0


def _mismatch_specs(mc_rows) -> list[dict]:
    """Build the 3 atomic mismatch MC check specs."""
    err_msg: str | None = None
    if len(mc_rows) != len(MC_SEEDS) or {row.get("seed") for row in mc_rows} != set(MC_SEEDS):
        err_msg = "incomplete or duplicate MC seeds"
    else:
        for row in mc_rows:
            if not row.get("ok"):
                err_msg = f"MC seed {row['seed']} failed: {row.get('err', 'missing measurement')}"
                break
            if not all(finite(row.get(field)) for field in ("vos_v", "hyst_v")):
                err_msg = f"missing or nonfinite MC measurement at seed {row['seed']}"
                break

    if err_msg is not None:
        return [
            {"id": "mc_vos_sigma", "group": "mismatch_mc", "weight": 4.0, "core_gated": True, "raw_passed": False, "detail": err_msg},
            {"id": "mc_vos_abs_max", "group": "mismatch_mc", "weight": 3.0, "core_gated": True, "raw_passed": False, "detail": err_msg},
            {"id": "mc_hysteresis_window", "group": "mismatch_mc", "weight": 3.0, "core_gated": True, "raw_passed": False, "detail": err_msg},
        ]

    mc_vos = np.array([float(m["vos_v"]) for m in mc_rows])
    mc_hys = np.array([float(m["hyst_v"]) for m in mc_rows])
    vos_sig = float(np.std(mc_vos, ddof=1))
    vos_abs = float(np.max(np.abs(mc_vos)))
    hys_lo = float(np.min(mc_hys))
    hys_hi = float(np.max(mc_hys))
    n = len(mc_rows)
    return [
        {
            "id": "mc_vos_sigma", "group": "mismatch_mc", "weight": 4.0, "core_gated": True,
            "raw_passed": bool(finite(vos_sig) and vos_sig <= MC_VOS_SIGMA_MAX_V),
            "detail": f"N={n} tt_mm @0.90V/27C: sigma(VOS)={vos_sig*1e3:.2f} mV <= {MC_VOS_SIGMA_MAX_V*1e3:.1f} mV",
        },
        {
            "id": "mc_vos_abs_max", "group": "mismatch_mc", "weight": 3.0, "core_gated": True,
            "raw_passed": bool(finite(vos_abs) and vos_abs <= MC_VOS_ABS_MAX_V),
            "detail": f"N={n} tt_mm @0.90V/27C: max|VOS|={vos_abs*1e3:.2f} mV <= {MC_VOS_ABS_MAX_V*1e3:.1f} mV",
        },
        {
            "id": "mc_hysteresis_window", "group": "mismatch_mc", "weight": 3.0, "core_gated": True,
            "raw_passed": bool(
                finite(hys_lo) and finite(hys_hi)
                and hys_lo >= MC_HYST_MIN_V and hys_hi <= MC_HYST_MAX_V
            ),
            "detail": (
                f"N={n} tt_mm @0.90V/27C: hyst=[{hys_lo*1e3:.2f}, {hys_hi*1e3:.2f}] mV "
                f"(limit [{MC_HYST_MIN_V*1e3:.1f}, {MC_HYST_MAX_V*1e3:.1f}] mV)"
            ),
        },
    ]


PVT_RUBRIC_TEMPLATE: tuple[tuple[str, str, float, bool], ...] = (
    ("rrio_edges_valid", "rrio_delay_rails", 4.0, False),
    ("tpd_pvt", "rrio_delay_rails", 4.5, False),
    ("tpd_27c", "rrio_delay_rails", 3.5, False),
    ("settled_transient_rails", "rrio_delay_rails", 3.0, False),
    ("transient_output_overshoot", "rrio_delay_rails", 2.0, True),
    ("output_edge_time", "rrio_delay_rails", 3.0, False),
    ("propagation_delay_skew", "skew_dispersion", 4.0, False),
    ("overdrive_dispersion", "skew_dispersion", 4.0, False),
    ("tpd_30mv_overdrive", "skew_dispersion", 3.0, False),
    ("toggle_4khz_cycles", "toggle_4khz", 3.5, False),
    ("toggle_4khz_swing", "toggle_4khz", 3.0, False),
    ("toggle_4khz_duty", "toggle_4khz", 3.0, False),
    ("toggle_4khz_active_iq", "toggle_4khz", 2.5, True),
    ("hysteresis_monotonicity", "hysteresis_chatter", 3.0, False),
    ("hysteresis_window", "hysteresis_chatter", 3.0, False),
    ("systematic_input_offset", "hysteresis_chatter", 3.0, False),
    ("deadband_dwell_low", "hysteresis_chatter", 2.0, True),
    ("deadband_dwell_high", "hysteresis_chatter", 2.0, True),
    ("hold_100s_low", "hysteresis_chatter", 2.0, True),
    ("hold_100s_high", "hysteresis_chatter", 2.0, True),
    ("dc_unloaded_rails", "output_drive", 3.0, False),
    ("voh_drop_0p9v", "output_drive", 2.0, True),
    ("voh_drop_hi_vdd", "output_drive", 2.0, True),
    ("vol_drive", "output_drive", 2.0, True),
    ("iq_dc_pvt", "quiescent_power_soa", 1.75, True),
    ("iq_tran_pvt", "quiescent_power_soa", 1.75, True),
    ("iq_ramp_pvt", "quiescent_power_soa", 1.75, True),
    ("iq_dwell_pvt", "quiescent_power_soa", 1.75, True),
    ("iq_hold_pvt", "quiescent_power_soa", 1.75, True),
    ("iq_27c", "quiescent_power_soa", 1.75, True),
    ("static_power_nonnegative", "quiescent_power_soa", 1.25, True),
    ("static_power_budget", "quiescent_power_soa", 1.25, True),
    ("soa_01v8_all_nodes", "quiescent_power_soa", 2.0, True),
    ("input_bias_current", "input_impedance", 2.0, True),
    ("input_dynamic_power", "input_impedance", 2.0, True),
    ("input_kickback_voltage", "input_impedance", 2.0, True),
)


def evaluate_records(rows, mc_rows) -> tuple[list[dict], bool, bool]:
    """Evaluate all 39 atomic checks from collected PVT and mismatch records."""
    mc_specs = _mismatch_specs(mc_rows)
    problem = pvt_problem(rows)
    if problem:
        specs = [
            {
                "id": cid, "group": grp, "weight": wt, "core_gated": gated,
                "raw_passed": False, "detail": problem,
            }
            for cid, grp, wt, gated in PVT_RUBRIC_TEMPLATE
        ] + mc_specs
        return specs, False, True

    # 1. Cold-start & RRIO delay, rails, overshoot, edge time
    rrio_edges_all = all(bool(r["rrio_edges_ok"]) for r in rows)
    tpd_mins = [float(r["tpd_min_s"]) for r in rows]
    tpd_maxs = [float(r["tpd_max_s"]) for r in rows]
    tpd_27c = [float(r["tpd_max_s"]) for r in rows if int(r["temp"]) == 27]
    sl_min = pvt_extreme(rows, "settled_low_min", min)
    sl_max = pvt_extreme(rows, "settled_low_max", max)
    sh_min = pvt_extreme(rows, "settled_high_min", min)
    sh_max = pvt_extreme(rows, "settled_high_max", max)
    ov_max = pvt_extreme(rows, "overshoot_max", max)
    edges = [float(r["edge_max_s"]) for r in rows]
    tpd_fin = all(finite(v) for v in tpd_mins + tpd_maxs)
    tpd27_fin = bool(tpd_27c) and all(finite(v) for v in tpd_27c)
    ed_fin = all(finite(v) for v in edges)
    w_tpd = max(rows, key=lambda r: float(r["tpd_max_s"]) if finite(r["tpd_max_s"]) else 1e9)
    w_ed = max(rows, key=lambda r: float(r["edge_max_s"]) if finite(r["edge_max_s"]) else 1e9)

    # 2. Skew & overdrive dispersion
    skews = [float(r["skew_max_s"]) for r in rows]
    disps = [float(r["disp_max_s"]) for r in rows]
    tpd30s = [float(r["tpd30_max_s"]) for r in rows]
    disp_all = all(bool(r["disp_ok"]) for r in rows)
    sk_fin = all(finite(v) for v in skews)
    dp_fin = all(finite(v) for v in disps)
    t30_fin = all(finite(v) for v in tpd30s)
    w_sk = max(rows, key=lambda r: float(r["skew_max_s"]) if finite(r["skew_max_s"]) else 1e9)
    w_dp = max(rows, key=lambda r: float(r["disp_max_s"]) if finite(r["disp_max_s"]) else 1e9)

    # 3. 4 kHz continuous RRIO toggle
    tog_ok_all = all(bool(r["tog_cycles_ok"]) for r in rows)
    sws = [float(r["tog_sw_min"]) for r in rows]
    dmins = [float(r["tog_duty_min"]) for r in rows]
    dmaxs = [float(r["tog_duty_max"]) for r in rows]
    iqtogs = [float(r["iq_tog_a"]) for r in rows]
    sw_fin = all(finite(v) for v in sws)
    duty_fin = all(finite(v) for v in dmins + dmaxs)
    iqtog_fin = all(finite(v) for v in iqtogs)
    w_sw = min(rows, key=lambda r: float(r["tog_sw_min"]) if finite(r["tog_sw_min"]) else -1e9)
    w_iqt = max(rows, key=lambda r: float(r["iq_tog_a"]) if finite(r["iq_tog_a"]) else 1e9)

    # 4. Quasi-DC hysteresis, offset, dwell & 100s hold
    mono_all = all(bool(r["mono_ok"]) for r in rows)
    hmins = [float(r["hyst_min_v"]) for r in rows]
    hmaxs = [float(r["hyst_max_v"]) for r in rows]
    voss = [float(r["vos_max_v"]) for r in rows]
    dw_lo = [float(r["dwell_lo_max"]) for r in rows]
    dw_hi = [float(r["dwell_hi_min"]) for r in rows]
    hd_lo = [float(r["hold_lo_max"]) for r in rows]
    hd_hi = [float(r["hold_hi_min"]) for r in rows]
    hyst_fin = all(finite(v) for v in hmins + hmaxs)
    vos_fin = all(finite(v) for v in voss)
    dw_lo_fin = all(finite(v) for v in dw_lo)
    dw_hi_fin = all(finite(v) for v in dw_hi)
    hd_lo_fin = all(finite(v) for v in hd_lo)
    hd_hi_fin = all(finite(v) for v in hd_hi)
    w_hmin = min(rows, key=lambda r: float(r["hyst_min_v"]) if finite(r["hyst_min_v"]) else -1e9)
    w_hmax = max(rows, key=lambda r: float(r["hyst_max_v"]) if finite(r["hyst_max_v"]) else 1e9)
    w_vos = max(rows, key=lambda r: float(r["vos_max_v"]) if finite(r["vos_max_v"]) else 1e9)

    # 5. Output drive
    voh_0p9 = [float(r["voh_drop_v"]) for r in rows if float(r["vdd"]) < 1.0]
    voh_hi = [float(r["voh_drop_v"]) for r in rows if float(r["vdd"]) >= 1.0]
    vols = [float(r["vol_v"]) for r in rows]
    dc_rail_all = all(bool(r["dc_rail_ok"]) for r in rows)
    voh0_fin = bool(voh_0p9) and all(finite(v) for v in voh_0p9)
    vohh_fin = bool(voh_hi) and all(finite(v) for v in voh_hi)
    vol_fin = all(finite(v) for v in vols)
    w_voh0 = max((r for r in rows if float(r["vdd"]) < 1.0), key=lambda r: float(r["voh_drop_v"]) if finite(r["voh_drop_v"]) else 1e9)
    w_vohh = max((r for r in rows if float(r["vdd"]) >= 1.0), key=lambda r: float(r["voh_drop_v"]) if finite(r["voh_drop_v"]) else 1e9)

    # 6. Quiescent & active current + 01v8 SOA
    iq_dcs = [float(r["iq_dc_max_a"]) for r in rows]
    iq_trans = [float(r["iq_tran_max_a"]) for r in rows]
    iq_ramps = [float(r["iq_ramp_a"]) for r in rows]
    iq_dwells = [float(r["iq_dwell_a"]) for r in rows]
    iq_holds = [float(r["iq_hold_a"]) for r in rows]
    iq_dc_fin = all(finite(v) for v in iq_dcs)
    iq_tr_fin = all(finite(v) for v in iq_trans)
    iq_rmp_fin = all(finite(v) for v in iq_ramps)
    iq_dw_fin = all(finite(v) for v in iq_dwells)
    iq_hd_fin = all(finite(v) for v in iq_holds)
    iq_all_fin = iq_dc_fin and iq_tr_fin and iq_rmp_fin and iq_dw_fin and iq_hd_fin

    def worst_iq(points):
        return max(
            ((float(row[key]) if finite(row[key]) else 1e9, row, bench) for row in points for bench, key in (
                ("dc", "iq_dc_max_a"), ("tran", "iq_tran_max_a"), ("ramp", "iq_ramp_a"),
                ("dwell", "iq_dwell_a"), ("hold", "iq_hold_a"),
            )),
            key=lambda item: item[0],
        )

    def location(row, bench):
        detail = f" {row.get('iq_tran_location', '')}" if bench == "tran" else ""
        return f"{row['tag']} {bench}{detail}"

    iq_27c, w_27c, bench_27c = worst_iq(r for r in rows if int(r["temp"]) == 27)
    w_dc = max(rows, key=lambda r: float(r["iq_dc_max_a"]) if finite(r["iq_dc_max_a"]) else 1e9)
    w_tr = max(rows, key=lambda r: float(r["iq_tran_max_a"]) if finite(r["iq_tran_max_a"]) else 1e9)
    w_rmp = max(rows, key=lambda r: float(r["iq_ramp_a"]) if finite(r["iq_ramp_a"]) else 1e9)
    w_dw = max(rows, key=lambda r: float(r["iq_dwell_a"]) if finite(r["iq_dwell_a"]) else 1e9)
    w_hd = max(rows, key=lambda r: float(r["iq_hold_a"]) if finite(r["iq_hold_a"]) else 1e9)

    pmins = [float(r["p_static_min_w"]) for r in rows]
    pratios = [float(r["p_static_max_over_lim"]) for r in rows]
    pmin_fin = all(finite(v) for v in pmins)
    pr_fin = all(finite(v) for v in pratios)
    soa_vmins = [float(r["soa_vmin_v"]) for r in rows]
    soa_vmaxs = [float(r["soa_vmax_v"]) for r in rows]
    soa_spans = [float(r["soa_span_v"]) for r in rows]
    soa_fin = all(finite(v) for v in soa_vmins + soa_vmaxs + soa_spans)
    soa_ok = (
        soa_fin
        and min(soa_vmins) >= SOA_VMIN_V
        and max(soa_vmaxs) <= SOA_VMAX_V
        and max(soa_spans) <= SOA_SPAN_MAX_V
    )
    w_soa = max(
        rows,
        key=lambda r: max(float(r["soa_vmax_v"]), float(r["soa_span_v"]), -float(r["soa_vmin_v"]))
        if all(finite(r[k]) for k in ("soa_vmax_v", "soa_span_v", "soa_vmin_v")) else 1e9,
    )

    # 7. Input impedance
    ibs = [float(r["ibias_max_a"]) for r in rows]
    dpwrs = [float(r["dyn_in_pwr_max_w"]) for r in rows]
    kbs = [float(r["kb_max_v"]) for r in rows]
    ib_fin = all(finite(v) for v in ibs)
    dpwr_fin = all(finite(v) for v in dpwrs)
    kb_fin = all(finite(v) for v in kbs)
    w_ib = max(rows, key=lambda r: float(r["ibias_max_a"]) if finite(r["ibias_max_a"]) else 1e9)
    w_kb = max(rows, key=lambda r: float(r["kb_max_v"]) if finite(r["kb_max_v"]) else 1e9)

    results_by_id: dict[str, tuple[bool, str]] = {
        "rrio_edges_valid": (
            rrio_edges_all,
            f"edges_ok={rrio_edges_all} across {len(rows)} corners",
        ),
        "tpd_pvt": (
            rrio_edges_all and tpd_fin and min(tpd_mins) >= TPD_MIN_S and max(tpd_maxs) <= TPD_MAX_PVT_S,
            f"tpd_pvt=[{min(tpd_mins)*1e6:.2f}, {max(tpd_maxs)*1e6:.2f}] us "
            f"(limit [{TPD_MIN_S*1e6:.4g}, {TPD_MAX_PVT_S*1e6:.0f}] us, worst@{w_tpd['tag']})"
            if tpd_fin else f"missing/invalid cold-start or RRIO transitions (e.g. @{w_tpd['tag']})",
        ),
        "tpd_27c": (
            rrio_edges_all and tpd27_fin and max(tpd_27c) <= TPD_MAX_27C_S,
            f"tpd_27C<={max(tpd_27c)*1e6:.2f} us (<= {TPD_MAX_27C_S*1e6:.0f} us)"
            if tpd27_fin else "missing/invalid 27C propagation delay",
        ),
        "settled_transient_rails": (
            all(finite(v) for v in (sl_min, sl_max, sh_min, sh_max))
            and SETTLED_LOW_MIN_FRAC <= sl_min <= sl_max <= SETTLED_LOW_MAX_FRAC
            and SETTLED_HIGH_MIN_FRAC <= sh_min <= sh_max <= SETTLED_HIGH_MAX_FRAC,
            f"rails=[{sl_min:.3f}..{sl_max:.3f}, {sh_min:.3f}..{sh_max:.3f}]",
        ),
        "transient_output_overshoot": (
            finite(ov_max) and ov_max <= OVERSHOOT_MAX_FRAC,
            f"ov={ov_max*100:.1f}% <= {OVERSHOOT_MAX_FRAC*100:.1f}%",
        ),
        "output_edge_time": (
            rrio_edges_all and ed_fin and max(edges) <= EDGE_MAX_S,
            f"max_edge={max(edges)*1e6:.2f} us <= {EDGE_MAX_S*1e6:.1f} us (@{w_ed['tag']})"
            if ed_fin else "missing/invalid output edge time",
        ),
        "propagation_delay_skew": (
            rrio_edges_all and sk_fin and max(skews) <= SKEW_MAX_S,
            f"max_skew={max(skews)*1e6:.2f} us <= {SKEW_MAX_S*1e6:.0f} us (@{w_sk['tag']})"
            if sk_fin else "missing/invalid delay skew",
        ),
        "overdrive_dispersion": (
            disp_all and dp_fin and max(disps) <= DISP_MAX_S,
            f"max_disp={max(disps)*1e6:.2f} us <= {DISP_MAX_S*1e6:.0f} us (@{w_dp['tag']})"
            if dp_fin else f"missing/invalid overdrive dispersion (disp_all={disp_all})",
        ),
        "tpd_30mv_overdrive": (
            disp_all and t30_fin and max(tpd30s) <= TPD30_MAX_S,
            f"tpd_30mV<={max(tpd30s)*1e6:.2f} us <= {TPD30_MAX_S*1e6:.0f} us"
            if t30_fin else f"missing/invalid 30mV overdrive delay (disp_all={disp_all})",
        ),
        "toggle_4khz_cycles": (
            tog_ok_all,
            f"cycles_ok={tog_ok_all} (expected {TOGGLE_EXPECTED_CYCLES} cycles across {len(rows)} corners)",
        ),
        "toggle_4khz_swing": (
            tog_ok_all and sw_fin and min(sws) >= TOGGLE_SWING_MIN_FRAC,
            f"min_swing={min(sws):.3f}*VDD >= {TOGGLE_SWING_MIN_FRAC:.2f} (@{w_sw['tag']})"
            if sw_fin else "missing/invalid 4 kHz toggle swing",
        ),
        "toggle_4khz_duty": (
            tog_ok_all and duty_fin and min(dmins) >= TOGGLE_DUTY_MIN and max(dmaxs) <= TOGGLE_DUTY_MAX,
            f"duty=[{min(dmins):.3f}, {max(dmaxs):.3f}] in [{TOGGLE_DUTY_MIN:.2f}, {TOGGLE_DUTY_MAX:.2f}]"
            if duty_fin else "missing/invalid 4 kHz toggle duty",
        ),
        "toggle_4khz_active_iq": (
            iqtog_fin and max(iqtogs) <= IQ_TOG_MAX_A,
            f"max_IQ_tog={max(iqtogs)*1e9:.1f} nA <= {IQ_TOG_MAX_A*1e9:.0f} nA (@{w_iqt['tag']}); "
            f"300-1550 us branch means (nA): {w_iqt.get('iq_tog_detail', '')}"
            if iqtog_fin else "missing/invalid 4 kHz active IQ",
        ),
        "hysteresis_monotonicity": (
            mono_all,
            f"mono={mono_all} across {len(rows)} corners",
        ),
        "hysteresis_window": (
            mono_all and hyst_fin and min(hmins) >= HYST_MIN_V and max(hmaxs) <= HYST_MAX_V,
            f"hyst=[{min(hmins)*1e3:.2f}, {max(hmaxs)*1e3:.2f}] mV in "
            f"[{HYST_MIN_V*1e3:.1f}, {HYST_MAX_V*1e3:.1f}] mV (min@{w_hmin['tag']}, max@{w_hmax['tag']})"
            if hyst_fin else f"missing/invalid hysteresis window (mono={mono_all})",
        ),
        "systematic_input_offset": (
            mono_all and vos_fin and max(voss) <= VOS_SYS_MAX_V,
            f"|VOS_sys|<={max(voss)*1e3:.2f} mV <= {VOS_SYS_MAX_V*1e3:.1f} mV (@{w_vos['tag']})"
            if vos_fin else f"missing/invalid systematic offset (mono={mono_all})",
        ),
        "deadband_dwell_low": (
            dw_lo_fin and max(dw_lo) <= DWELL_LOW_MAX_FRAC,
            f"dwell_lo_max={max(dw_lo):.3f} <= {DWELL_LOW_MAX_FRAC:.2f}" if dw_lo_fin else "missing/invalid dwell low",
        ),
        "deadband_dwell_high": (
            dw_hi_fin and min(dw_hi) >= DWELL_HIGH_MIN_FRAC,
            f"dwell_hi_min={min(dw_hi):.3f} >= {DWELL_HIGH_MIN_FRAC:.2f}" if dw_hi_fin else "missing/invalid dwell high",
        ),
        "hold_100s_low": (
            hd_lo_fin and max(hd_lo) <= DWELL_LOW_MAX_FRAC,
            f"hold100s_lo_max={max(hd_lo):.3f} <= {DWELL_LOW_MAX_FRAC:.2f}" if hd_lo_fin else "missing/invalid 100s hold low",
        ),
        "hold_100s_high": (
            hd_hi_fin and min(hd_hi) >= DWELL_HIGH_MIN_FRAC,
            f"hold100s_hi_min={min(hd_hi):.3f} >= {DWELL_HIGH_MIN_FRAC:.2f}" if hd_hi_fin else "missing/invalid 100s hold high",
        ),
        "dc_unloaded_rails": (
            dc_rail_all,
            f"dc_rail={dc_rail_all} across {len(rows)} corners",
        ),
        "voh_drop_0p9v": (
            voh0_fin and max(voh_0p9) <= VOH_DROP_0P9_MAX_V,
            f"dVOH@0.9V(15uA)={max(voh_0p9)*1e3:.1f} mV <= {VOH_DROP_0P9_MAX_V*1e3:.0f} mV (@{w_voh0['tag']})"
            if voh0_fin else "missing/invalid 0.9V VOH drop",
        ),
        "voh_drop_hi_vdd": (
            vohh_fin and max(voh_hi) <= VOH_DROP_HI_MAX_V,
            f"dVOH@>=1.2V(50uA)={max(voh_hi)*1e3:.1f} mV <= {VOH_DROP_HI_MAX_V*1e3:.0f} mV (@{w_vohh['tag']})"
            if vohh_fin else "missing/invalid >=1.2V VOH drop",
        ),
        "vol_drive": (
            vol_fin and max(vols) <= VOL_MAX_V,
            f"VOL={max(vols)*1e3:.1f} mV <= {VOL_MAX_V*1e3:.0f} mV" if vol_fin else "missing/invalid VOL",
        ),
        "iq_dc_pvt": (
            iq_dc_fin and max(iq_dcs) <= IQ_MAX_PVT_A,
            f"max_IQ={max(iq_dcs)*1e9:.1f} nA <= {IQ_MAX_PVT_A*1e9:.0f} nA (@{location(w_dc, 'dc')})"
            if iq_dc_fin else "missing/invalid DC IQ",
        ),
        "iq_tran_pvt": (
            iq_tr_fin and max(iq_trans) <= IQ_MAX_PVT_A,
            f"max_IQ={max(iq_trans)*1e9:.1f} nA <= {IQ_MAX_PVT_A*1e9:.0f} nA (@{location(w_tr, 'tran')})"
            if iq_tr_fin else "missing/invalid transient IQ",
        ),
        "iq_ramp_pvt": (
            iq_rmp_fin and max(iq_ramps) <= IQ_MAX_PVT_A,
            f"max_IQ={max(iq_ramps)*1e9:.1f} nA <= {IQ_MAX_PVT_A*1e9:.0f} nA (@{location(w_rmp, 'ramp')})"
            if iq_rmp_fin else "missing/invalid ramp IQ",
        ),
        "iq_dwell_pvt": (
            iq_dw_fin and max(iq_dwells) <= IQ_MAX_PVT_A,
            f"max_IQ={max(iq_dwells)*1e9:.1f} nA <= {IQ_MAX_PVT_A*1e9:.0f} nA (@{location(w_dw, 'dwell')})"
            if iq_dw_fin else "missing/invalid dwell IQ",
        ),
        "iq_hold_pvt": (
            iq_hd_fin and max(iq_holds) <= IQ_MAX_PVT_A,
            f"max_IQ={max(iq_holds)*1e9:.1f} nA <= {IQ_MAX_PVT_A*1e9:.0f} nA (@{location(w_hd, 'hold')})"
            if iq_hd_fin else "missing/invalid 100s hold IQ",
        ),
        "iq_27c": (
            iq_all_fin and iq_27c <= IQ_MAX_27C_A,
            f"max_IQ_27C={iq_27c*1e9:.1f} nA <= {IQ_MAX_27C_A*1e9:.0f} nA (@{location(w_27c, bench_27c)})"
            if iq_all_fin else "missing/invalid 27C IQ",
        ),
        "static_power_nonnegative": (
            pmin_fin and min(pmins) >= 0.0,
            f"P_static_min={min(pmins)*1e9:.1f} nW >= 0" if pmin_fin else "missing/invalid static power",
        ),
        "static_power_budget": (
            pr_fin and max(pratios) <= 1.0,
            f"max(P/P_lim)={max(pratios):.3f} <= 1.0" if pr_fin else "missing/invalid static power ratio",
        ),
        "soa_01v8_all_nodes": (
            soa_ok,
            f"SOA=[{min(soa_vmins):.3f}, {max(soa_vmaxs):.3f}] V span={max(soa_spans):.3f} V <= {SOA_SPAN_MAX_V:.2f} V (@{w_soa['tag']})"
            if soa_fin else "missing/invalid 01v8 SOA",
        ),
        "input_bias_current": (
            ib_fin and max(ibs) <= IBIAS_MAX_A,
            f"max_|I_in|={max(ibs)*1e9:.3f} nA <= {IBIAS_MAX_A*1e9:.1f} nA (@{w_ib['tag']})"
            if ib_fin else "missing/invalid input bias current",
        ),
        "input_dynamic_power": (
            dpwr_fin and max(dpwrs) <= DYN_IN_POWER_MAX_W,
            f"max_P_in_dyn={max(dpwrs)*1e9:.2f} nW <= {DYN_IN_POWER_MAX_W*1e9:.0f} nW"
            if dpwr_fin else "missing/invalid dynamic input power",
        ),
        "input_kickback_voltage": (
            kb_fin and max(kbs) <= KICKBACK_MAX_V,
            f"max_kickback={max(kbs)*1e3:.2f} mV <= {KICKBACK_MAX_V*1e3:.0f} mV (@{w_kb['tag']})"
            if kb_fin else "missing/invalid input kickback",
        ),
    }

    specs = [
        {
            "id": cid, "group": grp, "weight": wt, "core_gated": gated,
            "raw_passed": bool(results_by_id[cid][0]), "detail": results_by_id[cid][1],
        }
        for cid, grp, wt, gated in PVT_RUBRIC_TEMPLATE
    ] + mc_specs

    core_functional_ok = (rrio_edges_all or tog_ok_all) and (dc_rail_all or mono_all)
    signoff_ok = bool(soa_ok)
    return specs, core_functional_ok, signoff_ok


def build_power_metrics(rows) -> dict[str, object]:
    """Build standardized schema v1.0 power_metrics.json covering all 8 power_checks."""
    problem = pvt_problem(rows)

    def _null_entry(check: str, subcheck: str, limit: float, unit: str) -> dict[str, object]:
        return {
            "check": check,
            "subcheck": subcheck,
            "measured": None,
            "limit": float(limit),
            "mode": "lower_ratio",
            "ceiling": None,
            "unit": unit,
            "passed": False,
            "worst_case": None,
            "non_power_failure": True,
        }

    if problem:
        return {
            "schema_version": "1.0",
            "primary_power_value": None,
            "primary_power_unit": "nA",
            "checks": [
                _null_entry("iq_dc_pvt", "dc_pvt", IQ_MAX_PVT_A * 1e9, "nA"),
                _null_entry("iq_tran_pvt", "tran_pvt", IQ_MAX_PVT_A * 1e9, "nA"),
                _null_entry("iq_ramp_pvt", "ramp_pvt", IQ_MAX_PVT_A * 1e9, "nA"),
                _null_entry("iq_dwell_pvt", "dwell_pvt", IQ_MAX_PVT_A * 1e9, "nA"),
                _null_entry("iq_hold_pvt", "hold_pvt", IQ_MAX_PVT_A * 1e9, "nA"),
                _null_entry("iq_27c", "27c", IQ_MAX_27C_A * 1e9, "nA"),
                _null_entry("static_power_budget", "p_static_ratio", 1.0, "ratio"),
                _null_entry("toggle_4khz_active_iq", "toggle_4khz", IQ_TOG_MAX_A * 1e9, "nA"),
            ],
        }

    def _location(row: dict, bench: str) -> str:
        detail = f" {row.get('iq_tran_location', '')}" if bench == "tran" else ""
        return f"{row['tag']} {bench}{detail}"

    def _max_field(key: str, scale: float, limit_raw: float, bench: str | None = None):
        vals = [row.get(key) for row in rows]
        if not vals or not all(finite(v) for v in vals):
            return None, None, False, True
        worst_row = max(rows, key=lambda r: float(r[key]))
        raw_max = float(worst_row[key])
        meas = float(raw_max * scale)
        if not math.isfinite(meas):
            return None, None, False, True
        loc = _location(worst_row, bench) if bench is not None else str(worst_row["tag"])
        return meas, loc, bool(raw_max <= limit_raw), False

    iq_benches = (
        ("iq_dc_pvt", "dc_pvt", "iq_dc_max_a", "dc"),
        ("iq_tran_pvt", "tran_pvt", "iq_tran_max_a", "tran"),
        ("iq_ramp_pvt", "ramp_pvt", "iq_ramp_a", "ramp"),
        ("iq_dwell_pvt", "dwell_pvt", "iq_dwell_a", "dwell"),
        ("iq_hold_pvt", "hold_pvt", "iq_hold_a", "hold"),
    )

    pm_checks: list[dict[str, object]] = []
    pvt_iq_vals: list[float] = []
    iq_all_fin = True
    for cid, sub, key, bench in iq_benches:
        meas, loc, ok, npf = _max_field(key, 1e9, IQ_MAX_PVT_A, bench=bench)
        if npf or meas is None:
            iq_all_fin = False
        else:
            pvt_iq_vals.append(meas)
        pm_checks.append({
            "check": cid,
            "subcheck": sub,
            "measured": meas,
            "limit": float(IQ_MAX_PVT_A * 1e9),
            "mode": "lower_ratio",
            "ceiling": None,
            "unit": "nA",
            "passed": ok,
            "worst_case": loc,
            "non_power_failure": npf,
        })

    rows_27c = [r for r in rows if int(r["temp"]) == 27]
    if iq_all_fin and rows_27c:
        best_val, best_row, best_bench = max(
            (
                (float(r[key]), r, bench)
                for r in rows_27c
                for _, _, key, bench in iq_benches
            ),
            key=lambda item: item[0],
        )
        meas_27c = float(best_val * 1e9) if math.isfinite(best_val * 1e9) else None
        npf_27c = meas_27c is None
        pm_checks.append({
            "check": "iq_27c",
            "subcheck": "27c",
            "measured": meas_27c,
            "limit": float(IQ_MAX_27C_A * 1e9),
            "mode": "lower_ratio",
            "ceiling": None,
            "unit": "nA",
            "passed": bool((not npf_27c) and best_val <= IQ_MAX_27C_A),
            "worst_case": _location(best_row, best_bench) if not npf_27c else None,
            "non_power_failure": npf_27c,
        })
    else:
        pm_checks.append(_null_entry("iq_27c", "27c", IQ_MAX_27C_A * 1e9, "nA"))

    pr_meas, pr_loc, pr_ok, pr_npf = _max_field("p_static_max_over_lim", 1.0, 1.0)
    pm_checks.append({
        "check": "static_power_budget",
        "subcheck": "p_static_ratio",
        "measured": pr_meas,
        "limit": 1.0,
        "mode": "lower_ratio",
        "ceiling": None,
        "unit": "ratio",
        "passed": pr_ok,
        "worst_case": pr_loc,
        "non_power_failure": pr_npf,
    })

    tog_meas, tog_loc, tog_ok, tog_npf = _max_field("iq_tog_a", 1e9, IQ_TOG_MAX_A)
    pm_checks.append({
        "check": "toggle_4khz_active_iq",
        "subcheck": "toggle_4khz",
        "measured": tog_meas,
        "limit": float(IQ_TOG_MAX_A * 1e9),
        "mode": "lower_ratio",
        "ceiling": None,
        "unit": "nA",
        "passed": tog_ok,
        "worst_case": tog_loc,
        "non_power_failure": tog_npf,
    })

    primary_val = max(pvt_iq_vals) if (iq_all_fin and pvt_iq_vals) else None
    return {
        "schema_version": "1.0",
        "primary_power_value": primary_val,
        "primary_power_unit": "nA",
        "checks": pm_checks,
    }


if __name__ == "__main__":
    raise SystemExit(main())
