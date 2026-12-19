"""Bench runner, signoff rules and metric definitions for the IHP SG13G2 low-power wideband FDA task.

Both the hidden verifier (tests/verify.py) and the public runner (/app/signoff/run_bench.py)
import this exact file, guaranteeing identical simulation, SOA/junction checks and metric semantics.
"""
import hashlib
import math
import os
import random
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import numpy as np

import check_circuit

SUBCKT = ("fda", "vdd", "vss", "inp", "inm", "vocm", "pd", "outp", "outn")
DUT = "xdut"
DUT_PORTS = {
    "vdd": "vdd",
    "vss": "0",
    "inp": "inp",
    "inm": "inm",
    "vocm": "vocm",
    "pd": "pd",
    "outp": "outp",
    "outn": "outn",
}
RC_FILE = os.path.join(os.environ.get("IHP_PDK_ROOT", "/opt/ihp/pdk/ihp-sg13g2"), "libs.tech/vacask/.vacaskrc.toml")
TIMEOUT_S = 180
CORNERS = {  # mos, hbt, res, cap library sections
    "tt": ("mos_tt", "hbt_typ", "res_typ", "cap_typ"),
    "ss": ("mos_ss", "hbt_wcs", "res_wcs", "cap_wcs"),
    "ff": ("mos_ff", "hbt_bcs", "res_bcs", "cap_bcs"),
    "sf": ("mos_sf", "hbt_typ", "res_typ", "cap_typ"),
    "fs": ("mos_fs", "hbt_typ", "res_typ", "cap_typ"),
}

# Signoff limits (spec/signoff-rules.md).
MOS_RATING = {"sg13_hv_nmos": 3.63, "sg13_hv_pmos": 3.63, "sg13_lv_nmos": 1.32, "sg13_lv_pmos": 1.32}
TRANSIENT_ALLOWANCE = 1.10
HBT_SOA = {"npn13G2": (1.6, 5.1, 1.6), "npn13G2l": (1.6, 5.1, 1.6), "npn13G2v": (1.6, 7.0, 2.2)}
JUNCTION_FORWARD = 0.40
RULE_TOLERANCE = 1e-3
TRAN_JUNCTION_MIN_T = 250e-9  # enforce pn-junction forward bias on all transient samples after initial 200 ns ramp

# Fixed measurement constants (spec/README.md).
HFP_STOP_HZ = 2e9
RRO_ERR_BAND_V = 0.020          # +/-20 mV linear tracking error band for RRO swing
DIFF_SETTLE_BAND_V = 0.002      # +/-2 mV (0.1% of 2.0 V step)
CM_SETTLE_BAND_V = 0.010        # +/-10 mV for VOCM step
WAKE_SETTLE_BAND_V = 0.010      # +/-10 mV for PD wake-up to +1.0 V
COLD_SETTLE_BAND_V = 0.010      # +/-10 mV for cold-start settling to fixed DC target
CL_GAIN_RATIO = 1000.0 / 1050.0 # exact SE-to-diff gain with RS=50, RGp=1k, RGn=1.05k, RF=1k


class RunError(RuntimeError):
    pass


def trapz(y, x):
    fn = getattr(np, "trapezoid", None) or np.trapz
    return float(fn(y, x))


def _window(t, y, t0, t1):
    """Clip the piecewise-linear record to both endpoints, without extrapolation."""
    if (len(t) < 2 or len(t) != len(y) or t1 <= t0 or not np.isfinite(t).all()
            or not np.isfinite(y).all() or np.any(np.diff(t) <= 0)
            or t[0] > t0 + 1e-15 or t[-1] < t1 - 1e-15):
        raise RunError(f"invalid or incomplete waveform over [{t0:g}, {t1:g}] s")
    mask = (t > t0) & (t < t1)
    a, b = np.interp([t0, t1], t, y)
    return np.r_[t0, t[mask], t1], np.r_[a, y[mask], b]


def time_mean(t, y, t0, t1):
    """Time-weighted mean of waveform y(t) on [t0, t1]."""
    ts, ys = _window(t, y, t0, t1)
    return trapz(ys, ts) / (t1 - t0)


def time_abs_mean(t, y, t0, t1):
    """Time-weighted mean of |y(t)| on [t0, t1]."""
    ts, ys = _window(t, y, t0, t1)
    # Rectify after interpolation. Across a sign change the area is two triangles.
    flip = ys[:-1] * ys[1:] < 0
    a, b = np.abs(ys[:-1][flip]), np.abs(ys[1:][flip])
    excess = np.sum(np.diff(ts)[flip] * a * b / (a + b))
    return (trapz(np.abs(ys), ts) - excess) / (t1 - t0)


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
    """Read a VACASK binary raw file."""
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


# VACASK 0.3.4 evaluates agauss at its mean; expose IHP SG13G2 PDK mismatch
# terms as explicit per-device standard-normal parameters (proven in T17/#990).
_MM_GATE = r",\(mm_ok!=1\?0:1\)\)"
_MOS_Z = ("mm_zvt", "mm_zu", "mm_zw", "mm_zl")
_RES_Z = ("mm_zr", "mm_zrw", "mm_zrl")
_MC_MASTERS = {**dict.fromkeys(MOS_RATING, _MOS_Z), "rppd": _RES_Z, "rsil": _RES_Z, "rhigh": _RES_Z}
_INT_PARAMS = frozenset({"ng", "m", "b", "nx"})


def _mm_section(text, name):
    match = re.search(rf"^section {name}\n(.*?)^endsection", text, flags=re.M | re.S)
    if not match:
        raise RunError(f"library section {name} not found")
    return [line.strip() for line in match.group(1).splitlines() if line.strip().startswith("parameters")]


def _mm_rewrite(text, pattern, repl, expected):
    new, count = re.subn(pattern, repl, text)
    if count != expected:
        raise RunError(f"mismatch library rewrite: {count} matches of {pattern!r}, expected {expected}")
    return new


def _mm_mos_library(read, flavor):
    mos = read(f"sg13g2_mos{flavor}_mod_mismatch.lib")
    counts = [mos.count(f"agauss(w,sg13g2_{flavor}_{pol}mos_dw_mm") for pol in "np"]
    if min(counts) == 0:
        raise RunError(f"missing MOS {flavor} mismatch terms")
    branches = sum(counts)
    mos = _mm_rewrite(mos, r"agauss\(w,(sg13g2_" + flavor + r"_[np]mos_dw_mm)" + _MM_GATE, r"(w+mm_zw*\1)", branches)
    mos = _mm_rewrite(mos, r"agauss\(l,(sg13g2_" + flavor + r"_[np]mos_dl_mm)" + _MM_GATE, r"(l+mm_zl*\1)", branches)
    mos = _mm_rewrite(mos, r"agauss\(0,(sg13g2_" + flavor + r"_[np]mos_delvto_mm/sqrt\(m\*l\*w\*1e12\))" + _MM_GATE,
                      r"(mm_zvt*\1)", branches)
    mos = _mm_rewrite(mos, r"agauss\(1,(sg13g2_" + flavor + r"_[np]mos_factuo_mm/sqrt\(m\*l\*w\*1e12\))" + _MM_GATE,
                      r"(1+mm_zu*\1)", branches)
    mos = _mm_rewrite(mos, r"(?m)^parameters mm_ok=0[ \t]*$",
                      "parameters mm_ok=0 " + " ".join(f"{z}=0" for z in _MOS_Z), 2)
    if "agauss" in mos:
        raise RunError(f"mismatch library rewrite left an agauss call in mos{flavor}")
    corner = _mm_section(read(f"cornerMOS{flavor}.lib"), "mos_tt")
    return "\n".join(corner + [f'include "sg13g2_mos{flavor}_mismatch.lib"', mos]) + "\n"


def mismatch_libraries(deck, devices, models_dir=None):
    models = Path(models_dir) if models_dir is not None else (Path(RC_FILE).parent / "models")

    def read(name):
        return (models / name).read_text()

    res = read("resistors_mod_mismatch.lib")
    res = _mm_rewrite(res, r"nsmm_rsh=agauss\(0,1" + _MM_GATE, "nsmm_rsh=mm_zr", 3)
    res = _mm_rewrite(res, r"nsmm_w=agauss\(0,1" + _MM_GATE, "nsmm_w=mm_zrw", 3)
    res = _mm_rewrite(res, r"nsmm_l=agauss\(0,1" + _MM_GATE, "nsmm_l=mm_zrl", 3)
    res = _mm_rewrite(res, r"(subckt (?:rsil|rhigh|rppd)\(1 2 bn\)\nparameters [^\n]*?mm_ok=0)",
                      r"\1 " + " ".join(f"{z}=0" for z in _RES_Z), 3)
    if "agauss(" in res:
        raise RunError("unbound resistor mismatch")

    libraries = {}
    for flavor in ("lv", "hv"):
        if any(master.startswith("sg13_" + flavor + "_") for _, master, _, _ in devices):
            libraries[f"cornerMOS{flavor}"] = ("mos_tt", _mm_mos_library(read, flavor))
    if any(_MC_MASTERS.get(master) == _RES_Z for _, master, _, _ in devices):
        params = _mm_section(read("cornerRES.lib"), "res_typ_mismatch")
        libraries["cornerRES"] = ("res_typ", "\n".join(params + [res]) + "\n")

    files = {}
    for key, (section, contents) in libraries.items():
        src = f'include "{key}.lib" section={section}'
        if deck.count(src) != 1:
            raise RunError(f"expected a single TT include for {key}")
        name = f"mm_{key}.lib"
        deck = deck.replace(src, f'include "{name}"')
        files[name] = contents
    return deck, files


def _mm_gauss(seed, hier_path, inst_name, param, sigma):
    digest = hashlib.sha256(f"{seed}:{hier_path}:{inst_name}:{param}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big")).gauss(0.0, sigma)


def mismatch_design(devices, seed):
    """Expand flattened DUT devices with seeded per-instance standard-normal mismatch inputs."""
    nodes = {bench_node: port for port, bench_node in DUT_PORTS.items()}
    bench_of_port = dict(DUT_PORTS)
    lines = [f"subckt {SUBCKT[0]} ({' '.join(SUBCKT[1:])})"]
    flat = []
    for path, master, pins, params in sorted(devices, key=lambda d: d[0].lower()):
        local = {pin: nodes.setdefault(name, f"n{len(nodes)}") for pin, name in pins.items()}
        conn = " ".join(local[pin] for pin in check_circuit.DEVICES[master][0])
        bound = {pin: bench_of_port[n] if n in bench_of_port else f"{DUT}:{n}" for pin, n in local.items()}
        keys = _MC_MASTERS.get(master, ())
        own = dict(params)
        count = int(round(own.pop("m", 1))) if keys else 1
        values = " ".join(
            f"{k}={int(round(v))}" if k in _INT_PARAMS else f"{k}={v:.17g}"
            for k, v in own.items()
        )
        hier_path, _, inst_name = path.lower().rpartition(":")
        for copy_idx in range(count):
            copy_inst = inst_name if count == 1 else f"{inst_name}#m{copy_idx}"
            offsets = "".join(f" {key}={_mm_gauss(seed, hier_path, copy_inst, key, 1.0):.12g}" for key in keys)
            name = f"d{len(flat)}"
            enable = " mm_ok=1" if keys else ""
            lines.append(f"{name} ({conn}) {master} {values}{enable}{offsets}".rstrip())
            flat.append((f"{DUT}:{name}", master, bound, own))
    return "\n".join(lines + ["ends", ""]), flat


def run_deck(deck, circuit, keep=None, timeout=TIMEOUT_S, generated=None):
    """Simulate `deck` (VACASK text including "circuit.sim") with a copy of `circuit`."""
    work = tempfile.mkdtemp(prefix="ths4521-")
    try:
        if generated is None:
            shutil.copy(circuit, os.path.join(work, "circuit.sim"))
        else:
            for name, text in generated.items():
                (Path(work) / name).write_text(text)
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
    """Return SOA and pn-junction forward-bias violations of `devices` across `plot`."""
    found = []
    if not dc and "time" in plot:
        t = plot.real("time")
        jmask = t >= TRAN_JUNCTION_MIN_T
    else:
        jmask = None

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
            sign = -1.0 if master.endswith("pmos") else 1.0
            sb = sign * (v["b"] - v["s"])
            db = sign * (v["b"] - v["d"])
            if jmask is not None:
                sb = sb[jmask]
                db = db[jmask]
            report(path, "source-bulk forward bias", sb, JUNCTION_FORWARD)
            report(path, "drain-bulk forward bias", db, JUNCTION_FORWARD)
            if master.endswith("pmos"):
                nw = -v["b"] if jmask is None else (-v["b"])[jmask]
                report(path, "n-well-to-substrate forward bias", nw, JUNCTION_FORWARD)
        else:
            vbe_max, vbc_max, vce_max = HBT_SOA[master]
            report(path, "|Vbe|", np.abs(v["b"] - v["e"]), vbe_max)
            report(path, "|Vbc|", np.abs(v["b"] - v["c"]), vbc_max)
            report(path, "|Vce|", np.abs(v["c"] - v["e"]), vce_max)
    return found


def signoff_violations(devices, plots, prefix=""):
    """Check signoff rules across ALL operating-point, DC-sweep, and transient plots."""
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


# ---- bench helpers ----------------------------------------------------------

def corner_tokens(corner):
    return dict(zip(("mos", "hbt", "res", "cap"), CORNERS[corner]))


def render(template, **values):
    def sub(match):
        key = match.group(1).lower()
        if key not in values:
            raise KeyError(f"bench template token {match.group(0)} has no value")
        return str(values[key])
    return re.sub(r"__([A-Z0-9_]+)__", sub, template)


def mc_cl_metrics(plots):
    """Metrics from tb_mc_cl: single-die closed-loop DC Vos, VOCM error, 10 kHz CMRR, and CL -3 dB BW."""
    for req in ("op_vm", "ac_cmrr", "ac_cl"):
        if req not in plots:
            raise RunError(f"missing analysis '{req}' from MC closed-loop bench")
    op = plots["op_vm"]
    vp = float(op.real("outp")[0])
    vn = float(op.real("outn")[0])
    vvocm = float(op.real("vocm_s")[0]) if "vocm_s" in op else 1.65
    vod_dc = vp - vn
    vos_in_mv = abs(vod_dc) * 0.5 * 1e3  # G=1 bridge: |Vod_dc| ~ 2*|Vos_in|
    vcm_err_mv = abs(0.5 * (vp + vn) - vvocm) * 1e3

    acm = plots["ac_cmrr"]
    vd_cm = abs(complex(acm["outp"][0] - acm["outn"][0]))
    cmrr_db = float(-20.0 * math.log10(max(vd_cm, 1e-12)))

    acl = plots["ac_cl"]
    f = acl.real("frequency")
    vd_ac = np.abs(acl["outp"] - acl["outn"])
    g0 = float(vd_ac[0]) if len(vd_ac) else 0.0
    bw_hz = float("nan")
    if g0 > 1e-6 and len(f) >= 2:
        g_db = 20.0 * np.log10(np.maximum(vd_ac / g0, 1e-12))
        below = np.where(g_db <= -3.0)[0]
        if len(below) > 0:
            idx = int(below[0])
            if idx > 0:
                f0, f1 = float(f[idx - 1]), float(f[idx])
                y0, y1 = float(g_db[idx - 1]), float(g_db[idx])
                frac = (-3.0 - y0) / (y1 - y0) if y1 != y0 else 0.0
                bw_hz = float(10.0 ** (math.log10(f0) + frac * (math.log10(f1) - math.log10(f0))))
            else:
                bw_hz = float(f[0])
        else:
            bw_hz = float(f[-1])

    return {
        "vod_dc_mv": round(vod_dc * 1e3, 3),
        "vos_in_mv": round(vos_in_mv, 3),
        "vcm_err_mv": round(vcm_err_mv, 3),
        "cmrr_10k_db": round(cmrr_db, 2),
        "cl_bw_mhz": round(bw_hz * 1e-6, 2) if math.isfinite(bw_hz) else None,
    }


def _vt_pairs(plot, default_vdd=3.3, default_temp=27.0):
    """Return per-row (vdd, temp) array from a swept or single-point VACASK plot."""
    n = plot.data.shape[0]
    vs = np.round(plot.real("vsup"), 6) if "vsup" in plot else np.full(n, float(default_vdd))
    ts = np.round(plot.real("temp"), 6) if "temp" in plot else np.full(n, float(default_temp))
    return vs, ts


def _pin_currents_dc(plot):
    """Extract per-row (iq, |i_inp|, |i_inm|, |i_vocm|, |i_pd|) from an op plot."""
    currents = []
    for name in ("vdd", "vmp", "vmn", "vvocm", "vpd"):
        key = name + ":flow(br)"
        if key not in plot or not np.isfinite(plot.real(key)).all():
            raise RunError(f"invalid or missing DC current {key}")
        current = plot.real(key)
        currents.append(-current if name == "vdd" else np.abs(current))
    return currents


def _check_sweep(freq, name, start, stop):
    # Both VACASK decks include both endpoints and at least 18 points per decade.
    if (not freq.size or not np.isfinite(freq).all() or not math.isclose(freq[0], start)
            or not math.isclose(freq[-1], stop) or np.any(np.diff(freq) <= 0)
            or np.any(np.diff(np.log10(freq)) > 1 / 18 + 1e-9)):
        raise RunError(f"incomplete {name} sweep")


def _ac_ol_stats(freq, h):
    """Extract DC gain (dB), mid-band rolloff phase at ~100 kHz (deg), UGB (Hz), PM (deg), and HFP (dB)."""
    mag = np.abs(h)
    db = 20.0 * np.log10(np.maximum(mag, 1e-30))
    # Mid-band phase (~100 kHz): robustly distinguishes non-inverting (~ -90 deg) from inverting (~ +90 deg)
    # without falsely flagging >105 dB gain-boosted cascode opamps whose sub-kHz dominant pole crosses s=0.
    i_mid = int(np.argmin(np.abs(freq - 100e3)))
    ph_mid = float(np.degrees(np.angle(h[i_mid])))
    gain_db = float(db[0])
    # Roundoff in abs(exp(1j*phase)) must not turn exact unity samples into missed crossings.
    db[np.abs(mag - 1.0) <= 4 * np.finfo(db.dtype).eps] = 0.0
    downward = np.flatnonzero((db[:-1] >= 0) & (db[1:] < 0))
    if not len(downward) or not np.all(np.isfinite(mag)):
        return gain_db, ph_mid, float("nan"), float("nan"), float("inf")
    idx = downward[0]
    frac = -db[idx] / (db[idx + 1] - db[idx])
    ugb = float(freq[idx] * ((freq[idx + 1] / freq[idx]) ** frac))
    ph_unwrap = np.degrees(np.unwrap(np.angle(h)))
    # Anchor unwrapped phase at mid-band (~100 kHz) to principal value in (-180, 180]
    ph_unwrap = ph_unwrap - 360.0 * round((ph_unwrap[i_mid] - ph_mid) / 360.0)
    # Use the same dB vs log-frequency interpolation in both directions.
    # Count exact unity samples separately, including the worst point of a plateau.
    i = np.flatnonzero(db[:-1] * db[1:] < 0)
    frac = -db[i] / (db[i + 1] - db[i])
    ph_cross = ph_unwrap[i] + frac * (ph_unwrap[i + 1] - ph_unwrap[i])
    pm = float(180.0 + np.min(np.concatenate((ph_cross, ph_unwrap[db == 0]))))
    # The maximum of the piecewise-linear trace can occur right at 2*UGB,
    # between two samples. A genuinely empty band has no measured peak.
    start = 2.0 * ugb
    if math.isclose(start, HFP_STOP_HZ, rel_tol=1e-12):
        start = HFP_STOP_HZ
    hfp = None
    if start <= HFP_STOP_HZ:
        edge = np.interp(np.log(start), np.log(freq), db)
        hfp = float(np.max(db[freq >= start], initial=edge))
    return gain_db, ph_mid, ugb, pm, hfp


def _bw_peak(freq, h):
    """Extract low-frequency gain (dB), -3 dB BW (Hz), and peaking (dB) above low-freq gain."""
    mag = np.abs(h)
    db = 20.0 * np.log10(np.maximum(mag, 1e-30))
    g0 = float(db[0])
    peak = float(np.max(db) - g0)
    below = np.where(db < g0 - 3.0)[0]
    if len(below) == 0:
        return g0, float(freq[-1]), peak
    i = int(below[0])
    if i == 0:
        return g0, float(freq[0]), peak
    target = g0 - 3.0
    if db[i] < db[i - 1]:
        frac = (target - db[i - 1]) / (db[i] - db[i - 1])
        bw = float(freq[i - 1] * ((freq[i] / freq[i - 1]) ** frac))
    else:
        bw = float(freq[i])
    return g0, bw, peak


def _bw_flatness(freq, h, tol_db=0.1):
    """Highest frequency up to which |gain(f) - gain(f0)| stays within tol_db (0.1-dB flatness BW)."""
    mag = np.abs(h)
    if not len(freq) or not np.all(np.isfinite(mag)):
        return float("nan")
    db = 20.0 * np.log10(np.maximum(mag, 1e-30))
    g0 = float(db[0])
    outside = np.where(np.abs(db - g0) > tol_db)[0]
    if len(outside) == 0:
        return float(freq[-1])
    i = int(outside[0])
    if i == 0:
        return float(freq[0])
    boundary = g0 + tol_db if db[i] > g0 else g0 - tol_db
    denom = db[i] - db[i - 1]
    if abs(denom) > 1e-15:
        frac = max(0.0, min(1.0, (boundary - db[i - 1]) / denom))
        return float(freq[i - 1] * ((freq[i] / freq[i - 1]) ** frac))
    return float(freq[i])


def _settling_time(t, v, target_v, t_start, t_end, band_v):
    """Time after `t_start` until |v - target_v| stays <= `band_v` through `t_end`."""
    ts, vs = _window(t, v, t_start, t_end)
    outside = np.where(np.abs(vs - target_v) > band_v)[0]
    if len(outside) == 0:
        return 0.0
    if outside[-1] == len(ts) - 1:
        return float("inf")
    i = outside[-1]
    edge = target_v + math.copysign(band_v, vs[i] - target_v)
    frac = (edge - vs[i]) / (vs[i + 1] - vs[i])
    return float(ts[i] - t_start + frac * (ts[i + 1] - ts[i]))


def _slew_20_80(t, v, t_start, t_end, v_lo, v_hi, rising):
    """20%-80% slew rate (V/s) between v_lo and v_hi inside [t_start, t_end]."""
    ts, vs = _window(t, v, t_start, t_end)
    span = v_hi - v_lo
    l1 = v_lo + 0.2 * span if rising else v_hi - 0.2 * span
    l2 = v_lo + 0.8 * span if rising else v_hi - 0.8 * span

    def cross(level):
        cond = (vs >= level) if rising else (vs <= level)
        idx = np.where(cond)[0]
        if len(idx) == 0:
            return None
        i = int(idx[0])
        if i == 0:
            return float(ts[0])
        dv = vs[i] - vs[i - 1]
        if abs(dv) < 1e-15:
            return float(ts[i])
        return float(ts[i - 1] + (level - vs[i - 1]) / dv * (ts[i] - ts[i - 1]))

    t1, t2 = cross(l1), cross(l2)
    if t1 is None or t2 is None or t2 <= t1:
        return 0.0
    return abs(l2 - l1) / (t2 - t1)


# ---- metrics ----------------------------------------------------------------

def ol_metrics(plots, default_vdd=3.3, default_temp=27.0):
    """Extract open-loop mid-CM & NRI gain/UGB/PM/HFP, 100 kHz noise, shutdown, enable, IQ & pin currents."""
    out = {}

    def ensure(k):
        if k not in out:
            out[k] = {"max_dc_pin_a": 0.0}
        return out[k]

    for op_name, tag in (
        ("op_mid", "mid"),
        ("op_nri", "nri"),
        ("op_sd0", "sd0"),
        ("op_sd07", "sd07"),
        ("op_en21", "en21"),
    ):
        if op_name not in plots:
            continue
        p = plots[op_name]
        vs, ts = _vt_pairs(p, default_vdd, default_temp)
        iq, i_p, i_n, i_v, i_pd = _pin_currents_dc(p)
        vcm = 0.5 * (p.real("outp") + p.real("outn"))
        for i in range(len(vs)):
            k = (float(vs[i]), float(ts[i]))
            rec = ensure(k)
            rec[f"iq_{tag}_a"] = float(iq[i])
            rec[f"vcm_{tag}_v"] = float(vcm[i])
            pmax = float(max(i_p[i], i_n[i], i_v[i], i_pd[i]))
            rec[f"pin_{tag}_a"] = pmax
            rec["max_dc_pin_a"] = max(rec["max_dc_pin_a"], pmax)

    for ac_name, tag in (("ac_mid", "mid"), ("ac_nri", "nri")):
        if ac_name not in plots:
            raise RunError(f"missing open-loop sweep {ac_name}")
        p = plots[ac_name]
        vs, ts = _vt_pairs(p, default_vdd, default_temp)
        freq = p.real("frequency")
        vod = p["outp"] - p["outn"]
        vid = p["inp"] - p["inm"]
        pairs = sorted(set(zip(vs.tolist(), ts.tolist())))
        for v_val, t_val in pairs:
            mask = (np.abs(vs - v_val) < 1e-6) & (np.abs(ts - t_val) < 1e-6)
            f_sub = freq[mask]
            _check_sweep(f_sub, f"{ac_name} at {v_val:g} V, {t_val:g} C", 10.0, HFP_STOP_HZ)
            if (not np.isfinite(vid[mask]).all() or np.any(np.abs(vid[mask]) <= 1e-30)
                    or not np.isfinite(vod[mask]).all()):
                raise RunError(f"invalid {ac_name} response at {v_val:g} V, {t_val:g} C")
            gain_db, ph0, ugb, pm, hfp = _ac_ol_stats(f_sub, vod[mask] / vid[mask])
            rec = ensure((float(v_val), float(t_val)))
            rec[f"aol_{tag}_db"] = gain_db
            rec[f"ph0_{tag}_deg"] = ph0
            rec[f"ugb_{tag}_hz"] = ugb
            rec[f"pm_{tag}_deg"] = pm
            rec[f"hfp_{tag}_db"] = hfp

    for k, rec in out.items():
        if "ugb_mid_hz" not in rec or "ugb_nri_hz" not in rec:
            raise RunError(f"missing mid-CM or NRI sweep at {k}")

    if "nz_mid" in plots:
        p = plots["nz_mid"]
        vs, ts = _vt_pairs(p, default_vdd, default_temp)
        onoise = p.real("onoise")
        gain = p.real("gain")
        pairs = sorted(set(zip(vs.tolist(), ts.tolist())))
        for v_val, t_val in pairs:
            mask = (np.abs(vs - v_val) < 1e-6) & (np.abs(ts - t_val) < 1e-6)
            idx = int(np.where(mask)[0][0])
            rec = ensure((float(v_val), float(t_val)))
            rec["vn_100k_nv"] = float(math.sqrt(abs(onoise[idx]) / gain[idx]) * 1e9) if gain[idx] > 0 else float("inf")

    if "ac_sd07" in plots:
        p = plots["ac_sd07"]
        vs, ts = _vt_pairs(p, default_vdd, default_temp)
        vod = p["outp"] - p["outn"]
        pairs = sorted(set(zip(vs.tolist(), ts.tolist())))
        for v_val, t_val in pairs:
            mask = (np.abs(vs - v_val) < 1e-6) & (np.abs(ts - t_val) < 1e-6)
            idx = int(np.where(mask)[0][0])
            rec = ensure((float(v_val), float(t_val)))
            rec["s21_off_db"] = float(20.0 * math.log10(max(abs(vod[idx]), 1e-30)))

    if "ac_en21" in plots:
        p = plots["ac_en21"]
        vs, ts = _vt_pairs(p, default_vdd, default_temp)
        vod = p["outp"] - p["outn"]
        vid = p["inp"] - p["inm"]
        pairs = sorted(set(zip(vs.tolist(), ts.tolist())))
        for v_val, t_val in pairs:
            mask = (np.abs(vs - v_val) < 1e-6) & (np.abs(ts - t_val) < 1e-6)
            idx = int(np.where(mask)[0][0])
            h = vod[idx] / (vid[idx] if abs(vid[idx]) > 1e-30 else 1e-30)
            rec = ensure((float(v_val), float(t_val)))
            rec["aol_en21_db"] = float(20.0 * math.log10(max(abs(h), 1e-30)))
    return out


def cl_metrics(plots, default_vdd=3.3, default_temp=27.0):
    """Extract closed-loop G=1 BW/peaking/balance, VOCM AC/DC tracking, CMRR/PSRR, RRO swing, IQ & pin currents."""
    out = {}

    def ensure(k):
        if k not in out:
            out[k] = {"max_dc_pin_a": 0.0}
        return out[k]

    # 1. Closed-loop G=1 SE-to-diff AC BW, peaking, output balance (100 kHz & 1 MHz).
    if "ac_cl" in plots:
        p = plots["ac_cl"]
        vs, ts = _vt_pairs(p, default_vdd, default_temp)
        freq = p.real("frequency")
        vod = p["outp"] - p["outn"]
        vcm = 0.5 * (p["outp"] + p["outn"])
        # Normalize SE input (1.05 V source -> 1.00 V ideal diff output with RS=50, RGp=1k, RF=1k)
        for v_val, t_val in sorted(set(zip(vs.tolist(), ts.tolist()))):
            mask = (np.abs(vs - v_val) < 1e-6) & (np.abs(ts - t_val) < 1e-6)
            f_s, vod_s, vcm_s = freq[mask], vod[mask], vcm[mask]
            _check_sweep(f_s, f"ac_cl at {v_val:g} V, {t_val:g} C", 10e3, 1e9)
            # Ideal G=1 SE-to-diff transfer from vsin (with RS=50, RGp=1k, RGn=1.05k, RF=1k) is 1000/1050.
            g_norm = vod_s / CL_GAIN_RATIO
            g0, bw_cl, pk_cl = _bw_peak(f_s, g_norm)
            bw_0p1db = _bw_flatness(f_s, g_norm, 0.1)
            i100k = int(np.argmin(np.abs(f_s - 100e3)))
            i1m = int(np.argmin(np.abs(f_s - 1e6)))
            bal100k = float(20.0 * math.log10(max(abs(vcm_s[i100k]) / max(abs(vod_s[i100k]), 1e-30), 1e-30)))
            bal1m = float(20.0 * math.log10(max(abs(vcm_s[i1m]) / max(abs(vod_s[i1m]), 1e-30), 1e-30)))
            rec = ensure((float(v_val), float(t_val)))
            rec["gcl_db"] = g0
            rec["bw_cl_hz"] = bw_cl
            rec["bw_0p1db_hz"] = bw_0p1db
            rec["pk_cl_db"] = pk_cl
            rec["bal_100k_db"] = bal100k
            rec["bal_1m_db"] = bal1m

    # 2. VOCM AC at 2 pF and 5 pF/side.
    for pname, tag in (("ac_cm2", "2p"), ("ac_cm5", "5p")):
        if pname not in plots:
            continue
        p = plots[pname]
        vs, ts = _vt_pairs(p, default_vdd, default_temp)
        freq = p.real("frequency")
        vcm = 0.5 * (p["outp"] + p["outn"])
        for v_val, t_val in sorted(set(zip(vs.tolist(), ts.tolist()))):
            mask = (np.abs(vs - v_val) < 1e-6) & (np.abs(ts - t_val) < 1e-6)
            f_sub = freq[mask]
            _check_sweep(f_sub, f"{pname} at {v_val:g} V, {t_val:g} C", 10e3, 500e6)
            g0, bw_cm, pk_cm = _bw_peak(f_sub, vcm[mask])
            rec = ensure((float(v_val), float(t_val)))
            rec[f"cm_g0_{tag}_db"] = g0
            rec[f"cm_bw_{tag}_hz"] = bw_cm
            rec[f"cm_pk_{tag}_db"] = pk_cm

    # 3. VOCM DC tracking at 1.0 V, VDD/2, VDD - 1.0 V (referenced to pre-1k commanded source `vocm_s`).
    # Subtract external DC load current sourced from outputs through feedback network into `cmin` (exact KCL).
    for op_name, tag in (("op_vl", "lo"), ("op_vm", "mid"), ("op_vh", "hi")):
        if op_name not in plots:
            continue
        p = plots[op_name]
        vs, ts = _vt_pairs(p, default_vdd, default_temp)
        iq, i_p, i_n, i_v, i_pd = _pin_currents_dc(p)
        outp = p.real("outp")
        outn = p.real("outn")
        cmin = p.real("cmin") if "cmin" in p else (0.5 * vs)
        vcm = 0.5 * (outp + outn)
        vsrc = p.real("vocm_s")
        # External DC current sourced from outp/outn into cmin through (rf=1k + rg=1.05k) = 2.05k per side.
        i_ext_src = np.maximum(0.0, (outp - cmin) / 2050.0) + np.maximum(0.0, (outn - cmin) / 2050.0)
        for i in range(len(vs)):
            k = (float(vs[i]), float(ts[i]))
            rec = ensure(k)
            rec[f"trk_{tag}_v"] = float(abs(vcm[i] - vsrc[i]))
            rec[f"iq_{tag}_a"] = float(iq[i] - i_ext_src[i])
            pmax = float(max(i_p[i], i_n[i], i_v[i], i_pd[i]))
            rec["max_dc_pin_a"] = max(rec["max_dc_pin_a"], pmax)

    # 4. CMRR & PSRR at 10 kHz, off-zero Vod = +1.0 V.
    for pname, prefix in (("ac_cmrr", "cmrr"), ("ac_psrr", "psrr")):
        if pname not in plots:
            continue
        p = plots[pname]
        vs, ts = _vt_pairs(p, default_vdd, default_temp)
        vod = p["outp"] - p["outn"]
        vcm = 0.5 * (p["outp"] + p["outn"])
        for v_val, t_val in sorted(set(zip(vs.tolist(), ts.tolist()))):
            mask = (np.abs(vs - v_val) < 1e-6) & (np.abs(ts - t_val) < 1e-6)
            idx = int(np.where(mask)[0][-1])
            rec = ensure((float(v_val), float(t_val)))
            rec[f"{prefix}_dm_db"] = float(-20.0 * math.log10(max(abs(vod[idx]), 1e-30)))
            rec[f"{prefix}_cm_db"] = float(20.0 * math.log10(max(abs(vcm[idx]), 1e-30)))

    # 5. DC RRO linear differential swing into 1 kOhm (0-outward sweeps dc_swp and dc_swn).
    if "dc_swp" in plots and "dc_swn" in plots:
        pp, pn = plots["dc_swp"], plots["dc_swn"]
        vsp, tsp = _vt_pairs(pp, default_vdd, default_temp)
        vsn, tsn = _vt_pairs(pn, default_vdd, default_temp)
        vdp = pp.real("dm_n")
        vodp = pp.real("outp") - pp.real("outn")
        vdn = pn.real("dm_n")
        vodn = pn.real("outp") - pn.real("outn")
        pairs = sorted(set(zip(vsp.tolist(), tsp.tolist())) & set(zip(vsn.tolist(), tsn.tolist())))
        for v_val, t_val in pairs:
            mp = (np.abs(vsp - v_val) < 1e-6) & (np.abs(tsp - t_val) < 1e-6)
            mn = (np.abs(vsn - v_val) < 1e-6) & (np.abs(tsn - t_val) < 1e-6)
            xp, yp = vdp[mp], vodp[mp]
            xn, yn = vdn[mn], vodn[mn]
            op_ord = np.argsort(xp)
            on_ord = np.argsort(-xn)  # 0 downward to -vsw_max
            xp, yp = xp[op_ord], yp[op_ord]
            xn, yn = xn[on_ord], yn[on_ord]
            errp = np.abs(yp - xp * CL_GAIN_RATIO)
            errn = np.abs(yn - xn * CL_GAIN_RATIO)
            okp = errp <= RRO_ERR_BAND_V
            okn = errn <= RRO_ERR_BAND_V
            if okp[0] and okn[0]:
                hp = 0
                while hp < len(okp) - 1 and okp[hp + 1]:
                    hp += 1
                if (hp < len(okp) - 1 and math.isfinite(float(errp[hp + 1]))
                        and math.isfinite(float(yp[hp + 1])) and errp[hp + 1] > errp[hp]):
                    fp = min(max((RRO_ERR_BAND_V - float(errp[hp])) / float(errp[hp + 1] - errp[hp]), 0.0), 1.0)
                    ymax = float(yp[hp]) + fp * float(yp[hp + 1] - yp[hp])
                else:
                    ymax = float(yp[hp])

                hn = 0
                while hn < len(okn) - 1 and okn[hn + 1]:
                    hn += 1
                if (hn < len(okn) - 1 and math.isfinite(float(errn[hn + 1]))
                        and math.isfinite(float(yn[hn + 1])) and errn[hn + 1] > errn[hn]):
                    fn = min(max((RRO_ERR_BAND_V - float(errn[hn])) / float(errn[hn + 1] - errn[hn]), 0.0), 1.0)
                    ymin = float(yn[hn]) + fn * float(yn[hn + 1] - yn[hn])
                else:
                    ymin = float(yn[hn])
                swing = float(ymax - ymin)
            else:
                swing = 0.0
            rec = ensure((float(v_val), float(t_val)))
            rec["swing_v"] = swing
            rec["headroom_v"] = float(2.0 * v_val - swing)

    # 5b. Quasi-static transient RRO linear differential swing (tb_rro.sim: tr_rro27/33/36).
    for v_val, pname in ((2.7, "tr_rro27"), (3.3, "tr_rro33"), (3.6, "tr_rro36")):
        if pname not in plots:
            continue
        p = plots[pname]
        t = p.real("time")
        xd = p.real("dm_n")
        yd = p.real("outp") - p.real("outn")

        def _rro_side(mask):
            x, y = xd[mask], yd[mask]
            if len(x) < 2:
                return None
            err = np.abs(y - x * CL_GAIN_RATIO)
            ok = err <= RRO_ERR_BAND_V
            if not ok[0]:
                return None
            h = 0
            while h < len(ok) - 1 and ok[h + 1]:
                h += 1
            if (h < len(ok) - 1 and math.isfinite(float(err[h + 1]))
                    and math.isfinite(float(y[h + 1])) and err[h + 1] > err[h]):
                frac = min(max((RRO_ERR_BAND_V - float(err[h])) / float(err[h + 1] - err[h]), 0.0), 1.0)
                return float(y[h]) + frac * float(y[h + 1] - y[h])
            return float(y[h])

        ymax = _rro_side(t <= 5.0e-6)
        ymin = _rro_side(t >= 5.7e-6)
        swing = float(ymax - ymin) if (ymax is not None and ymin is not None) else 0.0
        rec = ensure((float(v_val), float(default_temp)))
        rec["swing_v"] = swing
        rec["headroom_v"] = float(2.0 * v_val - swing)

    return out


def thd_metrics(plots, freq_hz, t_start_s, t_end_s):
    """Extract coherent fundamental, HD2, HD3, THD (dBc), active avg I(VDD), and pin currents."""
    p = plots["tr_thd"]
    t = p.real("time")
    vod = p.real("outp") - p.real("outn")
    idd = -p.real("vdd:flow(br)")
    cycles = round((t_end_s - t_start_s) * freq_hz)
    if cycles < 1 or float(t[-1]) < t_end_s - 1e-12:
        raise RunError("tr_thd waveform shorter than coherent DFT window")
    n_fft = 1024
    tu = np.linspace(t_start_s, t_end_s, n_fft, endpoint=False)
    vu = np.interp(tu, t, vod)
    spec = np.abs(np.fft.rfft(vu)) * (2.0 / n_fft)
    vfund = float(spec[cycles])
    if not (math.isfinite(vfund) and vfund > 1e-6):
        return {
            "vfund_v": 0.0,
            "hd2_dbc": 0.0,
            "hd3_dbc": 0.0,
            "thd_dbc": 0.0,
            "idd_avg_a": float("nan"),
            "i_vocm_avg_a": float("nan"),
            "i_pd_avg_a": float("nan"),
            "i_in_avg_a": float("nan"),
        }
    hd2 = float(20.0 * math.log10(max(float(spec[2 * cycles]) / vfund, 1e-12)))
    hd3 = float(20.0 * math.log10(max(float(spec[3 * cycles]) / vfund, 1e-12)))
    harm_sq = sum(float(spec[k * cycles]) ** 2 for k in range(2, 10) if k * cycles < len(spec))
    thd = float(20.0 * math.log10(max(math.sqrt(harm_sq) / vfund, 1e-12)))
    idd_avg = time_mean(t, idd, t_start_s, t_end_s)
    i_vocm = time_abs_mean(t, p.real("vvocm:flow(br)"), t_start_s, t_end_s)
    i_pd = time_abs_mean(t, p.real("vpd:flow(br)"), t_start_s, t_end_s)
    i_inp = time_abs_mean(t, p.real("vmp:flow(br)"), t_start_s, t_end_s)
    i_inm = time_abs_mean(t, p.real("vmn:flow(br)"), t_start_s, t_end_s)
    return {
        "vfund_v": vfund,
        "hd2_dbc": hd2,
        "hd3_dbc": hd3,
        "thd_dbc": thd,
        "idd_avg_a": idd_avg,
        "i_vocm_avg_a": i_vocm,
        "i_pd_avg_a": i_pd,
        "i_in_avg_a": max(i_inp, i_inm),
    }


def tran_metrics(plots, vdd, vcm_step_v=0.30):
    """Extract cold-start OP-match, diff SR/0.1% settling, VOCM step settling, PD off/wake-up, and current budgets."""
    ref = plots["op_ref"]
    tr = plots["tr_all"]
    vmid = vdd / 2.0

    iq_ref = float(-ref.real("vdd:flow(br)")[0])
    vod_ref = float(ref.real("outp")[0] - ref.real("outn")[0])
    vcm_ref = float(0.5 * (ref.real("outp")[0] + ref.real("outn")[0]))

    t = tr.real("time")
    vod = tr.real("outp") - tr.real("outn")
    vcm = 0.5 * (tr.real("outp") + tr.real("outn"))
    idd = -tr.real("vdd:flow(br)")

    # 1. Cold-start (0 -> 200 ns ramp; settle window 2.20 us; quiet window [2.15 us, 2.40 us] matches op_ref).
    t_start_cm = _settling_time(t, vcm, vcm_ref, 200e-9, 2.40e-6, COLD_SETTLE_BAND_V)
    t_start_dm = _settling_time(t, vod, vod_ref, 200e-9, 2.40e-6, COLD_SETTLE_BAND_V)
    t_start = max(t_start_cm, t_start_dm)
    iq_quiet = time_mean(t, idd, 2.15e-6, 2.40e-6)
    vod_quiet = time_mean(t, vod, 2.15e-6, 2.40e-6)
    vcm_quiet = time_mean(t, vcm, 2.15e-6, 2.40e-6)

    # 2. Differential 2.0 V steps (-1.0 V -> +1.0 V at 2.85 us, +1.0 V -> -1.0 V at 3.45 us).
    sr_rise = _slew_20_80(t, vod, 2.85e-6, 3.40e-6, -1.0, 1.0, rising=True)
    sr_fall = _slew_20_80(t, vod, 3.45e-6, 4.00e-6, -1.0, 1.0, rising=False)
    ts_rise = _settling_time(t, vod, 1.0, 2.85e-6, 3.43e-6, DIFF_SETTLE_BAND_V)
    ts_fall = _settling_time(t, vod, -1.0, 3.45e-6, 4.03e-6, DIFF_SETTLE_BAND_V)
    err_diff_rise = abs(time_mean(t, vod, 3.35e-6, 3.43e-6) - 1.0)
    err_diff_fall = abs(time_mean(t, vod, 3.95e-6, 4.03e-6) - (-1.0))

    # 3. VOCM bidirectional steps (vmid -> vmid + vcm_step at 4.25 us, back to vmid at 4.90 us).
    vcm_hi = vmid + vcm_step_v
    ts_cm_up = _settling_time(t, vcm, vcm_hi, 4.25e-6, 4.87e-6, CM_SETTLE_BAND_V)
    ts_cm_dn = _settling_time(t, vcm, vmid, 4.90e-6, 5.43e-6, CM_SETTLE_BAND_V)
    err_cm_up = abs(time_mean(t, vcm, 4.80e-6, 4.87e-6) - vcm_hi)
    err_cm_dn = abs(time_mean(t, vcm, 5.35e-6, 5.43e-6) - vmid)

    # 4. Power-Down OFF (5.75 us -> 7.25 us) and Wake-Up ON (7.26 us -> 9.25 us) with +1.0 V commanded diff.
    isd_tran = time_mean(t, idd, 6.45e-6, 7.20e-6)
    _, vod_sd = _window(t, vod, 6.45e-6, 7.20e-6)
    vod_sd_min = 0.0 if vod_sd.min() <= 0 <= vod_sd.max() else float(np.min(np.abs(vod_sd)))
    vod_sd_max = float(np.max(np.abs(vod_sd)))
    t_wake_dm = _settling_time(t, vod, 1.0, 7.26e-6, 9.23e-6, WAKE_SETTLE_BAND_V)
    t_wake_cm = _settling_time(t, vcm, vmid, 7.26e-6, 9.23e-6, WAKE_SETTLE_BAND_V)
    t_wake = max(t_wake_dm, t_wake_cm)
    err_wake_dm = abs(time_mean(t, vod, 9.10e-6, 9.23e-6) - 1.0)
    err_wake_cm = abs(time_mean(t, vcm, 9.10e-6, 9.23e-6) - vmid)
    err_wake = max(err_wake_dm, err_wake_cm)

    # 5. Dynamic supply current & full post-startup pin-current metering.
    idd_cold_avg = time_mean(t, idd, 0.0, 2.15e-6)
    idd_step_avg = time_mean(t, idd, 2.45e-6, 5.75e-6)
    idd_wake_avg = time_mean(t, idd, 7.25e-6, 9.25e-6)
    idd_pk = float(np.max(_window(t, idd, 2.15e-6, 9.25e-6)[1]))
    i_vocm_avg = time_abs_mean(t, tr.real("vvocm:flow(br)"), 2.15e-6, 9.25e-6)
    i_pd_avg = time_abs_mean(t, tr.real("vpd:flow(br)"), 2.15e-6, 9.25e-6)
    i_inp_avg = time_abs_mean(t, tr.real("vmp:flow(br)"), 2.15e-6, 9.25e-6)
    i_inm_avg = time_abs_mean(t, tr.real("vmn:flow(br)"), 2.15e-6, 9.25e-6)

    return {
        "iq_ref_a": iq_ref,
        "iq_quiet_a": iq_quiet,
        "op_iq_diff_a": abs(iq_quiet - iq_ref),
        "op_vod_diff_v": abs(vod_quiet - vod_ref),
        "op_vcm_diff_v": abs(vcm_quiet - vcm_ref),
        "t_start_s": t_start,
        "sr_rise_vps": sr_rise,
        "sr_fall_vps": sr_fall,
        "sr_min_vps": min(sr_rise, sr_fall),
        "ts_rise_s": ts_rise,
        "ts_fall_s": ts_fall,
        "ts_diff_max_s": max(ts_rise, ts_fall),
        "err_diff_end_v": max(err_diff_rise, err_diff_fall),
        "ts_cm_up_s": ts_cm_up,
        "ts_cm_dn_s": ts_cm_dn,
        "ts_cm_max_s": max(ts_cm_up, ts_cm_dn),
        "err_cm_end_v": max(err_cm_up, err_cm_dn),
        "isd_tran_a": isd_tran,
        "vod_sd_min_v": vod_sd_min,
        "vod_sd_max_v": vod_sd_max,
        "t_wake_s": t_wake,
        "err_wake_v": err_wake,
        "idd_cold_avg_a": idd_cold_avg,
        "idd_step_avg_a": idd_step_avg,
        "idd_wake_avg_a": idd_wake_avg,
        "idd_pk_a": idd_pk,
        "i_vocm_avg_a": i_vocm_avg,
        "i_pd_avg_a": i_pd_avg,
        "i_in_avg_a": max(i_inp_avg, i_inm_avg),
    }
