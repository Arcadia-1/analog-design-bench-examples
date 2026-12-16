"""Bench runner, signoff rules and metric definitions for the IHP SG13G2 1.250 V REF70 task.

Both the hidden verifier (tests/verify.py) and the public runner (/app/signoff/run_bench.py)
import this exact file, guaranteeing identical simulation, SOA checks and metric semantics.
"""
import math
import os
import re
import shutil
import subprocess
import tempfile

import numpy as np

import check_circuit

SUBCKT = ("voltage_ref", "vin", "vss", "vout", "nr", "en")
DUT = "xdut"
DUT_PORTS = {"vin": "vin", "vss": "0", "vout": "vout", "nr": "nr", "en": "en"}
RC_FILE = os.path.join(os.environ.get("IHP_PDK_ROOT", "/opt/ihp/pdk/ihp-sg13g2"), "libs.tech/vacask/.vacaskrc.toml")
TIMEOUT_S = 180
CORNERS = {  # mos, hbt, res, cap library sections
    "tt": ("mos_tt", "hbt_typ", "res_typ", "cap_typ"),
    "ss": ("mos_ss", "hbt_wcs", "res_wcs", "cap_wcs"),
    "ff": ("mos_ff", "hbt_bcs", "res_bcs", "cap_bcs"),
    "sf": ("mos_sf", "hbt_wcs", "res_bcs", "cap_typ"),
    "fs": ("mos_fs", "hbt_bcs", "res_wcs", "cap_typ"),
}

# Signoff limits (spec/signoff-rules.md).
MOS_RATING = {"sg13_hv_nmos": 3.63, "sg13_hv_pmos": 3.63, "sg13_lv_nmos": 1.32, "sg13_lv_pmos": 1.32}
TRANSIENT_ALLOWANCE = 1.10
HBT_SOA = {"npn13G2": (1.6, 5.1, 1.6), "npn13G2l": (1.6, 5.1, 1.6), "npn13G2v": (1.6, 7.0, 2.2)}
JUNCTION_FORWARD = 0.40
RULE_TOLERANCE = 1e-3

# Metric constants (spec/README.md).
VREF_NOM = 1.250
LOAD_CURRENT = 5.0e-3
STEP_SETTLE_BAND_V = 2.5e-3
START_SETTLE_BAND_V = 5.0e-3
START_RAMP_END_S = 30e-6
START_FINAL_WIN_S = 1.0e-3


class RunError(RuntimeError):
    pass


def trapz(y, x):
    fn = getattr(np, "trapezoid", None) or np.trapz
    return float(fn(y, x))


def time_mean(t, y, t0, t1):
    mask = (t >= t0 - 1e-12) & (t <= t1 + 1e-12)
    ts, ys = t[mask], y[mask]
    if len(ts) < 2 or ts[-1] <= ts[0]:
        return float("nan")
    return trapz(ys, ts) / float(ts[-1] - ts[0])


def time_ptp(t, y, t0, t1):
    mask = (t >= t0 - 1e-12) & (t <= t1 + 1e-12)
    ys = y[mask]
    if len(ys) < 2:
        return float("nan")
    return float(np.max(ys) - np.min(ys))


class Plot:
    """Vectors of one VACASK analysis: rows are sweep/time points, columns are saved quantities."""

    def __init__(self, names, data):
        self.data = data
        self.index = {n: i for i, n in enumerate(names)}

    def __contains__(self, name):
        return name == "0" or name in self.index

    def __getitem__(self, name):
        if name == "0":
            return np.zeros(self.data.shape[0], dtype=self.data.dtype)
        return self.data[:, self.index[name]]

    def real(self, name):
        return np.real(self[name])


def read_raw(path):
    with open(path, "rb") as handle:
        blob = handle.read()
    header_end = blob.find(b"Binary:\n")
    if header_end < 0:
        raise RunError(f"{os.path.basename(path)}: not a binary raw file")
    fields, names, in_vars = {}, [], False
    for line in blob[:header_end].decode("ascii", "replace").splitlines():
        if in_vars:
            parts = line.split()
            if len(parts) >= 2 and parts[0].isdigit():
                names.append(parts[1])
                continue
            in_vars = False
        key, _, value = line.partition(":")
        if key.strip().lower() == "variables":
            in_vars = True
            continue
        fields[key.strip().lower()] = value.strip()
    count, points = int(fields["no. variables"]), int(fields["no. points"])
    dtype = np.complex128 if "complex" in fields.get("flags", "") else np.float64
    data = np.frombuffer(blob, dtype=dtype, count=count * points, offset=header_end + len(b"Binary:\n"))
    return Plot(names, data.reshape(points, count))


def run_deck(deck, circuit, keep=None, timeout=TIMEOUT_S):
    work = tempfile.mkdtemp(prefix="ref70-")
    try:
        shutil.copy(circuit, os.path.join(work, "circuit.sim"))
        if os.path.exists(RC_FILE):
            shutil.copy(RC_FILE, os.path.join(work, ".vacaskrc.toml"))
        with open(os.path.join(work, "tb.sim"), "w") as handle:
            handle.write(deck)
        try:
            proc = subprocess.run(
                ["vacask", "-qp", "tb.sim"],
                cwd=work,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1"),
            )
        except subprocess.TimeoutExpired as exc:
            raise RunError(f"VACASK timed out after {timeout} s") from exc
        plots = {name[:-4]: read_raw(os.path.join(work, name)) for name in os.listdir(work) if name.endswith(".raw")}
        missing = [a for a in re.findall(r"^\s*analysis\s+(\w+)", deck, flags=re.M) if a not in plots]
        if proc.returncode != 0 or missing:
            log = proc.stdout + proc.stderr
            tail = "\n".join(line for line in log.splitlines() if line.strip())[-1500:]
            raise RunError(f"VACASK failed (exit {proc.returncode}, missing {missing}):\n{tail}")
        return plots
    finally:
        if keep:
            shutil.copytree(work, keep, dirs_exist_ok=True)
        shutil.rmtree(work, ignore_errors=True)


def dut_devices(circuit):
    subckts, errors = check_circuit.check_file(circuit, list(SUBCKT))
    if errors:
        raise RunError("netlist check failed: " + "; ".join(errors))
    return check_circuit.flatten(subckts, SUBCKT[0], DUT, DUT_PORTS)


def rule_violations(devices, plot, label, dc=True):
    """Return SOA and junction signoff violations of `devices` across every point of `plot`."""
    found = []

    def report(device, what, values, limit):
        if len(values) == 0:
            return
        if not np.all(np.isfinite(values)):
            found.append(f"{label}: {device}: {what} has non-finite values")
            return
        worst = int(np.argmax(values))
        if values[worst] > limit + RULE_TOLERANCE:
            found.append(f"{label}: {device}: {what} = {values[worst]:.3f} V exceeds {limit:.2f} V")

    for path, master, terminals, _ in devices:
        if master not in MOS_RATING and master not in HBT_SOA:
            continue
        missing = [node for node in terminals.values() if node not in plot]
        if missing:
            raise RunError(f"node {missing[0]} is missing from simulation results ({label})")
        v = {t: plot.real(node) for t, node in terminals.items()}
        if master in MOS_RATING:
            if not np.all(np.isfinite(v["b"])):
                found.append(f"{label}: {path}: non-finite bulk voltage")
                continue
            limit = MOS_RATING[master] * (1.0 if dc else TRANSIENT_ALLOWANCE)
            report(path, "|Vgs|", np.abs(v["g"] - v["s"]), limit)
            report(path, "|Vgd|", np.abs(v["g"] - v["d"]), limit)
            report(path, "|Vds|", np.abs(v["d"] - v["s"]), limit)
            if dc:
                sign = -1.0 if master.endswith("pmos") else 1.0
                report(path, "source-bulk forward bias", sign * (v["b"] - v["s"]), JUNCTION_FORWARD)
                report(path, "drain-bulk forward bias", sign * (v["b"] - v["d"]), JUNCTION_FORWARD)
                if master.endswith("pmos"):
                    report(path, "n-well-to-substrate forward bias", -v["b"], JUNCTION_FORWARD)
        else:
            vbe_max, vbc_max, vce_max = HBT_SOA[master]
            report(path, "|Vbe|", np.abs(v["b"] - v["e"]), vbe_max)
            report(path, "|Vbc|", np.abs(v["b"] - v["c"]), vbc_max)
            report(path, "|Vce|", np.abs(v["c"] - v["e"]), vce_max)
    return found


def signoff_violations(devices, plots, prefix=""):
    """Check signoff rules across ALL operating-point and transient plots."""
    found = []
    for name in sorted(plots):
        plot = plots[name]
        if "frequency" in plot:
            continue
        if "time" in plot:
            found += rule_violations(devices, plot, prefix + name, dc=False)
        else:
            found += rule_violations(devices, plot, prefix + name, dc=True)
    return found


def corner_tokens(corner):
    return dict(zip(("mos", "hbt", "res", "cap"), CORNERS[corner]))


def render(template, **values):
    def sub(match):
        key = match.group(1).lower()
        if key not in values:
            raise KeyError(f"bench template token {match.group(0)} has no value")
        return str(values[key])
    return re.sub(r"__([A-Z0-9_]+)__", sub, template)


def keyed(plot, *sweeps):
    columns = [np.round(plot.real(s), 9) for s in sweeps]
    return [tuple(float(c[i]) for c in columns) for i in range(plot.data.shape[0])]


def total_iq(plot):
    """Metered total supply + enable current entering DUT (A)."""
    iv = -plot.real("vdd:flow(br)")
    ie = -plot.real("vensrc:flow(br)") if "vensrc:flow(br)" in plot else np.zeros_like(iv)
    return iv + ie


def en_current(plot):
    """Current entering the EN pin through the 10 kOhm series resistor (A)."""
    if "vensrc:flow(br)" in plot:
        return -plot.real("vensrc:flow(br)")
    return np.zeros(plot.data.shape[0], dtype=float)


def _settling_time(t, v, target_v, t_start, t_end, band_v):
    mask = (t >= t_start - 1e-12) & (t <= t_end + 1e-12)
    ts, vs = t[mask], v[mask]
    if len(ts) < 2 or not np.all(np.isfinite(vs)):
        return float("inf")
    outside = np.where(np.abs(vs - target_v) > band_v)[0]
    if len(outside) == 0:
        return 0.0
    if outside[-1] == len(ts) - 1:
        return float("inf")
    return float(ts[outside[-1] + 1] - t_start)


def dc_metrics(plots):
    """Extract Vout accuracy, box TC, line reg, unloaded dropout, shutdown, PSRR, and NR noise."""
    out = {}

    # 1. Temperature sweep across nominal supplies (2.5, 3.0, 3.3 V).
    tc = plots["tc"]
    vsup_tc = np.round(tc.real("vsup"), 9)
    temp_tc = np.round(tc.real("temp"), 9)
    vout_tc = tc.real("vout")
    iq_tc = total_iq(tc)
    ien_tc = en_current(tc)

    out["tc_vout"] = {(float(vs), float(t)): float(v) for vs, t, v in zip(vsup_tc, temp_tc, vout_tc)}
    out["tc_iq"] = {(float(vs), float(t)): float(iq) for vs, t, iq in zip(vsup_tc, temp_tc, iq_tc)}
    out["tc_ien"] = {(float(vs), float(t)): float(ie) for vs, t, ie in zip(vsup_tc, temp_tc, ien_tc)}
    out["v25"] = {}
    out["tc_ppm"] = {}
    for vs in sorted(set(float(x) for x in vsup_tc)):
        mask = np.abs(vsup_tc - vs) < 1e-6
        ts = temp_tc[mask]
        vo = vout_tc[mask]
        m25 = np.abs(ts - 25.0) < 1e-6
        v25 = float(vo[m25][0]) if np.any(m25) else float("nan")
        out["v25"][vs] = v25
        tspan = float(np.max(ts) - np.min(ts)) if len(ts) >= 2 else 0.0
        if tspan > 0 and math.isfinite(v25) and v25 > 0.1 and np.all(np.isfinite(vo)):
            out["tc_ppm"][vs] = float((np.max(vo) - np.min(vo)) / (v25 * tspan) * 1e6)
        else:
            out["tc_ppm"][vs] = float("inf")

    # 2. Fine line-regulation sweep (2.0..3.3 V) and unloaded 1.80 V dropout.
    line = plots["line"]
    vsup_ln = np.round(line.real("vsup"), 9)
    temp_ln = np.round(line.real("temp"), 9)
    vout_ln = line.real("vout")
    iq_ln = total_iq(line)
    ien_ln = en_current(line)
    out["line_vout"] = {(float(vs), float(t)): float(v) for vs, t, v in zip(vsup_ln, temp_ln, vout_ln)}
    out["line_iq"] = {(float(vs), float(t)): float(iq) for vs, t, iq in zip(vsup_ln, temp_ln, iq_ln)}
    out["line_ien"] = {(float(vs), float(t)): float(ie) for vs, t, ie in zip(vsup_ln, temp_ln, ien_ln)}
    out["line_mv_per_v"] = {}
    out["dropout_unloaded_err_v"] = {}
    for t in sorted(set(float(x) for x in temp_ln)):
        mt = np.abs(temp_ln - t) < 1e-6
        vs_t = vsup_ln[mt]
        vo_t = vout_ln[mt]
        m_lin = vs_t >= 2.0 - 1e-6
        if np.sum(m_lin) >= 2 and np.all(np.isfinite(vo_t[m_lin])):
            span = float(np.max(vs_t[m_lin]) - np.min(vs_t[m_lin]))
            out["line_mv_per_v"][t] = float((np.max(vo_t[m_lin]) - np.min(vo_t[m_lin])) / span * 1e3)
        else:
            out["line_mv_per_v"][t] = float("inf")
        m18 = np.abs(vs_t - 1.8) < 1e-6
        m30 = np.abs(vs_t - 3.0) < 1e-6
        if np.any(m18) and np.any(m30):
            out["dropout_unloaded_err_v"][t] = float(abs(vo_t[m18][0] - vo_t[m30][0]))
        else:
            out["dropout_unloaded_err_v"][t] = float("inf")

    # 3. Enable shutdown (en = 0) across supply and temperature.
    off = plots["off"]
    vsup_off = np.round(off.real("vsup"), 9)
    temp_off = np.round(off.real("temp"), 9)
    vout_off = off.real("vout")
    iq_off = total_iq(off)
    ien_off = en_current(off)
    out["off_vout"] = {(float(vs), float(t)): float(v) for vs, t, v in zip(vsup_off, temp_off, vout_off)}
    out["off_iq"] = {(float(vs), float(t)): float(iq) for vs, t, iq in zip(vsup_off, temp_off, iq_off)}
    out["off_ien"] = {(float(vs), float(t)): float(ie) for vs, t, ie in zip(vsup_off, temp_off, ien_off)}

    # 4. Wideband AC PSRR (positive dB rejection: -20*log10(|Vout/Vin|)).
    ps = plots["ac_psrr"]
    vsup_p = np.round(ps.real("vsup"), 9) if "vsup" in ps else np.full(ps.data.shape[0], 3.0)
    temp_p = np.round(ps.real("temp"), 9) if "temp" in ps else np.full(ps.data.shape[0], 25.0)
    freq_p = ps.real("frequency")
    psrr_db = -20.0 * np.log10(np.maximum(np.abs(ps["vout"]), 1e-30))
    out["psrr_1k_db"] = {}
    out["psrr_100k_db"] = {}
    out["psrr_min_db"] = {}
    for vs, t in sorted(set((float(a), float(b)) for a, b in zip(vsup_p, temp_p))):
        mask = (np.abs(vsup_p - vs) < 1e-6) & (np.abs(temp_p - t) < 1e-6)
        fs, ds = freq_p[mask], psrr_db[mask]
        i1k = int(np.argmin(np.abs(fs - 1e3)))
        i100k = int(np.argmin(np.abs(fs - 1e5)))
        if abs(fs[i1k] - 1e3) <= 50.0:
            out["psrr_1k_db"][(vs, t)] = float(ds[i1k])
        if abs(fs[i100k] - 1e5) <= 5e3:
            out["psrr_100k_db"][(vs, t)] = float(ds[i100k])
        out["psrr_min_db"][(vs, t)] = float(np.min(ds))

    # 5. Output noise with C_NR = 100 nF and with NR open (C_NR = 0).
    nz1 = plots["nz_nr"]
    fn1 = nz1.real("frequency")
    psd1 = np.maximum(nz1.real("onoise"), 0.0)
    n1 = np.sqrt(psd1)
    i10k1 = int(np.argmin(np.abs(fn1 - 1e4)))
    n10k_nr = float(n1[i10k1] * 1e9) if abs(fn1[i10k1] - 1e4) <= 500.0 else float("inf")
    nrms_uv = float(math.sqrt(max(trapz(psd1, fn1), 0.0)) * 1e6)

    nz2 = plots["nz_open"]
    fn2 = nz2.real("frequency")
    psd2 = np.maximum(nz2.real("onoise"), 0.0)
    n2 = np.sqrt(psd2)
    i10k2 = int(np.argmin(np.abs(fn2 - 1e4)))
    n10k_open = float(n2[i10k2] * 1e9) if abs(fn2[i10k2] - 1e4) <= 500.0 else 0.0
    nr_red_db = (20.0 * math.log10(n10k_open / max(n10k_nr, 1e-12))) if (n10k_open > 0 and n10k_nr > 0) else -999.0

    out["noise_10k_nv"] = n10k_nr
    out["noise_open_10k_nv"] = n10k_open
    out["nr_reduction_db"] = float(nr_red_db)
    out["noise_rms_uv"] = nrms_uv
    return out


def load_metrics(plots, load_a=LOAD_CURRENT):
    """Extract bidirectional +/-5 mA DC load regulation, KCL internal current, and 1.80 V +5 mA dropout."""
    l0, lp, ln = plots["l0"], plots["lp"], plots["ln"]
    k0 = keyed(l0, "vsup", "temp")
    kp = keyed(lp, "vsup", "temp")
    kn = keyed(ln, "vsup", "temp")

    v0_map = {k: float(v) for k, v in zip(k0, l0.real("vout"))}
    i0_map = {k: float(i) for k, i in zip(k0, total_iq(l0))}
    ie0_map = {k: float(i) for k, i in zip(k0, en_current(l0))}
    vp_map = {k: float(v) for k, v in zip(kp, lp.real("vout"))}
    ip_map = {k: float(i) for k, i in zip(kp, total_iq(lp))}
    iep_map = {k: float(i) for k, i in zip(kp, en_current(lp))}
    vn_map = {k: float(v) for k, v in zip(kn, ln.real("vout"))}
    in_map = {k: float(i) for k, i in zip(kn, total_iq(ln))}
    ien_map = {k: float(i) for k, i in zip(kn, en_current(ln))}

    grid = {}
    for k in sorted(set(v0_map) & set(vp_map) & set(vn_map)):
        src_err = abs(vp_map[k] - v0_map[k])
        snk_err = abs(vn_map[k] - v0_map[k])
        grid[k] = {
            "v0_v": v0_map[k],
            "iq0_a": i0_map[k],
            "ien0_a": ie0_map[k],
            "ienp_a": iep_map[k],
            "ienn_a": ien_map[k],
            "source_err_v": src_err,
            "sink_err_v": snk_err,
            "max_err_v": max(src_err, snk_err),
            "kcl_src_a": ip_map[k] - load_a,
            "kcl_snk_a": in_map[k],
        }

    # 1.80 V loaded (+5 mA) and unloaded dropout metrics vs 3.0 V unloaded at same temperature.
    dropout_5m = {}
    dropout_18 = {}
    for (vs, tf), vo_18p in vp_map.items():
        if math.isclose(vs, 1.8, abs_tol=1e-6):
            ref_v = v0_map.get((3.0, tf))
            err_5m = float(abs(vo_18p - ref_v)) if (ref_v is not None and math.isfinite(vo_18p)) else float("inf")
            dropout_5m[tf] = err_5m
            dropout_18[tf] = {
                "err_5m_v": err_5m,
                "iq0_a": i0_map.get((vs, tf), float("nan")),
                "ien0_a": ie0_map.get((vs, tf), float("nan")),
                "kcl_src_a": ip_map[(vs, tf)] - load_a,
                "ienp_a": iep_map[(vs, tf)],
            }

    return {"grid": grid, "dropout_5m_err_v": dropout_5m, "dropout_18": dropout_18}


def _require_complete(name, t, stop_s):
    """Reject aborted transients before any final window is anchored to t[-1]."""
    if (len(t) < 2 or not np.all(np.isfinite(t)) or np.any(np.diff(t) < 0)
            or t[-1] < stop_s - 1e-12):
        raise RunError(f"{name}: expected a complete transient through {stop_s:g} s")


def step_metrics(plots):
    """Extract 0 pF .. 1 uF zero-ESR capacitive-load +5 mA / -5 mA step metrics against fixed target op."""
    tgt = plots["target"]
    target_v = float(tgt.real("vout")[0])
    target_iq = float(total_iq(tgt)[0])
    out = {"target_v": target_v, "target_iq": target_iq, "loads": {}}

    for name in ("tr_0p", "tr_100p", "tr_10n", "tr_1u"):
        if name not in plots:
            continue
        p = plots[name]
        t = p.real("time")
        _require_complete(name, t, 95e-6)
        v = p.real("vout")
        iq = total_iq(p)
        m_src = (t >= 5.0e-6 - 1e-12) & (t <= 25.0e-6 + 1e-12)
        m_snk = (t >= 45.0e-6 - 1e-12) & (t <= 65.0e-6 + 1e-12)
        droop_src = float(np.max(np.abs(v[m_src] - target_v))) if np.any(m_src) else float("inf")
        droop_snk = float(np.max(np.abs(v[m_snk] - target_v))) if np.any(m_snk) else float("inf")
        peak_all = float(np.max(np.abs(v - target_v))) if np.all(np.isfinite(v)) else float("inf")
        settle_src = _settling_time(t, v, target_v, 5.5e-6, 25.0e-6, STEP_SETTLE_BAND_V)
        settle_snk = _settling_time(t, v, target_v, 45.5e-6, 65.0e-6, STEP_SETTLE_BAND_V)
        rip_src = time_ptp(t, v, 20.0e-6, 25.0e-6)
        rip_snk = time_ptp(t, v, 60.0e-6, 65.0e-6)
        t_end = float(t[-1])
        rip_zero = time_ptp(t, v, max(66.0e-6, t_end - 5.0e-6), t_end)
        zero_err = abs(time_mean(t, v, max(66.0e-6, t_end - 5.0e-6), t_end) - target_v)
        zero_iq = time_mean(t, iq, max(66.0e-6, t_end - 5.0e-6), t_end)
        out["loads"][name] = {
            "droop_src_v": droop_src,
            "droop_snk_v": droop_snk,
            "peak_excursion_v": peak_all,
            "settle_src_s": settle_src,
            "settle_snk_s": settle_snk,
            "max_settle_s": max(settle_src, settle_snk),
            "max_rip_v": max(rip_src, rip_snk, rip_zero),
            "zero_err_v": zero_err,
            "zero_iq_a": zero_iq,
        }
    return out


def start_metrics(plots):
    """Extract uic cold-start, EN turn-on, and live EN shutdown (tr_off) transient metrics."""
    tgt = plots["target"]
    target_v = float(tgt.real("vout")[0])
    target_iq = float(total_iq(tgt)[0])
    out = {"target_v": target_v, "target_iq": target_iq, "runs": {}}

    for name in ("tr_cold", "tr_en"):
        if name not in plots:
            continue
        p = plots[name]
        t = p.real("time")
        _require_complete(name, t, 25e-3)
        v = p.real("vout")
        iq = total_iq(p)
        t_end = float(t[-1])
        t0 = max(START_RAMP_END_S, t_end - START_FINAL_WIN_S)
        out["runs"][name] = {
            "settle_s": _settling_time(t, v, target_v, START_RAMP_END_S, t_end, START_SETTLE_BAND_V),
            "final_err_v": abs(time_mean(t, v, t0, t_end) - target_v),
            "final_rip_v": time_ptp(t, v, t0, t_end),
            "end_iq_a": time_mean(t, iq, t0, t_end),
        }

    if "tr_off" in plots:
        p = plots["tr_off"]
        t = p.real("time")
        _require_complete("tr_off", t, 5e-3)
        v = p.real("vout")
        iq = total_iq(p)
        ien = en_current(p)
        t_end = float(t[-1])
        t0 = max(START_RAMP_END_S, t_end - 0.5e-3)
        mask = (t >= t0 - 1e-12) & (t <= t_end + 1e-12)
        out["tr_off"] = {
            "final_vout_v": float(np.max(np.abs(v[mask]))) if np.any(mask) else float("inf"),
            "final_iq_a": time_mean(t, iq, t0, t_end),
            "final_ien_a": float(np.max(np.abs(ien[mask]))) if np.any(mask) else float("inf"),
        }
    return out
