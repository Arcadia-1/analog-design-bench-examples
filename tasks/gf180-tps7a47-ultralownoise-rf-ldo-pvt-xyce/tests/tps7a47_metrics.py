"""Public signoff ratings, raw/CSV parsers, and waveform metrics for the GF180MCU 3.30 V / 100 mA
ultra-low-noise RF LDO simulated with Xyce 7.10.

Shared byte-identical between `/app/signoff/tps7a47_metrics.py` and the verifier so public development
benches are measured with the exact same math and SOA rules as final grading. Standard library and NumPy only.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np

TOP = "dut"
TOP_PINS = ("vin", "vout", "en", "nr", "gnd")

# ---- public electrical constants (/app/spec/README.md) ---------------------------------------------------------
VOUT_TARGET_V = 3.300
NOMINAL_SUPPLY_V = 4.30
NOMINAL_TEMP_C = 27

PSRR_F_LO_HZ = 1.0e3
PSRR_F_HI_HZ = 100.0e3
PSRR_BAND_HZ = (10.0, 10.0e6)
NOISE_BAND_HZ = (10.0, 100.0e3)

SETTLE_BAND_V = 0.025 * VOUT_TARGET_V  # fixed +/-2.5 % band around 3.300 V (82.5 mV) for cold startup
STEP_SETTLE_BAND_V = 10.0e-3           # +/-10 mV band around post-step steady-state DC for load/line steps

STATE_IQ_REL_TOL = 0.15
STATE_IQ_ABS_A = 5.0e-6

# GF180MCU library sections per corner: (mos, bjt, res, cap)
CORNER_SECTIONS = {
    "tt": ("typical", "bjt_typical", "res_typical", "mimcap_typical"),
    "ss": ("ss", "bjt_ss", "res_ss", "mimcap_ss"),
    "ff": ("ff", "bjt_ff", "res_ff", "mimcap_ff"),
    "sf": ("sf", "bjt_typical", "res_typical", "mimcap_typical"),
    "fs": ("fs", "bjt_typical", "res_typical", "mimcap_typical"),
}

# ---- signoff SOA ratings (/app/spec/signoff-rules.md) ----------------------------------------------------------
MOS_SOA = {
    "nfet_03v3": ("n", 4.0),
    "pfet_03v3": ("p", 4.0),
    "nfet_06v0": ("n", 6.6),
    "pfet_06v0": ("p", 6.6),
    "nfet_06v0_nvt": ("n", 6.6),
}
BJT_MAX_V = 6.6
JUNCTION_FORWARD_MAX_V = 0.40
RULE_TOLERANCE_V = 1e-3


class MeasurementError(Exception):
    pass


# ---- binary raw & CSV readers ----------------------------------------------------------------------------------

class Plot:
    """The vectors of one analysis, under canonical lower-case names."""

    def __init__(self, vectors: dict[str, np.ndarray], name: str = "", scale_name: str = ""):
        self.vectors = vectors
        self.name = name
        self.scale_name = scale_name

    def __contains__(self, name: str) -> bool:
        return name in self.vectors

    def __getitem__(self, name: str) -> np.ndarray:
        if name not in self.vectors:
            raise MeasurementError(f"{name} is missing from the simulation results")
        values = self.vectors[name]
        if not values.size or not np.all(np.isfinite(values)):
            raise MeasurementError(f"empty or non-finite values in {name}")
        return values

    def real(self, name: str) -> np.ndarray:
        return np.real(self[name])

    def scale(self) -> np.ndarray:
        return self.real(self.scale_name)

    def node(self, name: str) -> np.ndarray:
        if name in ("0", "gnd"):
            return np.zeros(len(next(iter(self.vectors.values()))))
        return self.real(name)


def canonical(name: str) -> str:
    n = name.strip().lower()
    match = re.fullmatch(r"i\((.+)\)", n)
    if match:
        return f"i({match.group(1)})"
    if n.endswith("#branch"):
        return f"i({n[: -len('#branch')]})"
    match = re.fullmatch(r"v\((.+)\)", n)
    if match:
        n = match.group(1)
    return n.replace("#", "0").replace(":", ".")


def read_raw(path: Path) -> list[Plot]:
    """Every analysis in a Xyce binary raw file, as [Plot] in file order."""
    blob = Path(path).read_bytes()
    plots: list[Plot] = []
    pos = 0
    while True:
        marker = blob.find(b"Binary:\n", pos)
        if marker < 0:
            break
        head = blob[pos:marker].decode("ascii", "replace")
        fields: dict[str, str] = {}
        names: list[str] = []
        in_vars = False
        for line in head.splitlines():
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
        try:
            count, points = int(fields["no. variables"]), int(fields["no. points"])
        except (KeyError, ValueError) as error:
            raise MeasurementError(f"{path}: unreadable raw file header") from error
        if len(names) != count or count < 1 or points < 1:
            raise MeasurementError(f"{path}: {len(names)} variable names for {count} variables, {points} points")
        complex_data = "complex" in fields.get("flags", "").lower()
        width = 16 if complex_data else 8
        start = marker + len(b"Binary:\n")
        end = start + count * points * width
        if end > len(blob):
            raise MeasurementError(f"{path}: truncated raw file")
        data = np.frombuffer(blob[start:end], dtype=np.complex128 if complex_data else np.float64)
        data = data.reshape(points, count)
        vectors: dict[str, np.ndarray] = {}
        for i, name in enumerate(names):
            key = canonical(name)
            if key in vectors:
                raise MeasurementError(f"{path}: vector {key} appears twice")
            vectors[key] = data[:, i]
        plots.append(Plot(vectors, fields.get("plotname", ""), canonical(names[0])))
        pos = end
    if not plots:
        raise MeasurementError(f"{path}: no analysis in the raw file")
    return plots


def read_noise_csv(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Read Xyce `.print noise format=csv` file -> (freq_hz, onoise_v2_per_hz)."""
    lines = [ln.strip() for ln in Path(path).read_text(errors="replace").splitlines() if ln.strip()]
    if len(lines) < 3:
        raise MeasurementError("noise CSV has too few rows")
    freqs, vals = [], []
    for ln in lines[1:]:
        parts = [p.strip() for p in ln.split(",")]
        if len(parts) < 2:
            continue
        try:
            f_hz = float(parts[0])
            onoise = float(parts[1])
        except ValueError as exc:
            raise MeasurementError("invalid noise CSV data row") from exc
        if not math.isfinite(f_hz) or not math.isfinite(onoise) or onoise < 0:
            raise MeasurementError("invalid frequency or PSD in noise CSV")
        freqs.append(f_hz)
        vals.append(onoise)
    if len(freqs) < 5:
        raise MeasurementError(f"noise CSV has only {len(freqs)} valid points")
    return np.asarray(freqs, dtype=float), np.asarray(vals, dtype=float)


# ---- signoff SOA ratings (MOS + BJT + pn-junction forward bias) ------------------------------------------------

def rating_violations(
    mos_devices: list[dict],
    bjt_devices: list[dict],
    plot: Plot,
    label: str,
    is_tran: bool = False,
) -> list[str]:
    """Check model-specific MOS and BJT SOA and pn-junction ratings over every point of `plot`."""
    found: list[str] = []

    def report(path: str, model: str, what: str, values: np.ndarray, limit: float) -> None:
        if not np.all(np.isfinite(values)):
            found.append(f"{label}: {path} ({model}) {what} is non-finite")
            return
        worst = int(np.argmax(values))
        if values[worst] > limit + RULE_TOLERANCE_V:
            where = f" at t={plot.real('time')[worst]:.4g} s" if ("time" in plot and len(values) > 1) else ""
            found.append(f"{label}: {path} ({model}) {what} {values[worst]:.3f} V exceeds {limit:g} V{where}")

    for dev in mos_devices:
        model = dev["model"]
        if model not in MOS_SOA:
            continue
        path = dev["path"]
        pol, rating = MOS_SOA[model]
        v = {t: plot.node(n) for t, n in dev["pins"].items()}
        sign = 1.0 if pol == "n" else -1.0
        report(path, model, "|Vgs|", np.abs(v["g"] - v["s"]), rating)
        report(path, model, "|Vgd|", np.abs(v["g"] - v["d"]), rating)
        report(path, model, "|Vds|", np.abs(v["d"] - v["s"]), rating)
        report(path, model, "source-bulk junction forward bias", sign * (v["b"] - v["s"]), JUNCTION_FORWARD_MAX_V)
        report(path, model, "drain-bulk junction forward bias", sign * (v["b"] - v["d"]), JUNCTION_FORWARD_MAX_V)
        if pol == "p":
            report(path, model, "N-well-to-substrate forward bias (-Vb)", -v["b"], JUNCTION_FORWARD_MAX_V)

    for dev in bjt_devices:
        model = dev["model"]
        path = dev["path"]
        pins = dev["pins"]
        if dev["kind"] == "pnp":
            vc, vb, ve = plot.node(pins["c"]), plot.node(pins["b"]), plot.node(pins["e"])
            report(path, model, "|Vec|", np.abs(ve - vc), BJT_MAX_V)
            report(path, model, "|Vbc|", np.abs(vb - vc), BJT_MAX_V)
            report(path, model, "|Veb|", np.abs(ve - vb), BJT_MAX_V)
            report(path, model, "collector-base forward bias (Vc-Vb)", vc - vb, JUNCTION_FORWARD_MAX_V)
            report(path, model, "collector-emitter forward bias (Vc-Ve)", vc - ve, JUNCTION_FORWARD_MAX_V)
        else:
            vc, vb, ve, vs = (
                plot.node(pins["c"]),
                plot.node(pins["b"]),
                plot.node(pins["e"]),
                plot.node(pins["s"]),
            )
            report(path, model, "|Vce|", np.abs(vc - ve), BJT_MAX_V)
            report(path, model, "|Vcb|", np.abs(vc - vb), BJT_MAX_V)
            report(path, model, "|Vbe|", np.abs(vb - ve), BJT_MAX_V)
            report(path, model, "substrate-collector forward bias (Vs-Vc)", vs - vc, JUNCTION_FORWARD_MAX_V)
            report(path, model, "substrate-base forward bias (Vs-Vb)", vs - vb, JUNCTION_FORWARD_MAX_V)
            report(path, model, "substrate-emitter forward bias (Vs-Ve)", vs - ve, JUNCTION_FORWARD_MAX_V)
    return found


# ---- helper math -----------------------------------------------------------------------------------------------

def _trapz(y: np.ndarray, x: np.ndarray) -> float:
    fn = getattr(np, "trapezoid", None) or np.trapz
    return float(fn(y, x))


def _time_mean(t: np.ndarray, y: np.ndarray) -> float:
    if len(t) < 2 or t[-1] <= t[0]:
        return float(y.mean())
    return _trapz(y, t) / float(t[-1] - t[0])


def _settle_after(
    t: np.ndarray,
    v: np.ndarray,
    t_start: float,
    t_end: float,
    target_v: float,
    band_v: float,
) -> float:
    mask = (t >= t_start * (1 - 1e-12)) & (t <= t_end * (1 + 1e-12))
    tw, vw = t[mask], v[mask]
    if len(tw) < 2 or not np.all(np.isfinite(vw)) or not math.isfinite(target_v):
        return float("inf")
    outside = np.nonzero(np.abs(vw - target_v) > band_v)[0]
    if len(outside) == 0:
        return 0.0
    if outside[-1] == len(tw) - 1:
        return float("inf")
    return float(tw[outside[-1] + 1] - t_start)


def transient_stop(deck_text: str) -> float:
    """Extract the TSTOP value from `.tran <tstep> <tstop> ...`."""
    m = re.search(r"^\s*\.tran\s+\S+\s+(\S+)", deck_text, re.I | re.M)
    if not m:
        raise MeasurementError("no .tran line found in deck")
    tok = m.group(1).lower()
    scale = {"meg": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}
    mt = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)([a-z]*)", tok)
    if not mt:
        raise MeasurementError(f"cannot parse .tran stop time {tok!r}")
    suf = mt.group(2)
    mult = 1.0 if not suf else next((v for k, v in scale.items() if suf.startswith(k)), None)
    if mult is None:
        raise MeasurementError(f"cannot parse .tran stop suffix {tok!r}")
    return float(mt.group(1)) * mult


def _interp_log(freqs: np.ndarray, vals: np.ndarray, target_hz: float) -> float:
    if freqs.min() > target_hz * 1.01 or freqs.max() < target_hz * 0.99:
        raise MeasurementError(f"frequency {target_hz:g} Hz outside sweep {freqs.min():g}..{freqs.max():g} Hz")
    return float(np.interp(math.log10(target_hz), np.log10(freqs), vals))


# ---- bench extractors ------------------------------------------------------------------------------------------

def dc_sample(axis: np.ndarray, vo: np.ndarray, ig: np.ndarray, target: float) -> tuple[float, float]:
    """State checks require an actual DC sample at the specified bias."""
    idx = np.flatnonzero(np.isclose(axis, target, rtol=0.0, atol=1e-10))
    if len(idx) != 1 or not (np.isfinite(vo[idx[0]]) and np.isfinite(ig[idx[0]])):
        raise MeasurementError(f"missing, duplicate or invalid DC point at {target:g}")
    return float(vo[idx[0]]), float(ig[idx[0]])


def state_errors(v_meas: float, ig_meas: float, dc_v: float, dc_iq: float) -> tuple[float, float]:
    """Absolute voltage error and signed ground-current excess over tolerance."""
    if not all(math.isfinite(x) for x in (v_meas, ig_meas, dc_v, dc_iq)):
        raise MeasurementError("nonfinite state measurement")
    tol = STATE_IQ_REL_TOL * abs(dc_iq) + STATE_IQ_ABS_A
    return abs(v_meas - dc_v), abs(ig_meas - dc_iq) - tol


def dc_load(plot: Plot) -> dict:
    """Single-DUT load sweep (0..100 mA in 5 mA steps plus 1 mA)."""
    iload = plot.scale().astype(float)
    expected = np.r_[0, 1, 5:101:5] * 1e-3
    if iload.shape != expected.shape or not np.allclose(iload, expected, atol=1e-10, rtol=0):
        raise MeasurementError("expected 0, 1 and 5..100 mA load sweep in 5 mA steps")
    idx0 = int(np.argmin(np.abs(iload)))
    vo = plot.real("vout").astype(float)
    vnr = plot.real("nr").astype(float)
    ignd = plot.real("i(vgnd)").astype(float)
    isup = -plot.real("i(vsup)").astype(float)
    ien_raw = plot.real("i(ven)").astype(float)
    ien = np.abs(ien_raw)
    kcl_ignd = np.maximum(ignd, isup - iload - ien_raw)
    dc_curve = {str(ma): dc_sample(iload, vo, ignd, ma * 1e-3) for ma in (0, 1, 10, 50, 100)}
    return {
        "vout_0ma": float(vo[idx0]),
        "vout_min": float(vo.min()),
        "vout_max": float(vo.max()),
        "load_reg_v": float(vo.max() - vo.min()),
        "iq_0ma": float(kcl_ignd[idx0]),
        "ignd_max": float(kcl_ignd.max()),
        "ien_max": float(ien.max()),
        "vnr_min": float(vnr.min()),
        "vnr_max": float(vnr.max()),
        "dc_curve": dc_curve,
    }


def dc_line(plot: Plot, iload_a: float = 0.0) -> dict:
    """Single-DUT supply sweep (3.60..5.50 V)."""
    vin = plot.scale().astype(float)
    expected = np.arange(360, 551, 10) / 100
    if vin.shape != expected.shape or not np.allclose(vin, expected, atol=1e-10, rtol=0):
        raise MeasurementError("expected 3.60..5.50 V supply sweep in 0.10 V steps")
    span = float(vin[-1] - vin[0])
    vo = plot.real("vout").astype(float)
    vnr = plot.real("nr").astype(float)
    ignd = plot.real("i(vgnd)").astype(float)
    isup = -plot.real("i(vsup)").astype(float)
    ien_raw = plot.real("i(ven)").astype(float)
    kcl_ignd = np.maximum(ignd, isup - iload_a - ien_raw)
    return {
        "vout_min": float(vo.min()),
        "vout_max": float(vo.max()),
        "line_reg_v_per_v": float((vo.max() - vo.min()) / span),
        "ignd_max": float(kcl_ignd.max()),
        "ien_max": float(np.abs(ien_raw).max()),
        "vnr_min": float(vnr.min()),
        "vnr_max": float(vnr.max()),
        "nr_in_bounds": bool(np.all((vnr >= -0.05) & (vnr <= vin + 0.05))),
        "dc_curve": {str(cv): dc_sample(vin, vo, ignd, cv / 100) for cv in (380, 530, 550)},
        "vout_at_36": float(np.interp(3.60, vin, vo)),
        "ignd_at_36": float(np.interp(3.60, vin, kcl_ignd)),
        "vout_at_38": float(np.interp(3.80, vin, vo)),
        "ignd_at_38": float(np.interp(3.80, vin, kcl_ignd)),
        "vout_at_43": float(np.interp(4.30, vin, vo)),
        "ignd_at_43": float(np.interp(4.30, vin, kcl_ignd)),
        "vout_at_55": float(np.interp(5.50, vin, vo)),
        "ignd_at_55": float(np.interp(5.50, vin, kcl_ignd)),
    }


def dc_shdn(plot: Plot) -> dict:
    """Shutdown supply sweep (3.60..5.50 V) at en=0.0 V and en=0.4 V."""
    vin = plot.scale().astype(float)
    if len(vin) < 15 or vin.min() > 3.60 + 1e-3 or vin.max() < 5.50 - 1e-3:
        raise MeasurementError(f"incomplete shutdown sweep: {len(vin)} pts, {vin.min():.3f}..{vin.max():.3f} V")
    vo_s0 = plot.real("vo_s0").astype(float)
    is_s0 = -plot.real("i(vsup_s0)").astype(float)
    ig_s0 = plot.real("i(vgnd_s0)").astype(float)
    ien_s0 = np.abs(plot.real("i(ven_s0)").astype(float))

    vo_s4 = plot.real("vo_s4").astype(float)
    is_s4 = -plot.real("i(vsup_s4)").astype(float)
    ig_s4 = plot.real("i(vgnd_s4)").astype(float)
    ien_s4 = np.abs(plot.real("i(ven_s4)").astype(float))

    return {
        "shdn_vout_max": float(max(vo_s0.max(), vo_s4.max())),
        "shdn_isup_max": float(max(is_s0.max(), is_s4.max(), ig_s0.max(), ig_s4.max())),
        "shdn_ien_max": float(max(ien_s0.max(), ien_s4.max())),
    }


def dc_dropout(plot: Plot) -> dict:
    """Dropout sweep 3.60 -> 3.00 V at I_LOAD = 100 mA."""
    vin = plot.scale().astype(float)
    vout = plot.real("vout").astype(float)
    ignd = plot.real("i(vgnd)").astype(float)
    isup = -plot.real("i(vsup)").astype(float)
    ien = np.abs(plot.real("i(ven)").astype(float))
    if len(vin) < 40 or vin.max() < 3.59 or vin.min() > 3.05:
        raise MeasurementError(f"incomplete dropout sweep: {vin.min():.3f}..{vin.max():.3f} V ({len(vin)} pts)")
    order = np.argsort(vin)[::-1]
    vin_d, vo_d = vin[order], vout[order]
    v_ref = float(vo_d[0])
    target_98 = 0.98 * v_ref
    below = np.nonzero(vo_d <= target_98)[0]
    if len(below) == 0:
        raise MeasurementError(f"output never dropped 2 % below {v_ref:.4f} V down to {vin_d[-1]:.3f} V")
    idx = int(below[0])
    if idx == 0:
        vdo = float(vin_d[0] - vo_d[0])
    else:
        v0, v1 = vo_d[idx - 1], vo_d[idx]
        x0, x1 = vin_d[idx - 1], vin_d[idx]
        frac = 0.0 if v0 == v1 else float((target_98 - v0) / (v1 - v0))
        vin_do = x0 + frac * (x1 - x0)
        vdo = float(vin_do - target_98)
    kcl_ignd = np.maximum(ignd, isup - 0.100)
    return {
        "v_at_360": v_ref,
        "vdo_v": vdo,
        "ignd_do_max": float(kcl_ignd.max()),
        "ien_do_max": float(ien.max()),
    }


def _require_decade_sweep(freqs: np.ndarray, band: tuple[float, float]) -> None:
    # Both Xyce benches use DEC 10. CSV frequencies are rounded by Xyce.
    n = 1 + round(10 * math.log10(band[1] / band[0]))
    if len(freqs) != n or not np.allclose(freqs, np.geomspace(*band, n), rtol=1e-5, atol=0):
        raise MeasurementError(f"invalid sweep, expected {n} points over {band} Hz")


def ac_psrr(op_plot: Plot, ac_plot: Plot) -> dict:
    """Single-DUT OP and wideband PSRR (1 kHz, 100 kHz, peak over 10 Hz..10 MHz)."""
    freqs = ac_plot.real("frequency").astype(float)
    _require_decade_sweep(freqs, PSRR_BAND_HZ)
    mag = np.abs(ac_plot["vout"])
    tf_db = 20.0 * np.log10(np.maximum(mag, 1e-15))
    psrr_db = -tf_db
    p_lo = _interp_log(freqs, psrr_db, PSRR_F_LO_HZ)
    p_hi = _interp_log(freqs, psrr_db, PSRR_F_HI_HZ)
    pk_idx = int(np.argmax(tf_db))
    return {
        "vop": float(op_plot.real("vout")[0]),
        "vnr": float(op_plot.real("nr")[0]),
        "ignd": float(op_plot.real("i(vgnd)")[0]),
        "ien": float(abs(op_plot.real("i(ven)")[0])),
        "psrr_1k_db": p_lo,
        "psrr_100k_db": p_hi,
        "peak_tf_db": float(tf_db[pk_idx]),
        "peak_hz": float(freqs[pk_idx]),
    }


def noise_metrics(freqs: np.ndarray, onoise_v2_hz: np.ndarray) -> dict:
    """Integrate output voltage noise PSD over 10 Hz..100 kHz."""
    _require_decade_sweep(freqs, NOISE_BAND_HZ)
    if (len(onoise_v2_hz) != len(freqs) or not np.all(np.isfinite(onoise_v2_hz))
            or np.any(onoise_v2_hz < 0)):
        raise MeasurementError("missing, negative or non-finite noise PSD")
    vrms = math.sqrt(_trapz(onoise_v2_hz, freqs))
    spot_1k = math.sqrt(_interp_log(freqs, onoise_v2_hz, 1.0e3))
    spot_100k = math.sqrt(float(onoise_v2_hz[-1]))
    return {
        "vrms_10_100k_v": vrms,
        "spot_1khz_v_rthz": spot_1k,
        "spot_100khz_v_rthz": spot_100k,
    }


def noise_op(op_plot: Plot) -> dict:
    """Shadow .op verification on every .noise run."""
    return {
        "noise_op_v": float(op_plot.real("vout")[0]),
        "noise_op_nr": float(op_plot.real("nr")[0]),
        "noise_op_ignd": float(op_plot.real("i(vgnd)")[0]),
        "noise_op_ien": float(abs(op_plot.real("i(ven)")[0])),
    }


def _time_axis(plot: Plot, tstop: float, name: str) -> np.ndarray:
    t = plot.real("time").astype(float)
    if len(t) < 2 or t[-1] < tstop - 1e-12 or not np.all(np.diff(t) > 0):
        raise MeasurementError(f"incomplete or nonmonotonic {name} transient")
    return t


def startup_metrics(plot: Plot, tstop: float) -> list[dict]:
    """Cold uic enable wake-up (50 us -> 1.20 ms) and disable (1.20 ms -> tstop) metrics."""
    t = _time_axis(plot, tstop, "startup")
    t_en_on = 50.0e-6
    t_en_off = 1.20e-3
    out: list[dict] = []
    for tag, desc in (("100n", "CNR=100nF/10mA"), ("10n", "CNR=10nF/50mA")):
        vname = f"vo_{tag}"
        vo = plot.real(vname).astype(float)
        vnr = plot.real(f"nr_{tag}").astype(float)
        ig = plot.real(f"i(vgnd_{tag})").astype(float)
        isup = -plot.real(f"i(vsup_{tag})").astype(float)
        ien = np.abs(plot.real(f"i(ven_{tag})").astype(float))

        pre_m = (t >= 20.0e-6) & (t <= t_en_on - 2.0e-6)
        on_m = (t >= t_en_on) & (t <= t_en_off)
        on_ien_pk_m = (t >= t_en_on + 5.0e-6) & (t < t_en_off)
        ien_pk_m = ((t >= 5e-6) & (t < t_en_on)) | on_ien_pk_m | (t >= t_en_off + 5e-6)
        fin_m = (t >= t_en_off - 100.0e-6) & (t <= t_en_off - 5.0e-6)
        dis_m = t >= tstop - 50.0e-6
        if not (np.any(pre_m) and np.any(on_m) and np.any(on_ien_pk_m) and np.any(fin_m) and np.any(dis_m)):
            raise MeasurementError(f"startup copy {tag} missing analysis window")
        settle_s = _settle_after(t, vo, t_en_on, t_en_off, VOUT_TARGET_V, SETTLE_BAND_V)
        out.append(
            {
                "copy": desc,
                "iload_ma": 10 if tag == "100n" else 50,
                "pre_vout_max": float(np.max(np.abs(vo[pre_m]))),
                "pre_isup_max": abs(_time_mean(t[pre_m], isup[pre_m])),
                "peak_v": float(np.max(vo[on_m])),
                "settle_s": settle_s,
                "final_v": _time_mean(t[fin_m], vo[fin_m]),
                "final_nr": _time_mean(t[fin_m], vnr[fin_m]),
                "vnr_min": float(np.min(vnr)),
                "vnr_max": float(np.max(vnr)),
                "ripple_v": float(vo[fin_m].max() - vo[fin_m].min()),
                "final_ignd": _time_mean(t[fin_m], ig[fin_m]),
                "final_ien": float(np.max(ien[fin_m])),
                "ien_avg": _time_mean(t, ien),
                "ien_pk": float(np.max(ien[ien_pk_m])),
                "on_avg_ien": _time_mean(t[on_m], ien[on_m]),
                "on_pk_ien": float(np.max(ien[on_ien_pk_m])),
                "on_avg_ignd": _time_mean(t[on_m], ig[on_m]),
                "dis_vout_max": float(np.max(np.abs(vo[dis_m]))),
                "dis_isup_max": abs(_time_mean(t[dis_m], isup[dis_m])),
            }
        )
    return out


def load_step_single(plot: Plot, tstop: float, *, dc_hi: float, dc_lo: float) -> dict:
    """Single-DUT fast load step (1 mA -> 100 mA at 50 us, 100 mA -> 1 mA at 250 us)."""
    t = _time_axis(plot, tstop, "load-step")
    vo = plot.real("vout").astype(float)
    ig = plot.real("i(vgnd)").astype(float)
    ien = np.abs(plot.real("i(ven)").astype(float))
    hi_m = (t >= 50e-6) & (t <= 250e-6)
    lo_m = (t >= 250e-6) & (t <= tstop)
    r_hi = (t >= 210e-6) & (t <= 248e-6)
    r_lo = (t >= tstop - 40e-6) & (t <= tstop)
    ien_pk_m = ((t >= 5e-6) & (t < 50e-6)) | ((t >= 55e-6) & (t < 250e-6)) | (t >= 255e-6)
    if not (np.any(hi_m) and np.any(lo_m) and np.any(r_hi) and np.any(r_lo) and np.any(ien_pk_m)):
        raise MeasurementError("load-step waveform missing window")
    mean_hi = _time_mean(t[r_hi], vo[r_hi])
    mean_lo = _time_mean(t[r_lo], vo[r_lo])
    return {
        "max_dev_v": max(float(np.max(np.abs(vo[hi_m] - VOUT_TARGET_V))), float(np.max(np.abs(vo[lo_m] - VOUT_TARGET_V)))),
        "max_settle_s": max(
            _settle_after(t, vo, 50e-6, 250e-6, dc_hi, STEP_SETTLE_BAND_V),
            _settle_after(t, vo, 250e-6, tstop, dc_lo, STEP_SETTLE_BAND_V),
        ),
        "max_ripple_v": float(max(vo[r_hi].max() - vo[r_hi].min(), vo[r_lo].max() - vo[r_lo].min())),
        "mean_hi_v": mean_hi,
        "mean_lo_v": mean_lo,
        "ignd_hi": _time_mean(t[r_hi], ig[r_hi]),
        "ignd_lo": _time_mean(t[r_lo], ig[r_lo]),
        "ien_max": float(max(ien[r_hi].max(), ien[r_lo].max())),
        "ien_avg": _time_mean(t, ien),
        "ien_pk": float(np.max(ien[ien_pk_m])),
    }


def line_step_single(plot: Plot, tstop: float, *, dc_hi: float, dc_lo: float) -> dict:
    """Single-DUT line transient (3.80 <-> 5.30 V, 10 us edges, 50 mA)."""
    t = _time_axis(plot, tstop, "line-step")
    vo = plot.real("vout").astype(float)
    ig = plot.real("i(vgnd)").astype(float)
    ien = np.abs(plot.real("i(ven)").astype(float))
    r_up = (t >= 160e-6) & (t <= 198e-6)
    r_dn = (t >= tstop - 40e-6) & (t <= tstop)
    ien_pk_m = ((t >= 5e-6) & (t < 50e-6)) | ((t >= 65e-6) & (t < 200e-6)) | (t >= 215e-6)
    if not (np.any(r_up) and np.any(r_dn) and np.any(ien_pk_m)):
        raise MeasurementError("line-step waveform missing window")
    mean_up = _time_mean(t[r_up], vo[r_up])
    mean_dn = _time_mean(t[r_dn], vo[r_dn])
    return {
        "max_dev_v": float(np.max(np.abs(vo - VOUT_TARGET_V))),
        "max_settle_s": max(
            _settle_after(t, vo, 50e-6, 200e-6, dc_hi, STEP_SETTLE_BAND_V),
            _settle_after(t, vo, 200e-6, tstop, dc_lo, STEP_SETTLE_BAND_V),
        ),
        "max_ripple_v": float(max(vo[r_up].max() - vo[r_up].min(), vo[r_dn].max() - vo[r_dn].min())),
        "end_v": mean_dn,
        "mean_hi_v": mean_up,
        "mean_lo_v": mean_dn,
        "ignd_hi": _time_mean(t[r_up], ig[r_up]),
        "ignd_lo": _time_mean(t[r_dn], ig[r_dn]),
        "ien_avg": _time_mean(t, ien),
        "ien_pk": float(np.max(ien[ien_pk_m])),
    }


def cap_stab_single(plot: Plot, tstop: float) -> dict:
    """Single-DUT 0 mA capacitive stability under 50 mV supply step."""
    t = _time_axis(plot, tstop, "cap-stab")
    vo = plot.real("vout").astype(float)
    ig = plot.real("i(vgnd)").astype(float)
    ien = np.abs(plot.real("i(ven)").astype(float))
    fin_m = (t >= tstop - 50e-6) & (t <= tstop)
    ien_pk_m = ((t >= 5e-6) & (t < 50e-6)) | ((t >= 56e-6) & (t < 150e-6)) | (t >= 156e-6)
    return {
        "mean_v": _time_mean(t[fin_m], vo[fin_m]),
        "ripple_v": float(vo[fin_m].max() - vo[fin_m].min()),
        "max_dev_v": float(np.max(np.abs(vo - VOUT_TARGET_V))),
        "final_iq": _time_mean(t[fin_m], ig[fin_m]),
        "ien_avg": _time_mean(t, ien),
        "ien_pk": float(np.max(ien[ien_pk_m])),
    }
