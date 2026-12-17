"""GF180MCU raw reader and terminal stress checks adapted from the TPS2052 task."""

from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np

TOP = "canfd_bus_trx"
TOP_PINS = ["vcc", "vio", "vss", "txd", "rxd", "canh", "canl", "stb"]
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
JUNCTION_FORWARD_DC_MAX_V = 0.40
JUNCTION_FORWARD_TRAN_MAX_V = 0.70
NWELL_FORWARD_MAX_V = 0.40  # unconditional DC + transient global-0 N-well check
RULE_TOLERANCE_V = 1e-3


class MeasurementError(Exception):
    pass


# ---- NaN-safe numeric helpers ----------------------------------------------------------------------------------


def safe_max(*vals: float | None) -> float:
    out = -math.inf
    seen = False
    for v in vals:
        if v is None:
            continue
        seen = True
        if math.isnan(v):
            return math.nan
        out = max(out, v)
    return out if seen else math.nan


def safe_min(*vals: float | None) -> float:
    out = math.inf
    seen = False
    for v in vals:
        if v is None:
            continue
        seen = True
        if math.isnan(v):
            return math.nan
        out = min(out, v)
    return out if seen else math.nan


def finite_array(arr: np.ndarray, name: str) -> np.ndarray:
    a = np.asarray(arr, dtype=float)
    if a.size == 0 or not np.all(np.isfinite(a)):
        raise MeasurementError(f"non-finite or empty waveform for {name}")
    return a


# ---- binary raw reader -----------------------------------------------------------------------------------------


class Plot:
    """The vectors of one analysis, under canonical lower-case names."""

    def __init__(
        self, vectors: dict[str, np.ndarray], name: str = "", scale_name: str = ""
    ):
        self.vectors = vectors
        self.name = name
        self.scale_name = scale_name

    def __contains__(self, name: str) -> bool:
        return name in self.vectors

    def __getitem__(self, name: str) -> np.ndarray:
        if name not in self.vectors:
            raise MeasurementError(f"{name} is missing from the simulation results")
        return self.vectors[name]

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
            raise MeasurementError(
                f"{path}: {len(names)} variable names for {count} variables, {points} points"
            )
        complex_data = "complex" in fields.get("flags", "").lower()
        width = 16 if complex_data else 8
        start = marker + len(b"Binary:\n")
        end = start + count * points * width
        if end > len(blob):
            raise MeasurementError(f"{path}: truncated raw file")
        data = np.frombuffer(
            blob[start:end], dtype=np.complex128 if complex_data else np.float64
        )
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


# ---- signoff SOA ratings (MOS + BJT + pn-junction forward bias) ------------------------------------------------


def rating_violations(
    mos_devices: list[dict],
    bjt_devices: list[dict],
    plot: Plot,
    label: str,
    is_tran: bool = False,
    check_t0_dc: bool = False,
) -> list[str]:
    """Check model-specific MOS and BJT SOA and pn-junction ratings over every point of `plot`.

    DC/OP checks (and the t=0 DCOP point of non-UIC transient plots when `check_t0_dc=True`)
    enforce <= 0.40 V on MOS/BJT pn junctions; transient checks allow <= 0.70 V on internal
    switching MOS/BJT pn junctions while unconditionally enforcing global-0 PMOS N-well
    forward bias v(0) - v(b) <= 0.40 V across all analyses.
    """
    found: list[str] = []
    junc_lim = JUNCTION_FORWARD_TRAN_MAX_V if is_tran else JUNCTION_FORWARD_DC_MAX_V
    v_zero = plot.node("0")

    def report(
        path: str, model: str, what: str, values: np.ndarray, limit: float
    ) -> None:
        if not np.all(np.isfinite(values)):
            found.append(f"{label}: {path} ({model}) {what} is non-finite")
            return
        worst = int(np.argmax(values))
        if values[worst] > limit + RULE_TOLERANCE_V:
            where = (
                f" at t={plot.real('time')[worst]:.4g} s"
                if ("time" in plot and len(values) > 1)
                else ""
            )
            found.append(
                f"{label}: {path} ({model}) {what} {values[worst]:.3f} V exceeds {limit:g} V{where}"
            )

    def report_junc(path: str, model: str, what: str, values: np.ndarray) -> None:
        if not np.all(np.isfinite(values)):
            found.append(f"{label}: {path} ({model}) {what} is non-finite")
            return
        if (
            is_tran
            and check_t0_dc
            and len(values) > 0
            and values[0] > JUNCTION_FORWARD_DC_MAX_V + RULE_TOLERANCE_V
        ):
            found.append(
                f"{label}: {path} ({model}) {what} {values[0]:.3f} V exceeds "
                f"{JUNCTION_FORWARD_DC_MAX_V:g} V at t=0 DCOP"
            )
        report(path, model, what, values, junc_lim)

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
        report_junc(
            path, model, "source-bulk junction forward bias", sign * (v["b"] - v["s"])
        )
        report_junc(
            path, model, "drain-bulk junction forward bias", sign * (v["b"] - v["d"])
        )
        if pol == "p":
            report(
                path,
                model,
                "N-well-to-substrate forward bias (v(0)-Vb)",
                v_zero - v["b"],
                NWELL_FORWARD_MAX_V,
            )

    for dev in bjt_devices:
        model = dev["model"]
        path = dev["path"]
        pins = dev["pins"]
        if dev["kind"] == "pnp":
            vc, vb, ve = (
                plot.node(pins["c"]),
                plot.node(pins["b"]),
                plot.node(pins["e"]),
            )
            report(path, model, "|Vec|", np.abs(ve - vc), BJT_MAX_V)
            report(path, model, "|Vbc|", np.abs(vb - vc), BJT_MAX_V)
            report(path, model, "|Veb|", np.abs(ve - vb), BJT_MAX_V)
            report_junc(path, model, "collector-base forward bias (Vc-Vb)", vc - vb)
            report_junc(path, model, "collector-emitter forward bias (Vc-Ve)", vc - ve)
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
            report_junc(
                path, model, "substrate-collector forward bias (Vs-Vc)", vs - vc
            )
            report_junc(path, model, "substrate-base forward bias (Vs-Vb)", vs - vb)
            report_junc(path, model, "substrate-emitter forward bias (Vs-Ve)", vs - ve)
    return found


# ---- helper math -----------------------------------------------------------------------------------------------
