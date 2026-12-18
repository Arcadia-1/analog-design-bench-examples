#!/usr/bin/env python3
"""Closed-loop ngspice bench for the 7-bit 300 MS/s IHP SG13G2 SAR ADC.

Usage:
    run_bench.py <circuit.spi> --bin <b> --phase <deg>
                 [--corner tt|ss|ff] [--temp <C>] [--seed <N>] [--points 128|256]
                 [--jobs 4] [--threads 1] [--timeout 1800] [--work <dir>] [--json <file>]
    run_bench.py <circuit.spi> --dc <vdiff,...> [--corner tt|ss|ff] [--temp <C>] [--seed <N>]
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import numpy as np

TRAPZ = getattr(np, "trapezoid", None) or getattr(np, "trapz")

VDD = 1.5
VIN_CM = 0.75
AMP_NOM = 0.708   # -0.5 dBFS relative to 3.0 Vpp differential (seed == 0)
AMP_MM = 0.670    # -1.0 dBFS relative to 3.0 Vpp differential (seed > 0)
FS = 300e6
FCLK = 300e6
TCLK = 1.0 / FCLK
NSEG = 4
SKIP = 2
T_START0 = 7.5e-9
RS_OHM = 50.0
CMOS_VOL_MAX = 0.25
CMOS_VOH_MIN = 1.25
KCL_MAX_A = 5.0e-6
BITS = [f"D{b}" for b in range(6, -1, -1)]
POWER_SOURCES = ["VDD", "Vclk", "Vrst", "Vst", "Vinp", "Vinn"]
POWER_NODES = ["vdd", "clk_src", "rst_src", "st_src", "vinp_src", "vinn_src"]
ALL_SOURCES = POWER_SOURCES + ["Vvss"]
CAP_SECTION = {"tt": "cap_typ", "ss": "cap_wcs", "ff": "cap_bcs"}
DEFAULT_TEMP = {"tt": 27.0, "ss": 85.0, "ff": -40.0}

CAP_MM_SUBCKT = """.subckt cap_cmim_mm PLUS MINUS l=7u w=7u m=1 mm_ok=1 sf=1E-6
R1 PLUS 1 r='55m/m'
.param cap_carea_mm='agauss(1, 0.01, (mm_ok != 1 ? 0 : 1))'
C1 1 MINUS cmim_core l='l/sf' w='w/sf' m='m' scale='(1+(cap_carea_mm-1)/sqrt(m*l*w*1e12))'
.ends cap_cmim_mm
"""


def _pdk_paths() -> tuple[str, str, str, str, str]:
    pdk = os.environ.get("IHP_PDK_ROOT")
    if not pdk:
        pdk_root = os.environ.get("PDK_ROOT", "/opt/ihp/pdk")
        pdk = os.path.join(pdk_root, "ihp-sg13g2")
    else:
        pdk_root = os.environ.get("PDK_ROOT", os.path.dirname(pdk))
    std = os.path.join(pdk, "libs.ref/sg13g2_stdcell/spice/sg13g2_stdcell.spice")
    models = os.path.join(pdk, "libs.tech/ngspice/models")
    spiceinit = os.path.join(pdk, "libs.tech/ngspice/.spiceinit")
    return pdk_root, pdk, std, models, spiceinit


def _time_integral(y: np.ndarray, t: np.ndarray, mask: np.ndarray) -> tuple[float, float]:
    """Integrate y(t) over contiguous True segments of mask using trapezoidal rule."""
    idx = np.flatnonzero(mask)
    if idx.size < 2:
        return 0.0, 0.0
    splits = np.where(np.diff(idx) > 1)[0] + 1
    total_int = 0.0
    total_dur = 0.0
    for seg in np.split(idx, splits):
        if seg.size >= 2:
            total_int += float(TRAPZ(y[seg], t[seg]))
            total_dur += float(t[seg[-1]] - t[seg[0]])
    return total_int, total_dur


def _rewrite_mm_text(text: str, include_cap_def: bool) -> str:
    lines: list[str] = []
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("*"):
            continue
        if s.startswith("+") and lines:
            lines[-1] += " " + s[1:].strip()
        else:
            lines.append(s)
    out = [CAP_MM_SUBCKT] if include_cap_def else []
    for ln in lines:
        if ln[0] not in "Xx":
            out.append(ln)
            continue
        f = ln.split()
        pos = [t for t in f[1:] if "=" not in t]
        if not pos:
            out.append(ln)
            continue
        tgt = pos[-1].lower()
        if tgt in ("sg13_lv_nmos", "sg13_lv_pmos"):
            out.append(ln + " mm_ok=1")
        elif tgt == "cap_cmim":
            idx = len(f) - 1 - f[::-1].index(pos[-1])
            f[idx] = "cap_cmim_mm"
            out.append(" ".join(f) + " mm_ok=1")
        else:
            out.append(ln)
    return "\n".join(out) + "\n"


def _extract_used_stdcells(net_text: str, std_path: str) -> str:
    std_blocks: dict[str, str] = {}
    cur: str | None = None
    buf: list[str] = []
    with open(std_path, errors="replace") as fh:
        for ln in fh:
            low = ln.strip().lower()
            if re.match(r"^\.subckt(?:\s|$)", low):
                cur = low.split()[1]
                buf = [ln.rstrip("\n")]
            elif cur is not None:
                buf.append(ln.rstrip("\n"))
                if low.startswith(".ends"):
                    std_blocks[cur] = "\n".join(buf)
                    cur = None
    needed: set[str] = set()
    queue: list[str] = []
    for ln in net_text.splitlines():
        s = ln.strip()
        if not s or s.startswith(("*", ".")):
            continue
        if s.startswith("+"):
            s = s[1:].strip()
        for tok in s.split():
            tl = tok.lower()
            if tl in std_blocks and tl not in needed:
                needed.add(tl)
                queue.append(tl)
    while queue:
        cell = queue.pop()
        for ln in std_blocks[cell].splitlines():
            s = ln.strip()
            if not s or s.startswith(("*", ".")):
                continue
            for tok in s.split():
                tl = tok.lower()
                if tl in std_blocks and tl not in needed:
                    needed.add(tl)
                    queue.append(tl)
    return "\n".join(std_blocks[c] for c in sorted(needed)) + ("\n" if needed else "")


def _prepare_files(circuit: str, seed: int, work: str, std_path: str) -> list[str]:
    if seed == 0:
        return [os.path.abspath(circuit)]
    raw = open(circuit, errors="replace").read()
    files: list[str] = []
    used_std = _extract_used_stdcells(raw, std_path)
    if used_std:
        p_std = os.path.join(work, "std_mm.spice")
        with open(p_std, "w") as fh:
            fh.write(_rewrite_mm_text(used_std, False))
        files.append(p_std)
    p_adc = os.path.join(work, "adc_mm.spice")
    with open(p_adc, "w") as fh:
        fh.write(_rewrite_mm_text(raw, True))
    files.append(p_adc)
    return files


def _tb_text(
    files: list[str],
    src_p: str,
    src_n: str,
    tstop: float,
    out_csv: str,
    corner: str,
    temp: float,
    seed: int,
    std_path: str,
    models_dir: str,
) -> str:
    inc = "\n".join(f".include {f}" for f in files)
    vecs = " ".join(
        [f"v({b})" for b in ["done"] + BITS]
        + [f"i({s}) v({n})" for s, n in zip(POWER_SOURCES, POWER_NODES)]
        + ["i(Vvss)"]
    )
    mm = seed > 0
    seed_opt = f".option seed={seed}\n" if mm else ""
    mos_sec = f"mos_{corner}_mismatch" if mm else f"mos_{corner}"
    cap_sec = f"{CAP_SECTION[corner]}_mismatch" if mm else CAP_SECTION[corner]
    std_inc = "" if mm else f".include {std_path}\n"
    loads = "\n".join([f"Cl{b} {b} 0 5f" for b in BITS] + ["Cldone done 0 5f"])
    return f"""* 7-bit 300 MS/s SAR ADC closed-loop testbench
{seed_opt}.lib {models_dir}/cornerMOSlv.lib {mos_sec}
.lib {models_dir}/cornerCAP.lib {cap_sec}
.lib {models_dir}/cornerDIO.lib dio_{corner}
.temp {temp}
.option abstol=1e-12 reltol=1e-3 vntol=1e-6 method=gear klu
{std_inc}{inc}
VDD vdd 0 {VDD}
Vvss vss_dut 0 0
{src_p}
Rvinp vinp_src vinp {RS_OHM:g}
{src_n}
Rvinn vinn_src vinn {RS_OHM:g}
Vclk clk_src 0 pulse(0 {VDD} 0 0.05n 0.05n {0.15 * TCLK - 0.05e-9:.6e} {TCLK:.6e})
Rclk clk_src clk {RS_OHM:g}
Vrst rst_src 0 pwl(0 0 5.0n 0 5.1n {VDD})
Rrst rst_src rst_n {RS_OHM:g}
Vst st_src 0 pwl(0 0 {T_START0:.6e} 0 {T_START0 + 0.05e-9:.6e} {VDD})
Rst st_src start {RS_OHM:g}
Xadc vinp vinn clk rst_n start done {' '.join(BITS)} vdd vss_dut sar_adc
{loads}
.save {vecs}
.control
set filetype=ascii
set numdgt=15
tran 0.02n {tstop:.6e} uic
wrdata {out_csv} {vecs}
quit
.endc
.end
"""


def _write_spiceinit(work: str, spiceinit_src: str, threads: int) -> None:
    dst = os.path.join(work, ".spiceinit")
    txt = open(spiceinit_src).read() + f"\nset num_threads={threads}\n"
    with open(dst, "w") as fh:
        fh.write(txt)


def _run_ngspice(
    work: str,
    name: str,
    text: str,
    pdk_root: str,
    timeout: int,
    threads: int,
) -> str:
    sp = os.path.join(work, name + ".spice")
    with open(sp, "w") as fh:
        fh.write(text)
    env = dict(os.environ, OMP_NUM_THREADS=str(threads), PDK_ROOT=pdk_root, PDK="ihp-sg13g2")
    logp = os.path.join(work, name + ".log")
    with open(logp, "w") as lg:
        r = subprocess.run(
            ["ngspice", "-b", sp],
            stdout=lg,
            stderr=subprocess.STDOUT,
            env=env,
            cwd=work,
            timeout=timeout,
        )
    csv = os.path.join(work, name + ".csv")
    log = open(logp, errors="replace").read()
    if r.returncode != 0 or not os.path.exists(csv) or "simulation(s) aborted" in log:
        raise RuntimeError(f"ngspice failed for {name} (rc={r.returncode}):\n{log[-1200:]}")
    return csv


def _read_conversions(t: np.ndarray, done: np.ndarray, bits: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """Validate the full handshake before selecting the FFT record."""
    if np.any(np.diff(t) <= 0):
        raise RuntimeError("transient time must be strictly increasing")
    threshold = VDD / 2
    i = np.flatnonzero((done[:-1] <= threshold) & (done[1:] > threshold))
    frac = (threshold - done[i]) / (done[i + 1] - done[i])
    crossings = t[i] + frac * (t[i + 1] - t[i])
    early = crossings[(0.5e-9 < crossings) & (crossings < T_START0)]
    if early.size:
        raise RuntimeError(f"done pulsed before start rises at 7.5 ns: {early[:4] * 1e9} ns")
    tdone = crossings[crossings >= T_START0]
    drift = np.abs(np.diff(tdone) - TCLK)
    if np.any(drift > 0.20e-9):
        raise RuntimeError(f"done period drifted by {drift.max() * 1e9:.3f} ns (limit 0.20 ns)")

    # Never extrapolate a trailing readout beyond tstop or count it toward the required record.
    tdone = tdone[tdone + 0.25e-9 <= t[-1]]
    readout = tdone + 0.25e-9
    codes = np.zeros(tdone.size, dtype=int)
    for name, waveform in zip(BITS, bits):
        vb = np.interp(readout, t, waveform)
        bad = np.flatnonzero((CMOS_VOL_MAX < vb) & (vb < CMOS_VOH_MIN))
        if bad.size:
            k = bad[0]
            raise RuntimeError(
                f"non-CMOS output {name} = {vb[k]:.4f} V at {readout[k] * 1e9:.4f} ns"
            )
        codes = (codes << 1) | (vb > threshold)
    return codes, tdone


def _read_run(
    csv: str,
    tstop: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, np.ndarray], np.ndarray]:
    d = np.loadtxt(csv)
    os.remove(csv)
    if d.ndim != 2 or d.shape[0] < 10 or not np.isfinite(d).all():
        raise RuntimeError("non-finite or incomplete transient waveform")
    # Without wr_singlescale every vector has its own (time, value) pair.
    # Bits, currents and voltages must all refer to the same transient samples.
    nvec = 1 + len(BITS) + 2 * len(POWER_SOURCES) + 1
    if d.shape[1] != 2 * nvec:
        raise RuntimeError(f"expected {2 * nvec} wrdata columns, got {d.shape[1]}")
    t = d[:, 0]
    if not np.all(d[:, 2::2] == t[:, None]):
        raise RuntimeError("inconsistent wrdata time axes")
    if t[-1] < tstop * (1.0 - 1e-6):
        raise RuntimeError(f"transient stopped early at {t[-1]*1e9:.2f} ns < {tstop*1e9:.2f} ns")
    col = lambda i: d[:, 1 + 2 * i]
    nbits = len(BITS)
    codes, tdone = _read_conversions(t, col(0), [col(i + 1) for i in range(nbits)])
    p = {}
    i_sum = np.zeros_like(t)
    for j, s in enumerate(POWER_SOURCES):
        i_s = col(1 + nbits + 2 * j)
        v_s = col(2 + nbits + 2 * j)
        p[s] = -i_s * v_s
        i_sum = i_sum + i_s
    i_vss = col(1 + nbits + 2 * len(POWER_SOURCES))
    i_sum = i_sum + i_vss
    return codes, tdone, t, p, i_sum


def run_dc(
    circuit: str,
    vdiffs: list[float],
    corner: str = "tt",
    temp: float | None = None,
    seed: int = 0,
    jobs: int = 4,
    threads: int = 1,
    timeout: int = 1800,
    work: str | None = None,
) -> dict:
    if temp is None:
        temp = DEFAULT_TEMP[corner]
    pdk_root, _pdk, std_path, models_dir, spiceinit_src = _pdk_paths()
    tstop = T_START0 + (SKIP + 3.2) / FS
    t0 = time.monotonic()
    ctx = tempfile.TemporaryDirectory(prefix="sar7_dc_") if not work else None
    wdir = work or ctx.name
    os.makedirs(wdir, exist_ok=True)
    try:
        files = _prepare_files(circuit, seed, wdir, std_path)
        _write_spiceinit(wdir, spiceinit_src, threads)
        texts = {}
        for idx, vd in enumerate(vdiffs):
            vp, vn = VIN_CM + vd / 2.0, VIN_CM - vd / 2.0
            sp = f"Vinp vinp_src 0 dc {vp:.6f}"
            sn = f"Vinn vinn_src 0 dc {vn:.6f}"
            texts[f"dc{idx}"] = _tb_text(
                files, sp, sn, tstop, os.path.join(wdir, f"dc{idx}.csv"),
                corner, temp, seed, std_path, models_dir,
            )
        with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
            futs = {
                n: ex.submit(_run_ngspice, wdir, n, tx, pdk_root, timeout, threads)
                for n, tx in texts.items()
            }
            csvs = {n: f.result() for n, f in futs.items()}
        rows = []
        for idx, vd in enumerate(vdiffs):
            codes, _tdone, _t, _p, _isum = _read_run(csvs[f"dc{idx}"], tstop)
            if len(codes) < SKIP + 1:
                raise RuntimeError(f"dc{idx} (vdiff={vd:+.3f}V): only {len(codes)} complete readouts")
            rows.append({"vdiff": vd, "codes": [int(c) for c in codes[SKIP:]]})
        return {
            "mode": "dc",
            "corner": corner,
            "temp_c": temp,
            "seed": seed,
            "results": rows,
            "elapsed_s": round(time.monotonic() - t0, 2),
        }
    finally:
        if ctx is not None:
            ctx.cleanup()


def _spectrum_metrics(x, vref, b, amp):
    """Keep full precision for every score comparison, including adjacent-bin SFDR."""
    nfft = len(x)
    xc, vc = x - x.mean(), vref - vref.mean()
    denom = float(np.linalg.norm(xc) * np.linalg.norm(vc))
    corr = float(np.dot(xc, vc) / denom) if denom > 0 else float("nan")
    X = np.fft.rfft(xc)
    P = np.abs(X) ** 2
    P[nfft // 2] *= 0.5
    others = [k for k in range(1, nfft // 2 + 1) if k != b]
    sig = float(P[b])
    noise = float(sum(P[k] for k in others))
    spur = float(max(P[k] for k in others))
    if not (math.isfinite(sig) and math.isfinite(noise) and math.isfinite(spur)) or sig <= 0 or noise <= 0 or spur <= 0:
        raise RuntimeError(f"degenerate output spectrum (code_min={int(x.min())}, code_max={int(x.max())})")
    # Diagnostics use the same coherent record. Do not remove harmonics from
    # the noise or spur search. Odd b on a power-of-two grid keeps H2/H3 distinct.
    def harmonic_dbc(order):
        k = (order * b) % nfft
        power = float(P[min(k, nfft - k)])
        return 10.0 * (math.log10(power) - math.log10(sig)) if power > 0 else None

    sndr = 10.0 * math.log10(sig / noise)
    sig_dbfs = 20.0 * math.log10(math.sqrt(sig) / (nfft / 2.0) / 64.0)
    return {
        "enob": (sndr - sig_dbfs - 1.76) / 6.02,
        "sndr_db": sndr,
        "hd2_dbc": harmonic_dbc(2),
        "hd3_dbc": harmonic_dbc(3),
        "mean_code_error_lsb": float(x.mean() - 63.5),
        "sfdr_db": 10.0 * math.log10(sig / spur),
        "signal_dbfs": sig_dbfs,
        "fs_vpp": 4.0 * amp * (10.0 ** (-sig_dbfs / 20.0)),
        "polarity_corr": corr,
    }


def run_record(
    circuit: str,
    corner: str,
    temp: float,
    b: int,
    phase: float,
    seed: int,
    points: int,
    jobs: int = 4,
    threads: int = 1,
    timeout: int = 1800,
    work: str | None = None,
) -> dict:
    if points not in (128, 256):
        raise ValueError("--points must be 128 or 256")
    if b <= 0 or b >= points // 2 or b % 2 == 0:
        raise ValueError(f"--bin must be an odd integer in [1, {points // 2 - 1}]")

    pdk_root, _pdk, std_path, models_dir, spiceinit_src = _pdk_paths()
    t0 = time.monotonic()
    nfft = points
    per = nfft // NSEG
    amp = AMP_MM if seed > 0 else AMP_NOM
    fin = b / nfft * FS
    tstop = T_START0 + (SKIP + per + 1.2) / FS

    ctx = tempfile.TemporaryDirectory(prefix="sar7_fft_") if not work else None
    wdir = work or ctx.name
    os.makedirs(wdir, exist_ok=True)
    try:
        files = _prepare_files(circuit, seed, wdir, std_path)
        _write_spiceinit(wdir, spiceinit_src, threads)
        texts: dict[str, str] = {}
        ph_seg: dict[int, float] = {}
        for k in range(NSEG):
            ph = (phase + 360.0 * b * per * k / nfft) % 360.0
            ph_seg[k] = ph
            sp = f"Vinp vinp_src 0 dc {VIN_CM} sin({VIN_CM} {amp} {fin:.6e} 0 0 {ph:.6f})"
            sn = f"Vinn vinn_src 0 dc {VIN_CM} sin({VIN_CM} {-amp} {fin:.6e} 0 0 {ph:.6f})"
            texts[f"seg{k}"] = _tb_text(
                files, sp, sn, tstop, os.path.join(wdir, f"seg{k}.csv"),
                corner, temp, seed, std_path, models_dir,
            )
        with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
            futs = {
                n: ex.submit(_run_ngspice, wdir, n, tx, pdk_root, timeout, threads)
                for n, tx in texts.items()
            }
            csvs = {n: f.result() for n, f in futs.items()}

        x_list: list[int] = []
        vin_ref: list[float] = []
        energy_kept = {s: 0.0 for s in POWER_SOURCES}
        energy_full = {s: 0.0 for s in POWER_SOURCES}
        dur_kept = 0.0
        dur_full = 0.0
        kcl_max_err = 0.0

        for k in range(NSEG):
            try:
                codes, tdone, t, p, i_sum = _read_run(csvs[f"seg{k}"], tstop)
            except RuntimeError as exc:
                raise RuntimeError(f"seg{k}: {exc}") from exc
            if len(codes) < SKIP + per:
                raise RuntimeError(f"seg{k}: only {len(codes)} complete readouts (need {SKIP + per})")
            t0s, t1s = tdone[SKIP - 1], tdone[SKIP + per - 1]
            x_list.extend(int(c) for c in codes[SKIP : SKIP + per])
            td = tdone[SKIP : SKIP + per]
            vin_ref.extend(
                2.0 * amp * np.sin(2.0 * math.pi * fin * (td - 0.5 / FS) + math.radians(ph_seg[k]))
            )
            m_kept = (t >= t0s) & (t <= t1s)
            m_full = np.ones_like(t, dtype=bool)

            # Full-pin KCL check across kept conversion window
            i_int, d_k = _time_integral(i_sum, t, m_kept)
            if d_k <= 0:
                raise RuntimeError(f"seg{k}: empty kept integration window")
            kcl_seg = abs(i_int / d_k)
            if kcl_seg > kcl_max_err:
                kcl_max_err = kcl_seg
            if kcl_seg > KCL_MAX_A:
                raise RuntimeError(
                    f"seg{k}: full-pin KCL residual {kcl_seg * 1e6:.2f} uA exceeds {KCL_MAX_A * 1e6:.1f} uA"
                )

            # Unsigned time-averaged power over both kept window and full [0, tstop] window
            dur_kept += d_k
            _, d_f = _time_integral(np.zeros_like(t), t, m_full)
            dur_full += d_f
            for s in POWER_SOURCES:
                e_k, _ = _time_integral(np.abs(p[s]), t, m_kept)
                e_f, _ = _time_integral(np.abs(p[s]), t, m_full)
                energy_kept[s] += e_k
                energy_full[s] += e_f

        x = np.array(x_list, dtype=float)
        vref = np.array(vin_ref, dtype=float)
        spectrum = _spectrum_metrics(x, vref, b, amp)

        pw_kept = {s: energy_kept[s] / dur_kept for s in POWER_SOURCES}
        pw_full = {s: energy_full[s] / dur_full for s in POWER_SOURCES}
        ptot_kept = sum(pw_kept.values())
        ptot_full = sum(pw_full.values())
        if not (math.isfinite(ptot_kept) and math.isfinite(ptot_full)):
            raise RuntimeError("non-finite power measurement")
        ptot = ptot_full if ptot_full > ptot_kept else ptot_kept

        return {
            "corner": corner,
            "temp_c": temp,
            "seed": seed,
            "points": nfft,
            "bin": b,
            "fin_mhz": round(fin * 1e-6, 6),
            "phase_deg": phase,
            "amp_v": amp,
            **spectrum,
            "power_w": ptot,
            "power_uw": ptot * 1e6,
            "power_kept_uw": ptot_kept * 1e6,
            "power_full_uw": ptot_full * 1e6,
            "power_by_source_uw": {s: round(max(pw_kept[s], pw_full[s]) * 1e6, 2) for s in POWER_SOURCES},
            "kcl_residual_ua": round(kcl_max_err * 1e6, 3),
            "code_min": int(x.min()),
            "code_max": int(x.max()),
            "elapsed_s": round(time.monotonic() - t0, 2),
        }
    finally:
        if ctx is not None:
            ctx.cleanup()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("circuit", help="Path to circuit.spi")
    ap.add_argument("--bin", type=int, default=125, help="Coherent FFT signal bin (odd)")
    ap.add_argument("--phase", type=float, default=37.0, help="Initial input phase in degrees")
    ap.add_argument("--corner", choices=("tt", "ss", "ff"), default="tt")
    ap.add_argument("--temp", type=float, default=None, help="Temperature in C (default per corner)")
    ap.add_argument("--seed", type=int, default=0, help="0=nominal, >0=Pelgrom mismatch seed")
    ap.add_argument("--points", type=int, default=256, choices=(128, 256))
    ap.add_argument("--dc", type=str, default=None, help="Comma-separated vdiff values for static check")
    ap.add_argument("--jobs", type=int, default=4, help="Parallel ngspice segments")
    ap.add_argument("--threads", type=int, default=1, help="ngspice num_threads per process")
    ap.add_argument("--timeout", type=int, default=1800, help="Per-segment ngspice timeout in s")
    ap.add_argument("--work", type=str, default=None, help="Working directory (kept if set)")
    ap.add_argument("--json", type=str, default=None, help="Write JSON result to path")
    args = ap.parse_args()
    if args.temp is None:
        args.temp = DEFAULT_TEMP[args.corner]

    if args.dc is not None:
        vdiffs = [float(v) for v in args.dc.split(",")]
        res = run_dc(
            args.circuit, vdiffs, corner=args.corner, temp=args.temp, seed=args.seed,
            jobs=args.jobs, threads=args.threads, timeout=args.timeout, work=args.work,
        )
    else:
        res = run_record(
            args.circuit, corner=args.corner, temp=args.temp, b=args.bin, phase=args.phase,
            seed=args.seed, points=args.points, jobs=args.jobs, threads=args.threads,
            timeout=args.timeout, work=args.work,
        )
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w") as fh:
            json.dump(res, fh, indent=2)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
