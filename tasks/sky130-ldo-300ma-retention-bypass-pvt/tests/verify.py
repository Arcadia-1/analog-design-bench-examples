#!/usr/bin/env python3
"""Signoff of /app/circuit.spi, a 300 mA low-dropout regulator with retention and bypass modes.

Runs the benches in benches/ at the nominal point, the PVT points, the two
bias-tolerance points and the mismatch Monte Carlo runs, and scores the design
against SPEC.
"""

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from utils import write_results

TASK_ID = "sky130-ldo-300ma-retention-bypass-pvt"
SUBCKT = "ldo"
DUT_FILE = "/app/circuit.spi"
BENCHES = Path(__file__).resolve().parent / "benches"
REPORT_DIR = Path("/logs/verifier/reports/analog-signoff")

COND = {
    "model_lib": "/opt/sky130/continuous/sky130.lib.spice",
    "vdd": 1.8,
    "temperature": 27.0,
    "vddret_fraction": 0.5,
    "gain": 2.0,                       # VOUT = gain * VREF
    "vref": 0.6,
    "vref_codes": [0.54, 0.6, 0.6525],
    "ibias": 5e-6,
    "ibias_tolerance": 0.1,
    "r_ref": 1e4,
    "r_ctl": 1e3,
    "iload_min": 5e-3,
    "iload_typ": 0.2,
    "iload_max": 0.3,
    "iret": 5e-4,
    "cl": 15e-9,
    "cl_list": [5e-9, 15e-9, 50e-9],
    "dropout_headroom_v": 0.2,
    "psr": {"f_start": 10.0, "f_stop": 1e7, "points_per_decade": 20,
            "band_lf": [10.0, 1e4], "band_hf": [1e4, 1e6]},
    "zout": {"f_start": 10.0, "f_stop": 1e9, "points_per_decade": 40},
    "noise": {"iload": 0.2, "f_start": 10.0, "f_stop": 1e5, "points_per_decade": 20},
    "step": {"i_lo": 5e-3, "i_hi": 0.3, "edge_s": 1e-8, "t_up_s": 5e-6, "hold_s": 2e-5,
             "tstep_s": 1e-9, "tmax_s": 5e-9},
    # Load step between the typical and the maximum load, same timing, into every load capacitor.
    "step_high": {"i_lo": 0.2, "i_hi": 0.3},
    # VREF of the load steps: the top code below the nominal VDD, the nominal code at it, the bottom code above it.
    "vref_by_supply": {"low": 0.6525, "nominal": 0.6, "high": 0.54},
    # The 5 to 300 mA steps run a second time after an enable edge: the transient starts in OFF, en rises at t_en_s
    # with a 1 us edge, and the steps of "step" start after_en_s after the start of that edge.
    "step_after_enable": {"t_en_s": 5e-5, "en_edge_s": 1e-6, "after_en_s": 2e-3, "tstep_s": 1e-8, "tmax_s": 2e-7},
    # Start-up: the record runs 10 ms after the en edge; from 4 ms on the output is held to the ripple limit and
    # the supply and pin currents are averaged.  At the end of the record the load steps to "tone.iload" and,
    # settle_s later, VDD carries a tone of amplitude_v (VDD +/- A (1 - cos), toward the middle of the supply range),
    # for the supply rejection after an enable edge; the tone's first skip_periods are not used.
    "startup": {"iload": 0.2, "t_en_s": 5e-5, "edge_s": 1e-6, "record_s": 1e-2, "observe_from_s": 4e-3,
                "tstep_s": 1e-7, "tmax_s": 5e-7,
                "tone": {"iload": 0.3, "settle_s": 2e-4, "freq_hz": 1e4, "amplitude_v": 5e-3, "periods": 10,
                         "skip_periods": 2}},
    # Mode sequence: (mode, dwell in seconds).  Every change of mode passes through OFF.  The ON phases run at
    # the VREF codes in "vref_on", in order; VREF changes at the start of the OFF phase before each ON phase.
    "sequence": {"phases": [["off", 1e-4], ["on", 1.5e-3], ["off", 2e-4], ["byp", 5e-4], ["off", 2e-4],
                            ["on", 1.5e-3], ["off", 2e-4], ["ret", 5e-4], ["off", 2e-4], ["on", 1.5e-3]],
                 "vref_on": [0.6, 0.6525, 0.54],
                 "edge_s": 1e-6, "tstep_s": 1e-7, "tmax_s": 5e-7, "level_window_fraction": 0.2},
    # The vertices of the supply and temperature ranges at the four process corners other than tt.
    "pvt": {"corners": ["ff", "ss", "fs", "sf"], "supplies": [1.62, 1.98], "temperatures": [-40.0, 125.0]},
    "mc": {"corner": "tt_mm", "runs": 30, "seed": 71000},
    "run_timeout_s": 120.0,
    "run_timeout_limit": 3,
    "signoff_budget_s": 900.0,
}
SPEC = {
    "accuracy_max_v": 0.012,
    "dropout_droop_max_fraction": 0.02,
    "supply_current_max_a": 1.2e-3,
    "standby_current_max_a": 5e-6,
    "off_vout_max_v": 0.1,
    "bypass_drop_max_fraction": 0.02,
    "retention_error_max_fraction": 0.02,
    "pin_current_max_a": 1e-6,
    "psr_lf_max_db": -30.0,
    "psr_hf_max_db": -20.0,
    "zout_max_ohm": 10.0,
    "zout_peaking_max": 2.5,
    "noise_max_vrms": 1e-4,
    "transient_deviation_max_v": 0.3,
    "settle_band_v": 0.012,
    "settle_max_s": 1e-5,
    "startup_max_s": 1e-3,
    "startup_overshoot_max_v": 0.1,
    "mismatch_sigma_max_v": 0.008,
}


# ======================================================================
# ngspice decks and raw files
# ======================================================================

TOKEN = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
# ngspice reads ./.spiceinit in preference to ~/.spiceinit, so every work directory gets one.
SPICEINIT = "set ngbehavior=hsa\nset num_threads=1\n"


class SpiceError(RuntimeError):
    """Raised when ngspice fails, times out, or a deck leaves a token unresolved."""


def spice_value(value: object) -> str:
    if isinstance(value, float):
        return f"{value:.10g}"
    if isinstance(value, (list, tuple)):
        return " ".join(spice_value(item) for item in value)
    return str(value)


def render(template: str, tokens: dict[str, object]) -> str:
    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in tokens:
            raise SpiceError(f"template token {{{{{key}}}}} has no value")
        return spice_value(tokens[key])

    return TOKEN.sub(replace, template)


@dataclass
class Plot:
    name: str
    vectors: dict[str, np.ndarray]

    def __getitem__(self, key: str) -> np.ndarray:
        return self.vectors[key.lower()]

    @property
    def scale(self) -> np.ndarray:
        return next(iter(self.vectors.values()))

    def value(self, key: str) -> float:
        return float(np.real(self[key][0]))


def read_raw(path: Path) -> list[Plot]:
    """Read every plot of an ngspice ASCII raw file, in file order."""
    lines = path.read_text(errors="replace").splitlines()
    plots: list[Plot] = []
    index = 0
    while index < len(lines):
        if not lines[index].startswith("Title:"):
            index += 1
            continue
        header: dict[str, str] = {}
        index += 1
        while index < len(lines) and not lines[index].startswith("Variables:"):
            key, _, value = lines[index].partition(":")
            header[key.strip().lower()] = value.strip()
            index += 1
        count = int(header["no. variables"])
        points = int(header["no. points"])
        is_complex = "complex" in header.get("flags", "").lower()
        names = [lines[index + 1 + k].split()[1].lower() for k in range(count)]
        index += 1 + count
        while index < len(lines) and not lines[index].startswith("Values:"):
            index += 1
        index += 1
        words: list[str] = []
        needed = points * (count + 1)
        while index < len(lines) and len(words) < needed:
            if lines[index].startswith("Title:"):
                break
            words.extend(lines[index].split())
            index += 1
        if len(words) < needed:
            raise SpiceError(f"{path.name}: plot '{header.get('plotname')}' is truncated")
        table = np.array(words[:needed], dtype=object).reshape(points, count + 1)[:, 1:]
        if is_complex:
            pairs = np.array([word.split(",") for word in table.ravel()], dtype=float).reshape(points, count, 2)
            data = pairs[..., 0] + 1j * pairs[..., 1]
        else:
            data = table.astype(float)
        vectors = {name: data[:, column] for column, name in enumerate(names)}
        if is_complex:
            vectors[names[0]] = vectors[names[0]].real  # the scale stays real in a complex plot
        plots.append(Plot(header.get("plotname", ""), vectors))
    return plots


def tail(text: str, lines: int = 20) -> str:
    return "\n".join(text.splitlines()[-lines:])


def run_deck(text: str, work: Path, name: str, timeout: float) -> list[Plot]:
    """Write ``text`` to ``work/name.spi``, run ngspice and read the ``name.raw`` the bench writes."""
    work.mkdir(parents=True, exist_ok=True)
    (work / ".spiceinit").write_text(SPICEINIT)
    deck = work / f"{name}.spi"
    raw = work / f"{name}.raw"
    if raw.exists():
        raw.unlink()
    deck.write_text(text)
    try:
        result = subprocess.run(
            ["ngspice", "-b", deck.name],
            cwd=work,
            env=dict(os.environ, OMP_NUM_THREADS="1"),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise SpiceError(f"ngspice did not finish {deck.name} within {timeout:.0f} s") from exc
    log = result.stdout
    if result.returncode != 0 or not raw.exists():
        raise SpiceError(f"ngspice failed on {deck.name}\n{tail(log)}")
    if "source stepping failed" in log:   # gmin and source stepping both failed: no DC operating point
        raise SpiceError(f"ngspice found no DC operating point in {deck.name}\n{tail(log)}")
    plots = read_raw(raw)
    for plot in plots:
        for name_, vector in plot.vectors.items():
            if not np.all(np.isfinite(vector)):
                raise SpiceError(f"{deck.name}: non-finite values in {name_}")
    return plots


# ======================================================================
# measurements
# ======================================================================

def db(value) -> np.ndarray:
    return 20.0 * np.log10(np.maximum(np.abs(value), 1e-300))


def band_max(freq: np.ndarray, y: np.ndarray, lo: float, hi: float) -> float:
    """Largest ``y`` for lo <= f <= hi, with the band edges interpolated on a log axis."""
    inside = (freq >= lo) & (freq <= hi)
    edges = np.interp(np.log10([lo, hi]), np.log10(freq), y)
    return float(max(np.max(y[inside]) if inside.any() else -math.inf, edges[0], edges[1]))


def settle_time(t: np.ndarray, v: np.ndarray, t_start: float, t_end: float, target: float,
                band: float) -> float | None:
    """Time after ``t_start`` from which ``v`` stays within ``target +/- band`` until ``t_end``;
    ``None`` when it is outside the band at ``t_end``."""
    mask = (t >= t_start) & (t <= t_end)
    tt, vv = t[mask], v[mask]
    if len(tt) < 2:
        return None
    outside = np.abs(vv - target) > band
    if outside[-1]:
        return None
    hits = np.nonzero(outside)[0]
    if not len(hits):
        return 0.0
    last = hits[-1]
    e0, e1 = abs(vv[last] - target) - band, abs(vv[last + 1] - target) - band
    frac = 0.0 if e0 == e1 else e0 / (e0 - e1)
    return float(tt[last] + frac * (tt[last + 1] - tt[last]) - t_start)


def window(t: np.ndarray, v: np.ndarray, t0: float, t1: float) -> np.ndarray:
    """Samples of ``v`` for t0 <= t <= t1, with both ends interpolated."""
    inside = (t > t0) & (t < t1)
    return np.concatenate(([np.interp(t0, t, v)], v[inside], [np.interp(t1, t, v)]))


def mean_over(t: np.ndarray, v: np.ndarray, t0: float, t1: float) -> float:
    """Time average of ``v`` from t0 to t1 (trapezoidal, both ends interpolated)."""
    inside = (t > t0) & (t < t1)
    tt = np.concatenate(([t0], t[inside], [t1]))
    vv = window(t, v, t0, t1)
    return float(np.sum((vv[1:] + vv[:-1]) * np.diff(tt)) / 2.0 / (t1 - t0))


def window_currents(plot: "Plot", t0: float, t1: float, iload: float) -> tuple[float, dict[str, float]]:
    """Over t0..t1 of a transient that wrote VOUT, the supply and pin currents and the mode-input nodes: the time
    average of the current from vdd minus the load current, and abs(time average) of the current at vref, en,
    ret, byp and vddret."""
    t, v, r_ctl = plot.scale, np.real(plot["v(vout)"]), COND["r_ctl"]
    supply = (mean_over(t, -np.real(plot["i(vdd)"]), t0, t1)
              - mean_over(t, iload * np.tanh(v / 0.1), t0, t1))
    waves = {"vref": -np.real(plot["i(vref)"]),
             "en": (np.real(plot["v(ens)"]) - np.real(plot["v(en)"])) / r_ctl,
             "ret": (np.real(plot["v(rts)"]) - np.real(plot["v(ret)"])) / r_ctl,
             "byp": (np.real(plot["v(bys)"]) - np.real(plot["v(byp)"])) / r_ctl,
             "vddret": -np.real(plot["i(vret)"])}
    return supply, {pin: abs(mean_over(t, wave, t0, t1)) for pin, wave in waves.items()}


def ripple_rms(t: np.ndarray, v: np.ndarray, t0: float, t1: float, samples: int = 2001) -> float:
    """RMS of ``v`` about its least-squares cubic from t0 to t1, on a uniform time grid: what is left of the
    output once its level and a slow approach to the final level are taken out."""
    grid = np.linspace(t0, t1, samples)
    level = np.interp(grid, t, v)
    x = (grid - t0) / (t1 - t0)
    fit = np.polyval(np.polyfit(x, level, 3), x)
    return float(np.sqrt(np.mean((level - fit) ** 2)))


def tone_amplitude(t: np.ndarray, v: np.ndarray, t0: float, t1: float, freq: float, samples: int = 4001) -> float:
    """Amplitude of the component of ``v`` at ``freq`` from t0 to t1: least-squares fit of a cubic (level and slow
    drift) plus a sine and a cosine at ``freq``, on a uniform time grid."""
    grid = np.linspace(t0, t1, samples)
    level = np.interp(grid, t, v)
    x = (grid - t0) / (t1 - t0)
    phase = 2.0 * math.pi * freq * (grid - t0)
    basis = np.column_stack([np.ones_like(x), x, x ** 2, x ** 3, np.sin(phase), np.cos(phase)])
    coef = np.linalg.lstsq(basis, level, rcond=None)[0]
    return float(math.hypot(coef[4], coef[5]))


def require_stop(plot: "Plot", t_stop: float, deck: str) -> None:
    """A transient must reach its stop time: the windows read the record up to it."""
    if len(plot.scale) < 2 or plot.scale[-1] < t_stop * (1.0 - 1e-9):
        raise SpiceError(f"{deck}: the transient ended at {plot.scale[-1] if len(plot.scale) else 0:.6g} s, "
                         f"before its stop time {t_stop:.6g} s")


# ======================================================================
# tests
# ======================================================================
# Each test renders one bench from benches/, runs it and returns its metrics.
# Metric names carry SI units in their suffix.

@dataclass(frozen=True)
class Point:
    corner: str
    vdd: float
    temp: float
    ibias: float = COND["ibias"]

    @property
    def tag(self) -> str:
        temp = f"m{abs(self.temp):g}" if self.temp < 0 else f"{self.temp:g}"
        tag = f"{self.corner}_{self.vdd:.2f}v_{temp}c".replace(".", "p")
        if self.ibias != COND["ibias"]:
            tag += f"_ibias{self.ibias * 1e6:.2f}ua".replace(".", "p")
        return tag

    @property
    def vddret(self) -> float:
        return COND["vddret_fraction"] * self.vdd


@dataclass
class Context:
    point: Point
    work: Path
    deadline: float
    seed: int | None = None

    def run(self, bench: str, name: str, **extra: object) -> list[Plot]:
        remaining = self.deadline - time.time()
        if remaining <= 1.0:
            raise SpiceError("the signoff time budget ran out before this run started")
        tokens: dict[str, object] = {
            "SEED_OPTION": "* nominal models (no Monte Carlo seed)" if self.seed is None
                           else f".option seed={self.seed}",
            "MODEL_LIB": COND["model_lib"],
            "CORNER": self.point.corner,
            "DUT_FILE": DUT_FILE,
            "DUT": SUBCKT,
            "TEMP": self.point.temp,
            "VDD": self.point.vdd,
            "VDD_AC": "",
            "VDD_TRAN": "",
            "VDDRET": self.point.vddret,
            "VREF": COND["vref"],
            "IBIAS": self.point.ibias,
            "R_REF": COND["r_ref"],
            "R_CTL": COND["r_ctl"],
            "CL": COND["cl"],
            **extra,
            "RAW": f"{name}.raw",
        }
        tokens["FIXTURE"] = render((BENCHES / "fixture.inc").read_text().rstrip("\n"), tokens)
        deck = render((BENCHES / bench).read_text(), tokens)
        return run_deck(deck, self.work, name, min(COND["run_timeout_s"], remaining))


def static_row(plot: Plot, iload_command: float) -> dict[str, float]:
    """Pin voltages and currents of one operating point; currents are positive into the DUT pin."""
    vout = plot.value("v(vout)")
    r_ctl = COND["r_ctl"]
    return {
        "vout_v": vout,
        "iload_a": iload_command * math.tanh(vout / 0.1),
        "i_vdd_a": -plot.value("i(vdd)"),
        "i_vddret_a": -plot.value("i(vret)"),
        "i_vref_a": -plot.value("i(vref)"),
        "i_en_a": (plot.value("v(ens)") - plot.value("v(en)")) / r_ctl,
        "i_ret_a": (plot.value("v(rts)") - plot.value("v(ret)")) / r_ctl,
        "i_byp_a": (plot.value("v(bys)") - plot.value("v(byp)")) / r_ctl,
        "v_ibias_v": plot.value("v(ibias)"),
    }


def static_points(ctx: Context) -> dict:
    """LDO-01: regulation grid, no-load point, dropout point, OFF, bypass and retention."""
    c = COND
    vrefs = c["vref_codes"]
    loads = [c["iload_min"], c["iload_typ"], c["iload_max"]]
    vref_max = max(vrefs)
    vdd_dropout = c["gain"] * vref_max + c["dropout_headroom_v"]
    plots = ctx.run("tb_dc.spi", "ldo01", VREF_LIST=vrefs, ILOAD_LIST=loads, VREF_NOM=c["vref"],
                    VREF_MAX=vref_max, VDD_DROPOUT=vdd_dropout, VDDRET_DROPOUT=c["vddret_fraction"] * vdd_dropout,
                    ILOAD_MIN=c["iload_min"], ILOAD_MAX=c["iload_max"], IRET=c["iret"])
    grid_size = len(vrefs) * len(loads)
    if len(plots) != grid_size + 5:
        raise SpiceError(f"tb_dc wrote {len(plots)} operating points, expected {grid_size + 5}")
    grid = []
    for k, plot in enumerate(plots[:grid_size]):
        vref, load = vrefs[k // len(loads)], loads[k % len(loads)]
        row = static_row(plot, load)
        row.update(vref_v=vref, iload_command_a=load, error_v=row["vout_v"] - c["gain"] * vref,
                   supply_current_a=row["i_vdd_a"] - row["iload_a"])
        grid.append(row)
    idle = static_row(plots[grid_size], 0.0)
    drop = static_row(plots[grid_size + 1], c["iload_max"])
    off = static_row(plots[grid_size + 2], c["iload_min"])
    byp = static_row(plots[grid_size + 3], c["iload_min"])
    ret = static_row(plots[grid_size + 4], c["iret"])
    states = grid + [idle, drop, off, byp, ret]
    worst_error = max(grid, key=lambda row: abs(row["error_v"]))
    pin_currents = {"vddret (ON)": max(abs(row["i_vddret_a"]) for row in grid + [idle]),
                    "vddret (dropout)": abs(drop["i_vddret_a"]), "vddret (BYPASS)": abs(byp["i_vddret_a"])}
    for pin in ("vref", "en", "ret", "byp"):
        pin_currents[pin] = max(abs(row[f"i_{pin}_a"]) for row in states)
    worst_pin = max(pin_currents, key=pin_currents.get)
    supply_currents = ([idle["i_vdd_a"] - idle["iload_a"], drop["i_vdd_a"] - drop["iload_a"]]
                       + [row["supply_current_a"] for row in grid])
    target_dropout = c["gain"] * vref_max
    return {"metrics": {
        "accuracy_error_max_v": abs(worst_error["error_v"]),
        "accuracy_error_at": f"VREF {worst_error['vref_v']:g} V, {worst_error['iload_command_a'] * 1e3:g} mA",
        "vout_nominal_v": {f"{row['iload_command_a']:g}": row["vout_v"] for row in grid
                           if row["vref_v"] == c["vref"]},
        "supply_current_max_a": max(supply_currents),
        "supply_current_min_a": min(supply_currents),
        "supply_current_idle_a": idle["i_vdd_a"],
        "dropout_vout_v": drop["vout_v"],
        "dropout_droop_fraction": (target_dropout - drop["vout_v"]) / target_dropout,
        "dropout_error_fraction": abs(target_dropout - drop["vout_v"]) / target_dropout,
        "off_current_a": abs(off["i_vdd_a"]) + abs(off["i_vddret_a"]),
        "off_vout_v": off["vout_v"],
        "bypass_drop_fraction": (ctx.point.vdd - byp["vout_v"]) / ctx.point.vdd,
        "bypass_supply_current_a": byp["i_vdd_a"] - byp["iload_a"],
        "bypass_vddret_current_a": abs(byp["i_vddret_a"]),
        "dropout_vddret_current_a": abs(drop["i_vddret_a"]),
        "retention_error_fraction": abs(ret["vout_v"] - ctx.point.vddret) / ctx.point.vddret,
        "retention_vdd_current_a": abs(ret["i_vdd_a"]),
        # Everything RETENTION draws beyond the load: abs(I(vdd)) + abs(I(vddret) - load current).
        "retention_quiescent_a": abs(ret["i_vdd_a"]) + abs(ret["i_vddret_a"] - ret["iload_a"]),
        "pin_current_max_a": pin_currents[worst_pin],
        "pin_current_at": worst_pin,
        "ibias_pin_v": idle["v_ibias_v"],
        "grid": grid,
    }}


def supply_rejection(ctx: Context) -> dict:
    """LDO-02: PSR at every load and load capacitor."""
    c, p = COND, COND["psr"]
    loads = [c["iload_min"], c["iload_typ"], c["iload_max"]]
    caps = c["cl_list"]
    plots = ctx.run("tb_psr.spi", "ldo02", VDD_AC="AC 1", ILOAD_LIST=loads, CL_LIST=caps, F_START=p["f_start"],
                    F_STOP=p["f_stop"], POINTS_PER_DECADE=p["points_per_decade"])
    if len(plots) != len(loads) * len(caps):
        raise SpiceError(f"tb_psr wrote {len(plots)} plots, expected {len(loads) * len(caps)}")
    cases = []
    for k, plot in enumerate(plots):
        freq, psr = plot.scale, db(plot["v(vout)"])
        cases.append({"iload_a": loads[k // len(caps)], "cl_f": caps[k % len(caps)],
                      "psr_lf_max_db": band_max(freq, psr, *p["band_lf"]),
                      "psr_hf_max_db": band_max(freq, psr, *p["band_hf"]),
                      "psr_above_band_max_db": band_max(freq, psr, p["band_hf"][1], p["f_stop"])})

    def worst(key: str) -> tuple[float, str]:
        case = max(cases, key=lambda case: case[key])
        return case[key], f"{case['iload_a'] * 1e3:g} mA, {case['cl_f'] * 1e9:g} nF"

    (lf, lf_at), (hf, hf_at) = worst("psr_lf_max_db"), worst("psr_hf_max_db")
    return {"metrics": {
        "psr_lf_max_db": lf,
        "psr_lf_max_at": lf_at,
        "psr_hf_max_db": hf,
        "psr_hf_max_at": hf_at,
        "psr_above_band_max_db": max(case["psr_above_band_max_db"] for case in cases),
        "cases": cases,
    }}


def output_impedance(ctx: Context) -> dict:
    """LDO-03: closed-loop output impedance at every load and load capacitor, and output noise."""
    c, z, n = COND, COND["zout"], COND["noise"]
    loads = [c["iload_min"], c["iload_typ"], c["iload_max"]]
    caps = c["cl_list"]
    plots = ctx.run("tb_zout.spi", "ldo03", ILOAD_LIST=loads, CL_LIST=caps, F_START=z["f_start"],
                    F_STOP=z["f_stop"], POINTS_PER_DECADE=z["points_per_decade"], ILOAD_NOISE=n["iload"],
                    CL_NOISE=c["cl"], NOISE_F_START=n["f_start"], NOISE_F_STOP=n["f_stop"],
                    NOISE_POINTS_PER_DECADE=n["points_per_decade"])
    if len(plots) != len(loads) * len(caps) + 1:
        raise SpiceError(f"tb_zout wrote {len(plots)} plots, expected {len(loads) * len(caps) + 1}")
    cases = []
    for k, plot in enumerate(plots[:-1]):
        load, cap = loads[k // len(caps)], caps[k % len(caps)]
        freq, mag = plot.scale, np.abs(plot["v(vout)"])
        ratio = mag * 2.0 * math.pi * freq * cap
        i_z, i_r = int(np.argmax(mag)), int(np.argmax(ratio))
        cases.append({"iload_a": load, "cl_f": cap, "zout_dc_ohm": float(mag[0]),
                      "zout_max_ohm": float(mag[i_z]), "zout_max_hz": float(freq[i_z]),
                      "peaking": float(ratio[i_r]), "peaking_hz": float(freq[i_r])})
    worst_z = max(cases, key=lambda case: case["zout_max_ohm"])
    worst_p = max(cases, key=lambda case: case["peaking"])
    noise = float(np.real(plots[-1].scale[0]))  # the Integrated Noise plot holds onoise_total alone
    return {"metrics": {
        "zout_max_ohm": worst_z["zout_max_ohm"],
        "zout_max_at": f"{worst_z['iload_a'] * 1e3:g} mA, {worst_z['cl_f'] * 1e9:g} nF, {worst_z['zout_max_hz']:.3g} Hz",
        "zout_peaking_max": worst_p["peaking"],
        "zout_peaking_at": f"{worst_p['iload_a'] * 1e3:g} mA, {worst_p['cl_f'] * 1e9:g} nF, {worst_p['peaking_hz']:.3g} Hz",
        "zout_dc_max_ohm": max(case["zout_dc_ohm"] for case in cases),
        "noise_vrms": noise,
        "cases": cases,
    }}


def step_response(tran: Plot, t_up: float, t_down: float, t_stop: float, v_lo: float, v_hi: float,
                  i_lo: float, i_hi: float, run: str) -> dict:
    """One load-step transient against the DC output at each load: the excursion and settling after each edge, and
    the supply current, pin currents and ripple over the last 20 % of each hold."""
    s = COND["step"]
    t, v = tran.scale, np.real(tran["v(vout)"])
    band = SPEC["settle_band_v"]
    after_up = window(t, v, t_up, t_down)
    after_down = window(t, v, t_down, t_stop)
    # Supply and pin currents over the last 20 % of each hold: the heavy load before the down edge, the light
    # load before the end of the record.
    tail = COND["sequence"]["level_window_fraction"] * s["hold_s"]
    supplies, ripples, pin_worst = [], [], (0.0, "")
    for label, t1, iload in (("heavy", t_down, i_hi), ("light", t_stop, i_lo)):
        supply, pins = window_currents(tran, t1 - tail, t1, iload)
        supplies.append(supply)
        ripples.append(ripple_rms(t, v, t1 - tail, t1))
        for pin, current in pins.items():
            if current > pin_worst[0]:
                pin_worst = (current, f"{pin} at the end of the {label}-load hold, {run}")
    return {"undershoot_v": float(v_hi - after_up.min()),
            "overshoot_v": float(after_down.max() - v_lo),
            "deviation_max_v": float(max(np.abs(after_up - v_hi).max(), np.abs(after_down - v_lo).max())),
            "settle_up_s": settle_time(t, v, t_up, t_down, v_hi, band),
            "settle_down_s": settle_time(t, v, t_down, t_stop, v_lo, band),
            "supply_current_max_a": max(supplies),
            "supply_current_min_a": min(supplies),
            "ripple_rms_v": max(ripples),
            "pin_current_max_a": pin_worst[0],
            "pin_current_at": pin_worst[1]}


def load_step(ctx: Context, cl: float, i_lo: float | None = None, i_hi: float | None = None,
              vref: float | None = None, name: str | None = None, after_enable: bool = False) -> dict:
    """LDO-04: load step up and down into one load capacitor (5 to 300 mA at the nominal VREF unless given), from
    the DC operating point and, with ``after_enable``, once more after an enable edge from OFF."""
    s = COND["step"]
    i_lo = s["i_lo"] if i_lo is None else i_lo
    i_hi = s["i_hi"] if i_hi is None else i_hi
    vref = COND["vref"] if vref is None else vref
    name = name or f"ldo04_{cl * 1e9:g}n"
    t_up, t_down = s["t_up_s"], s["t_up_s"] + s["hold_s"]
    t_stop = t_down + s["hold_s"]
    plots = ctx.run("tb_load_step.spi", name, CL=cl, VREF=vref, I_LO=i_lo, I_HI=i_hi,
                    T_EDGE=s["edge_s"], T_UP=t_up, T_UP_END=t_up + s["edge_s"], T_DOWN=t_down,
                    T_DOWN_END=t_down + s["edge_s"], TSTEP=s["tstep_s"], TSTOP=t_stop, TMAX=s["tmax_s"])
    if len(plots) != 3:
        raise SpiceError(f"tb_load_step wrote {len(plots)} plots, expected 3")
    v_lo, v_hi = plots[0].value("v(vout)"), plots[1].value("v(vout)")
    require_stop(plots[2], t_stop, name)
    runs = {"from the DC operating point": step_response(plots[2], t_up, t_down, t_stop, v_lo, v_hi, i_lo, i_hi,
                                                         "from the DC operating point")}
    if after_enable:
        e = COND["step_after_enable"]
        e_up = e["t_en_s"] + e["after_en_s"]
        e_down = e_up + s["hold_s"]
        e_stop = e_down + s["hold_s"]
        plots = ctx.run("tb_load_step_enable.spi", f"{name}_en", CL=cl, VREF=vref, I_LO=i_lo, I_HI=i_hi,
                        T_EN=e["t_en_s"], T_EN_END=e["t_en_s"] + e["en_edge_s"], T_EDGE=s["edge_s"], T_UP=e_up,
                        T_UP_END=e_up + s["edge_s"], T_DOWN=e_down, T_DOWN_END=e_down + s["edge_s"],
                        TSTEP=e["tstep_s"], TSTOP=e_stop, TMAX=e["tmax_s"])
        if len(plots) != 1:
            raise SpiceError(f"tb_load_step_enable wrote {len(plots)} plots, expected 1")
        require_stop(plots[0], e_stop, f"{name}_en")
        runs["after an enable edge"] = step_response(plots[0], e_up, e_down, e_stop, v_lo, v_hi, i_lo, i_hi,
                                                     "after an enable edge")

    def worst_of(key: str) -> float | None:
        values = [res[key] for res in runs.values()]
        return None if any(value is None for value in values) else max(values)

    deviation_run = max(runs, key=lambda run: runs[run]["deviation_max_v"])
    settle_up, settle_down = worst_of("settle_up_s"), worst_of("settle_down_s")
    settle = None if settle_up is None or settle_down is None else max(settle_up, settle_down)
    # The first run in which an edge does not settle, or else the run that sets the settling time.
    unsettled = [run for run, res in runs.items() if res["settle_up_s"] is None or res["settle_down_s"] is None]
    settle_run = unsettled[0] if unsettled else max(
        runs, key=lambda run: max(runs[run]["settle_up_s"], runs[run]["settle_down_s"]))
    pin_run = max(runs, key=lambda run: runs[run]["pin_current_max_a"])
    return {"metrics": {
        "vout_dc_light_v": v_lo,
        "vout_dc_heavy_v": v_hi,
        "undershoot_v": max(res["undershoot_v"] for res in runs.values()),
        "overshoot_v": max(res["overshoot_v"] for res in runs.values()),
        "deviation_max_v": runs[deviation_run]["deviation_max_v"],
        "deviation_max_run": deviation_run,
        "settle_up_s": settle_up,
        "settle_down_s": settle_down,
        "settle_max_s": settle,
        "settle_max_run": settle_run,
        "supply_current_max_a": max(res["supply_current_max_a"] for res in runs.values()),
        "supply_current_min_a": min(res["supply_current_min_a"] for res in runs.values()),
        "ripple_rms_v": max(res["ripple_rms_v"] for res in runs.values()),
        "pin_current_max_a": runs[pin_run]["pin_current_max_a"],
        "pin_current_at": runs[pin_run]["pin_current_at"],
        "vref_v": vref,
        "cl_f": cl,
        "runs": runs,
    }}


def supply_vref(point: "Point") -> float:
    """VREF of the load steps at this point's supply."""
    codes = COND["vref_by_supply"]
    return codes["high"] if point.vdd > COND["vdd"] else codes["low"] if point.vdd < COND["vdd"] else codes["nominal"]


def high_load_step(ctx: Context, cl: float) -> dict:
    """LDO-08: load step between the typical and the maximum load into one load capacitor."""
    h = COND["step_high"]
    return load_step(ctx, cl, i_lo=h["i_lo"], i_hi=h["i_hi"], vref=supply_vref(ctx.point), name=f"ldo08_{cl * 1e9:g}n")


def on_entry(t: np.ndarray, v: np.ndarray, t_on: float, t_end: float, target: float) -> tuple[float | None, float]:
    """Time after ``t_on`` to enter and keep the settling band around ``target`` until ``t_end``,
    and the largest excursion above ``target`` in between."""
    time_to_band = settle_time(t, v, t_on, t_end, target, SPEC["settle_band_v"])
    return time_to_band, float(window(t, v, t_on, t_end).max() - target)


def startup(ctx: Context) -> dict:
    """LDO-05: enable from the OFF state at the typical load; then, at the maximum load, the supply rejection of
    the enabled regulator from a tone on VDD."""
    s, tone = COND["startup"], COND["startup"]["tone"]
    t_en = s["t_en_s"]
    t_end = t_en + s["record_s"]                # end of the start-up record; the load steps up here
    t_tone = t_end + tone["settle_s"]           # the tone starts
    period = 1.0 / tone["freq_hz"]
    t_stop = t_tone + tone["periods"] * period
    amp = tone["amplitude_v"]
    # VDD + sign x A (1 - cos(2 pi f (t - t_tone))) from t_tone on: continuous, and toward the middle of the supply
    # range (up from the low supply, down from the nominal and the high supply), so VDD stays inside the range.
    sign = 1.0 if ctx.point.vdd < COND["vdd"] else -1.0
    vdd_tone = (f"SIN({spice_value(ctx.point.vdd + sign * amp)} {spice_value(amp)} {spice_value(tone['freq_hz'])} "
                f"{spice_value(t_tone)} 0 {spice_value(-90.0 * sign)})")
    plot = ctx.run("tb_startup.spi", "ldo05", ILOAD=s["iload"], ILOAD_TONE=tone["iload"], T_EN=t_en,
                   T_EDGE=s["edge_s"], T_EN_END=t_en + s["edge_s"], T_LOAD=t_end, T_LOAD_END=t_end + s["edge_s"],
                   VDD_TRAN=vdd_tone, TSTEP=s["tstep_s"], TSTOP=t_stop, TMAX=s["tmax_s"])[0]
    require_stop(plot, t_stop, "ldo05")
    t, v = plot.scale, np.real(plot["v(vout)"])
    target = COND["gain"] * COND["vref"]
    time_to_band, overshoot = on_entry(t, v, t_en, t_end, target)
    observe = t_en + s["observe_from_s"]
    t_fit = t_tone + tone["skip_periods"] * period   # the tone window: the periods the fit uses
    supply, pins = window_currents(plot, observe, t_end, s["iload"])
    whole, whole_pins = window_currents(plot, t_en, t_end, s["iload"])   # the whole record after the en edge
    supply_tone, tone_pins = window_currents(plot, t_fit, t_stop, tone["iload"])
    pins = {**{pin: current for pin, current in pins.items()},
            **{f"{pin} over the whole record": current for pin, current in whole_pins.items()},
            **{f"{pin} during the tone": current for pin, current in tone_pins.items()}}
    pin = max(pins, key=pins.get)
    vout_tone = tone_amplitude(t, v, t_fit, t_stop, tone["freq_hz"])
    return {"metrics": {"startup_time_s": time_to_band, "startup_overshoot_v": overshoot,
                        "vout_final_v": float(np.interp(t_end, t, v)),
                        "ripple_rms_v": ripple_rms(t, v, observe, t_end, samples=20001),
                        "supply_current_max_a": max(supply, supply_tone), "supply_current_min_a": min(supply, supply_tone),
                        "supply_current_record_avg_a": whole,
                        "pin_current_max_a": pins[pin], "pin_current_at": pin,
                        "vout_tone_v": vout_tone, "psr_tone_db": float(db(vout_tone / amp)),
                        # VOUT over the tone window, for the check that it stays at its DC value meanwhile.
                        "tone_vout_min_v": float(window(t, v, t_fit, t_stop).min()),
                        "tone_vout_max_v": float(window(t, v, t_fit, t_stop).max())}}


def pwl(points: list[tuple[float, float]]) -> str:
    return " ".join(f"{spice_value(float(t))} {spice_value(float(y))}" for t, y in points)


def mode_sequence(ctx: Context) -> dict:
    """LDO-06: OFF, ON, bypass and retention in sequence."""
    c, q = COND, COND["sequence"]
    edge = q["edge_s"]
    level = {"off": (0, 0, 0), "on": (1, 0, 0), "byp": (0, 0, 1), "ret": (0, 1, 0)}
    tables: dict[str, list[tuple[float, float]]] = {"en": [], "ret": [], "byp": [], "load": [], "vref": []}
    phases = q["phases"]
    # VREF of each phase: the OFF phase just before an ON phase switches to that ON phase's code (the first phase
    # starts with it); every other phase keeps the code in force.
    ons = [k for k, (mode, _) in enumerate(phases) if mode == "on"]
    switch = {(k - 1 if k > 0 and phases[k - 1][0] == "off" else k): code for k, code in zip(ons, q["vref_on"])}
    vrefs, code = [], q["vref_on"][0]
    for k in range(len(phases)):
        code = switch.get(k, code)
        vrefs.append(code)
    spans = []
    t0 = 0.0
    for k, (mode, dwell) in enumerate(phases):
        values = dict(zip(("en", "ret", "byp"), level[mode]))
        values["load"] = c["iret"] if mode == "ret" else c["iload_min"]
        values["vref"] = vrefs[k]
        for name, value in values.items():
            start = t0 if k == 0 else t0 + edge
            tables[name] += [(start, float(value)), (t0 + dwell, float(value))]
        spans.append((mode, t0, t0 + dwell, vrefs[k]))
        t0 += dwell
    plot = ctx.run("tb_mode_sequence.spi", "ldo06", ILOAD_MIN=c["iload_min"], IRET=c["iret"],
                   VREF=f"{spice_value(float(vrefs[0]))} PWL({pwl(tables['vref'])})",
                   PWL_EN=pwl(tables["en"]), PWL_RET=pwl(tables["ret"]), PWL_BYP=pwl(tables["byp"]),
                   PWL_LOAD=pwl(tables["load"]), TSTEP=q["tstep_s"], TSTOP=t0, TMAX=q["tmax_s"])[0]
    require_stop(plot, t0, "ldo06")
    t, v = plot.scale, np.real(plot["v(vout)"])
    i_vdd, i_vret = -np.real(plot["i(vdd)"]), -np.real(plot["i(vret)"])  # currents delivered by the supplies
    r_ctl = c["r_ctl"]
    pin_waves = {"vref": -np.real(plot["i(vref)"]),
                 "en": (np.real(plot["v(ens)"]) - np.real(plot["v(en)"])) / r_ctl,
                 "ret": (np.real(plot["v(rts)"]) - np.real(plot["v(ret)"])) / r_ctl,
                 "byp": (np.real(plot["v(bys)"]) - np.real(plot["v(byp)"])) / r_ctl}
    pin_worst: tuple[float, str] = (0.0, "")
    entry_times, overshoots, on_errors, byp_drops, ret_errors = [], [], [], [], []
    off_levels, off_currents, ret_quiescent = [], [], []
    on_supply, on_ripple, on_whole, byp_supply, byp_vddret = [], [], [], [], []
    for mode, start, end, vref in spans:
        target = c["gain"] * vref
        tail_start = end - q["level_window_fraction"] * (end - start)
        held = window(t, v, tail_start, end)
        # Time averages over the last part of the phase: current from vdd, current from vddret, load current.
        avg_vdd, avg_vret = mean_over(t, i_vdd, tail_start, end), mean_over(t, i_vret, tail_start, end)
        load = mean_over(t, (c["iret"] if mode == "ret" else c["iload_min"]) * np.tanh(v / 0.1), tail_start, end)
        # Pin currents of the phase: vref and the mode inputs always, vddret in ON (BYPASS is kept apart below).
        pins = {pin: abs(mean_over(t, wave, tail_start, end)) for pin, wave in pin_waves.items()}
        if mode == "on":
            pins["vddret"] = abs(avg_vret)
        for pin, current in pins.items():
            if current > pin_worst[0]:
                pin_worst = (current, f"{pin} in the {mode} phase ending at {end * 1e3:.4g} ms")
        if mode == "on":
            time_to_band, overshoot = on_entry(t, v, start, end, target)
            entry_times.append(time_to_band)
            overshoots.append(overshoot)
            on_errors.append(float(np.abs(held - target).max()))
            on_supply.append(avg_vdd - load)
            on_ripple.append(ripple_rms(t, v, tail_start, end))
            # The whole phase, start-up included: current from vdd minus the load current.
            on_whole.append(mean_over(t, i_vdd, start, end) - mean_over(t, c["iload_min"] * np.tanh(v / 0.1), start, end))
            whole_pins = {pin: abs(mean_over(t, wave, start, end)) for pin, wave in pin_waves.items()}
            whole_pins["vddret"] = abs(mean_over(t, i_vret, start, end))
            for pin, current in whole_pins.items():
                if current > pin_worst[0]:
                    pin_worst = (current, f"{pin} over the whole on phase ending at {end * 1e3:.4g} ms")
        elif mode == "byp":
            byp_drops.append(float((ctx.point.vdd - held.min()) / ctx.point.vdd))
            byp_supply.append(avg_vdd - load)
            byp_vddret.append(abs(avg_vret))
        elif mode == "ret":
            ret_errors.append(float(np.abs(held - ctx.point.vddret).max() / ctx.point.vddret))
            ret_quiescent.append(abs(avg_vdd) + abs(avg_vret - load))
        else:
            off_levels.append(float(held.max()))
            off_currents.append(abs(avg_vdd) + abs(avg_vret))
    return {"metrics": {
        "on_entry_time_max_s": None if None in entry_times else max(entry_times),
        "on_entry_times_s": entry_times,
        "on_overshoot_max_v": max(overshoots),
        "on_level_error_max_v": max(on_errors),
        "on_supply_current_max_a": max(on_supply),
        "on_supply_current_min_a": min(on_supply),
        "on_phase_supply_avg_max_a": max(on_whole),
        "on_phase_supply_avg_min_a": min(on_whole),
        "on_ripple_rms_max_v": max(on_ripple),
        "vref_on_v": [vref for mode, _, _, vref in spans if mode == "on"],
        "bypass_drop_fraction": max(byp_drops),
        "bypass_supply_current_a": max(byp_supply),
        "bypass_supply_current_min_a": min(byp_supply),
        "bypass_vddret_current_a": max(byp_vddret),
        "retention_error_fraction": max(ret_errors),
        "off_vout_max_v": max(off_levels),
        "off_current_max_a": max(off_currents),
        "off_currents_a": off_currents,
        "retention_quiescent_a": max(ret_quiescent),
        "pin_current_max_a": pin_worst[0],
        "pin_current_at": pin_worst[1],
    }}


def mismatch_sample(ctx: Context) -> dict:
    """LDO-07: output voltage of one mismatch sample at the typical load."""
    plot = ctx.run("tb_mismatch.spi", "ldo07", ILOAD=COND["iload_typ"])[0]
    return {"metrics": {"vout_v": plot.value("v(vout)")}}


TESTS = {
    "LDO-01": ("Static operating points: regulation, currents, dropout, OFF, bypass, retention", static_points),
    "LDO-02": ("Supply rejection at every load and load capacitor", supply_rejection),
    "LDO-03": ("Closed-loop output impedance and output noise", output_impedance),
    "LDO-04-5nF": ("Load step from the minimum to the maximum load into 5 nF, from the DC operating point and "
                   "after an enable edge", lambda ctx: load_step(ctx, 5e-9, vref=supply_vref(ctx.point),
                                                                 after_enable=True)),
    "LDO-04-15nF": ("Load step from the minimum to the maximum load into 15 nF, from the DC operating point and "
                    "after an enable edge", lambda ctx: load_step(ctx, 15e-9, vref=supply_vref(ctx.point),
                                                                  after_enable=True)),
    "LDO-04-50nF": ("Load step from the minimum to the maximum load into 50 nF, from the DC operating point and "
                    "after an enable edge", lambda ctx: load_step(ctx, 50e-9, vref=supply_vref(ctx.point),
                                                                  after_enable=True)),
    "LDO-05": ("Enable at the typical load, then supply rejection from a tone at the maximum load", startup),
    "LDO-06": ("Mode sequence", mode_sequence),
    "LDO-07": ("Mismatch sample", mismatch_sample),
    "LDO-08-5nF": ("Load step from the typical to the maximum load into 5 nF", lambda ctx: high_load_step(ctx, 5e-9)),
    "LDO-08-15nF": ("Load step from the typical to the maximum load into 15 nF",
                    lambda ctx: high_load_step(ctx, 15e-9)),
    "LDO-08-50nF": ("Load step from the typical to the maximum load into 50 nF",
                    lambda ctx: high_load_step(ctx, 50e-9)),
}
STEP_TESTS = ["LDO-04-5nF", "LDO-04-15nF", "LDO-04-50nF", "LDO-08-5nF", "LDO-08-15nF", "LDO-08-50nF"]
STEP_LABELS = {"LDO-04-5nF": "5 to 300 mA into 5 nF", "LDO-04-15nF": "5 to 300 mA into 15 nF",
               "LDO-04-50nF": "5 to 300 mA into 50 nF", "LDO-08-5nF": "200 to 300 mA into 5 nF",
               "LDO-08-15nF": "200 to 300 mA into 15 nF", "LDO-08-50nF": "200 to 300 mA into 50 nF"}
PVT_TESTS = ["LDO-01", "LDO-02", "LDO-03", *STEP_TESTS, "LDO-05", "LDO-06"]
BIAS_TESTS = ["LDO-01", "LDO-02", "LDO-03", "LDO-04-15nF"]


# ======================================================================
# signoff run
# ======================================================================

NOMINAL = Point("tt", COND["vdd"], COND["temperature"])


NOT_RUN = "not run: earlier runs did not finish in time"


def run_test(point: Point, test_id: str, work: str, deadline: float, seed: int | None = None,
             stop: str | None = None) -> dict:
    """Run one test at one point; an error is recorded so one failure never hides the rest.
    Nothing starts once the file ``stop`` exists."""
    if stop is not None and os.path.exists(stop):
        return {"error": NOT_RUN, "elapsed_s": 0.0}
    started = time.time()
    ctx = Context(point, Path(work), deadline, seed)
    try:
        res = TESTS[test_id][1](ctx)
    except Exception as exc:
        res = {"error": f"{type(exc).__name__}: {exc}"[-2000:]}
    shutil.rmtree(work, ignore_errors=True)
    res["elapsed_s"] = round(time.time() - started, 3)
    return res


def clean(value):
    """JSON-safe copy: numpy scalars to float, non-finite numbers to strings."""
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, (np.floating, np.integer)):
        value = value.item()
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return float(f"{value:.7g}")
    return value


def signoff(work: Path, jobs: int) -> dict:
    """Run every test of the signoff on the design; returns the metrics report."""
    started = time.time()
    deadline = started + COND["signoff_budget_s"]
    pvt, mc = COND["pvt"], COND["mc"]
    points = [NOMINAL] + [Point(c, v, t) for c in pvt["corners"] for v in pvt["supplies"] for t in pvt["temperatures"]]
    tolerance = COND["ibias_tolerance"]
    bias_points = [Point(NOMINAL.corner, NOMINAL.vdd, NOMINAL.temp, COND["ibias"] * (1.0 + sign * tolerance))
                   for sign in (-1.0, 1.0)]
    mc_point = Point(mc["corner"], COND["vdd"], COND["temperature"])
    plan = [(point, test_id, None) for point in points for test_id in PVT_TESTS]
    plan += [(point, test_id, None) for point in bias_points for test_id in BIAS_TESTS]
    plan += [(mc_point, "LDO-07", mc["seed"] + k) for k in range(mc["runs"])]
    # Static and AC runs first, then the transients, the long mode sequence last: a design whose
    # transients crawl still gets its static and AC measurements before the time budget ends.
    order = {"LDO-01": 0, "LDO-02": 1, "LDO-03": 2, "LDO-07": 3, "LDO-04-5nF": 4, "LDO-04-15nF": 4,
             "LDO-04-50nF": 4, "LDO-08-5nF": 4, "LDO-08-15nF": 4, "LDO-08-50nF": 4, "LDO-05": 5, "LDO-06": 6}
    indexed = sorted(range(len(plan)), key=lambda i: order[plan[i][1]])
    results: list[dict | None] = [None] * len(plan)
    timeouts = 0
    stop = work / "stop"
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futures = {}
        for i in indexed:
            point, test_id, seed = plan[i]
            name = f"{point.tag}_{test_id}" + ("" if seed is None else f"_{seed}")
            futures[pool.submit(run_test, point, test_id, str(work / name), deadline, seed, str(stop))] = i
        for future in as_completed(futures):
            i = futures[future]
            if future.cancelled():
                results[i] = {"error": NOT_RUN, "elapsed_s": 0.0}
                continue
            results[i] = future.result()
            if "ngspice did not finish" in results[i].get("error", ""):
                timeouts += 1
                if timeouts == COND["run_timeout_limit"]:
                    # A design whose runs keep timing out cannot complete the signoff: no further run starts.
                    stop.touch()
                    for other in futures:
                        other.cancel()

    rows: dict[str, dict[str, dict]] = {}
    samples = []
    for (point, test_id, seed), res in zip(plan, results):
        if seed is None:
            rows.setdefault(point.tag, {})[test_id] = res
        else:
            samples.append({"seed": seed, **res})
    vout = np.array([sample["metrics"]["vout_v"] for sample in samples if "metrics" in sample])
    cost: dict[str, float] = {}
    for (point, test_id, seed), res in zip(plan, results):
        cost[test_id] = round(cost.get(test_id, 0.0) + res["elapsed_s"], 1)
    return {
        "task_id": TASK_ID,
        "subckt": SUBCKT,
        "conditions": COND,
        "tests": {test_id: title for test_id, (title, _) in TESTS.items()},
        "planned": {"pvt_points": [point.tag for point in points], "pvt_tests": PVT_TESTS,
                    "bias_points": [point.tag for point in bias_points], "bias_tests": BIAS_TESTS,
                    "mc_runs": mc["runs"], "runs": len(plan)},
        "nominal_point": NOMINAL.tag,
        "points": rows,
        "monte_carlo": {
            "corner": mc["corner"], "runs": int(len(vout)), "requested_runs": mc["runs"], "seed_first": mc["seed"],
            "metric": "vout_v",
            "mean": float(vout.mean()) if len(vout) else None,
            "sigma": float(vout.std(ddof=1)) if len(vout) > 1 else None,
            "min": float(vout.min()) if len(vout) else None,
            "max": float(vout.max()) if len(vout) else None,
            "errors": [sample for sample in samples if "error" in sample],
        },
        # Simulation cost per test: the sum of run times, in CPU-seconds.
        "cost_s": cost,
        "elapsed_s": round(time.time() - started, 1),
    }


# ======================================================================
# scoring
# ======================================================================

def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def fmt(value: float | None, scale: float = 1.0, digits: int = 4) -> str:
    return "missing" if value is None else f"{value * scale:.{digits}g}"


class View:
    """Read-only accessors over the metrics report."""

    def __init__(self, result: dict):
        self.r = result
        self.pvt_points = result["planned"]["pvt_points"]
        self.bias_points = result["planned"]["bias_points"]

    def where(self, test_ids: list[str]) -> list[tuple[str, str]]:
        """(point, test) pairs the signoff plans for these tests."""
        planned = self.r["planned"]
        pairs = [(tag, tid) for tag in self.pvt_points for tid in test_ids if tid in planned["pvt_tests"]]
        pairs += [(tag, tid) for tag in self.bias_points for tid in test_ids if tid in planned["bias_tests"]]
        return pairs

    def worst(self, test_ids: list[str], key: str, lowest: bool = False) -> tuple[float | None, str]:
        """Worst value of a metric over every planned (point, test) pair, and where it occurs.
        ``None`` when the metric is missing or not a finite number anywhere."""
        best: tuple[float, str] | None = None
        for tag, tid in self.where(test_ids):
            value = self.r["points"].get(tag, {}).get(tid, {}).get("metrics", {}).get(key)
            if not is_number(value):
                return None, f"{tid} at {tag}"
            if best is None or (value < best[0] if lowest else value > best[0]):
                best = (float(value), f"{tid} at {tag}" if len(test_ids) > 1 else tag)
        return best if best is not None else (None, "no runs")

    def note(self, tag: str, test_id: str, key: str) -> str:
        return str(self.r["points"].get(tag, {}).get(test_id, {}).get("metrics", {}).get(key, ""))


def completeness(result: dict) -> tuple[bool, str]:
    """Whether every planned run completed, for the report: a run that did not complete leaves its
    metrics missing, and every check that needs them fails."""
    planned = result["planned"]
    errors = []
    for tag in planned["pvt_points"] + planned["bias_points"]:
        tests = planned["pvt_tests"] if tag in planned["pvt_points"] else planned["bias_tests"]
        for test_id in tests:
            res = result["points"].get(tag, {}).get(test_id)
            if res is None or "error" in res:
                errors.append(f"{test_id} at {tag}")
    mc = result["monte_carlo"]
    detail = (f"{len(planned['pvt_points'])} PVT points x {len(planned['pvt_tests'])} tests, "
              f"{len(planned['bias_points'])} bias points x {len(planned['bias_tests'])} tests, "
              f"mismatch {mc['runs']}/{mc['requested_runs']} runs")
    if mc["runs"] != mc["requested_runs"]:
        errors.append(f"{mc['requested_runs'] - mc['runs']} mismatch runs")
    if errors:
        shown = ", ".join(errors[:6]) + (f" and {len(errors) - 6} more" if len(errors) > 6 else "")
        return False, f"{detail}; not completed: {shown}"
    return True, detail


def score(result: dict) -> tuple[list[tuple[str, bool, str]], dict]:
    """Checks (name, passed, message) and the scored measurements."""
    v = View(result)
    s = SPEC
    checks: list[tuple[str, bool, str]] = []
    meas: dict[str, float | None] = {}

    def le(value: float | None, limit: float) -> bool:
        return value is not None and value <= limit

    def check(name: str, ok: bool, message: str) -> None:
        checks.append((name, bool(ok), message))

    def worst(name: str, tests: list[str], key: str, lowest: bool = False) -> tuple[float | None, str]:
        value, at = v.worst(tests, key, lowest)
        meas[name] = value
        return value, at

    err, at = worst("accuracy_error_max_v", ["LDO-01"], "accuracy_error_max_v")
    extra = f" ({v.note(at, 'LDO-01', 'accuracy_error_at')})" if err is not None else ""
    check("regulation_accuracy", le(err, s["accuracy_max_v"]),
          f"worst abs(VOUT - 2 VREF) {fmt(err, 1e3)} mV at {at}{extra} (limit {s['accuracy_max_v'] * 1e3:g} mV)")

    droop, at = worst("dropout_error_max_fraction", ["LDO-01"], "dropout_error_fraction")
    check("dropout", le(droop, s["dropout_droop_max_fraction"]),
          f"with {COND['dropout_headroom_v'] * 1e3:g} mV of headroom at {COND['iload_max'] * 1e3:g} mA, "
          f"abs(2 VREF - VOUT) / (2 VREF) is {fmt(droop, 100)} % at worst, at {at} "
          f"(limit {s['dropout_droop_max_fraction'] * 100:g} %)")

    # Current from vdd beyond the load: ON statically, at the end of every load-step hold, after start-up, over the
    # whole start-up record, over the end and over the whole of every ON phase of the mode sequence; BYPASS
    # statically and over the bypass phase.  Each between 0 and the limit.
    ranges = [("ON, static", ["LDO-01"], "supply_current_min_a", "supply_current_max_a"),
              ("end of the load-step holds", STEP_TESTS, "supply_current_min_a", "supply_current_max_a"),
              ("after start-up", ["LDO-05"], "supply_current_min_a", "supply_current_max_a"),
              ("whole start-up record", ["LDO-05"], "supply_current_record_avg_a", "supply_current_record_avg_a"),
              ("ON phases of the mode sequence", ["LDO-06"], "on_supply_current_min_a", "on_supply_current_max_a"),
              ("whole ON phases of the mode sequence", ["LDO-06"], "on_phase_supply_avg_min_a",
               "on_phase_supply_avg_max_a"),
              ("BYPASS, static", ["LDO-01"], "bypass_supply_current_a", "bypass_supply_current_a"),
              ("bypass phase of the mode sequence", ["LDO-06"], "bypass_supply_current_min_a",
               "bypass_supply_current_a")]
    parts, within = [], True
    for label, tests, key_min, key_max in ranges:
        low, at_low = worst(f"supply_current_low ({label})", tests, key_min, lowest=True)
        high, at_high = worst(f"supply_current_high ({label})", tests, key_max)
        within = within and le(high, s["supply_current_max_a"]) and low is not None and low >= 0.0
        parts.append(f"{label} from {fmt(low, 1e6)} uA at {at_low} to {fmt(high, 1e6)} uA at {at_high}")
    check("supply_current", within, "current from vdd minus the load current: " + "; ".join(parts)
          + f" (limits 0 and {s['supply_current_max_a'] * 1e6:g} uA)")

    ioff, at_off = worst("off_current_max_a", ["LDO-01"], "off_current_a")
    iret, at_ret = worst("retention_quiescent_max_a", ["LDO-01"], "retention_quiescent_a")
    ioff_seq, at_off_seq = worst("off_current_sequence_max_a", ["LDO-06"], "off_current_max_a")
    iret_seq, at_ret_seq = worst("retention_quiescent_sequence_max_a", ["LDO-06"], "retention_quiescent_a")
    limit = s["standby_current_max_a"]
    check("standby_current", all(le(value, limit) for value in (ioff, iret, ioff_seq, iret_seq)),
          f"OFF, from vdd and vddret: {fmt(ioff, 1e9)} nA at {at_off} (static), {fmt(ioff_seq, 1e9)} nA at "
          f"{at_off_seq} (worst OFF phase of the mode sequence); RETENTION, from vdd plus from vddret beyond the "
          f"load: {fmt(iret, 1e9)} nA at {at_ret} (static), {fmt(iret_seq, 1e9)} nA at {at_ret_seq} (mode sequence) "
          f"(limit {limit * 1e9:g} nA each)")

    byp_static, at_bs = worst("bypass_drop_static_max_fraction", ["LDO-01"], "bypass_drop_fraction")
    byp_seq, at_bq = worst("bypass_drop_sequence_max_fraction", ["LDO-06"], "bypass_drop_fraction")
    check("bypass_mode", le(byp_static, s["bypass_drop_max_fraction"]) and le(byp_seq, s["bypass_drop_max_fraction"]),
          f"VOUT below VDD by {fmt(byp_static, 100)} % at {at_bs} (static) and {fmt(byp_seq, 100)} % at {at_bq} "
          f"(mode sequence); limit {s['bypass_drop_max_fraction'] * 100:g} %")

    ret_static, at_rs = worst("retention_error_static_max_fraction", ["LDO-01"], "retention_error_fraction")
    ret_seq, at_rq = worst("retention_error_sequence_max_fraction", ["LDO-06"], "retention_error_fraction")
    check("retention_mode",
          le(ret_static, s["retention_error_max_fraction"]) and le(ret_seq, s["retention_error_max_fraction"]),
          f"abs(VOUT - VDDRET) {fmt(ret_static, 100)} % of VDDRET at {at_rs} (static) and {fmt(ret_seq, 100)} % at "
          f"{at_rq} (mode sequence); limit {s['retention_error_max_fraction'] * 100:g} %")

    ipin, at = worst("pin_current_max_a", ["LDO-01"], "pin_current_max_a")
    extra = f", pin {v.note(at, 'LDO-01', 'pin_current_at')}" if ipin is not None else ""
    iret_byp, at_rb = worst("bypass_vddret_sequence_max_a", ["LDO-06"], "bypass_vddret_current_a")
    ipin_seq, at_ps = worst("pin_current_sequence_max_a", ["LDO-06"], "pin_current_max_a")
    extra_seq = f", {v.note(at_ps, 'LDO-06', 'pin_current_at')}" if ipin_seq is not None else ""
    ipin_tran, at_pt = worst("pin_current_transient_max_a", [*STEP_TESTS, "LDO-05"], "pin_current_max_a")
    extra_tran = ""
    if ipin_tran is not None:
        test_id, _, tag = at_pt.partition(" at ")
        extra_tran = f", {v.note(tag, test_id, 'pin_current_at')}"
    check("pin_currents", all(le(x, s["pin_current_max_a"]) for x in (ipin, iret_byp, ipin_seq, ipin_tran)),
          f"worst current at vref, en, ret or byp at any static point, or at vddret at the ON points (accuracy grid, "
          f"no load, dropout) and in BYPASS, {fmt(ipin, 1e9)} nA at {at}{extra}; over the last 20 % of the phases of "
          f"the mode sequence, at vref, en, ret or byp in every phase and at vddret in the ON phases, "
          f"{fmt(ipin_seq, 1e9)} nA at {at_ps}{extra_seq}, and at vddret in the bypass phase {fmt(iret_byp, 1e9)} nA "
          f"at {at_rb}; at vref, en, ret, byp or vddret at the end of every load-step hold, after start-up and during "
          f"the tone "
          f"{fmt(ipin_tran, 1e9)} nA at {at_pt}{extra_tran} (limit {s['pin_current_max_a'] * 1e9:g} nA)")

    lf, at_lf = worst("psr_lf_max_db", ["LDO-02"], "psr_lf_max_db")
    hf, at_hf = worst("psr_hf_max_db", ["LDO-02"], "psr_hf_max_db")
    if lf is not None:
        at_lf += f" ({v.note(at_lf, 'LDO-02', 'psr_lf_max_at')})"
    if hf is not None:
        at_hf += f" ({v.note(at_hf, 'LDO-02', 'psr_hf_max_at')})"
    band_lf, band_hf = COND["psr"]["band_lf"], COND["psr"]["band_hf"]
    # The tone after start-up lies in the low band (its upper edge included), so the low-band limit applies.  It
    # measures the rejection of a regulating output: over the tone window VOUT stays within the settling band of
    # its DC value at the same conditions, the accuracy grid's point at the tone's load and the nominal VREF.
    tone = COND["startup"]["tone"]
    psr_tone, at_tone = worst("psr_after_enable_max_db", ["LDO-05"], "psr_tone_db")
    offsets: list[tuple[float | None, str]] = []
    for tag in v.pvt_points:
        dc = (result["points"].get(tag, {}).get("LDO-01", {}).get("metrics", {}).get("vout_nominal_v") or {}).get(
            f"{tone['iload']:g}")
        run = result["points"].get(tag, {}).get("LDO-05", {}).get("metrics", {})
        low, high = run.get("tone_vout_min_v"), run.get("tone_vout_max_v")
        offsets.append((max(high - dc, dc - low), tag) if all(is_number(x) for x in (dc, low, high)) else (None, tag))
    missing = [entry for entry in offsets if entry[0] is None]
    offset = missing[0] if missing else max(offsets) if offsets else (None, "no runs")
    meas["tone_vout_offset_max_v"] = offset[0]
    check("supply_rejection", le(lf, s["psr_lf_max_db"]) and le(hf, s["psr_hf_max_db"])
          and le(psr_tone, s["psr_lf_max_db"]) and le(offset[0], s["settle_band_v"]),
          f"worst PSR {fmt(lf)} dB at {at_lf} for {band_lf[0]:g} Hz to {band_lf[1]:g} Hz (limit {s['psr_lf_max_db']:g} dB), "
          f"{fmt(hf)} dB at {at_hf} for {band_hf[0]:g} Hz to {band_hf[1]:g} Hz (limit {s['psr_hf_max_db']:g} dB); "
          f"after an enable edge, from a {tone['amplitude_v'] * 1e3:g} mV tone at {tone['freq_hz'] / 1e3:g} kHz on VDD "
          f"at {tone['iload'] * 1e3:g} mA, {fmt(psr_tone)} dB at {at_tone} (limit {s['psr_lf_max_db']:g} dB), with VOUT "
          f"within {fmt(offset[0], 1e3)} mV of its DC value during the tone at {offset[1]} "
          f"(limit {s['settle_band_v'] * 1e3:g} mV)")

    zmax, at = worst("zout_max_ohm", ["LDO-03"], "zout_max_ohm")
    extra = f" ({v.note(at, 'LDO-03', 'zout_max_at')})" if zmax is not None else ""
    check("output_impedance", le(zmax, s["zout_max_ohm"]),
          f"worst closed-loop output impedance {fmt(zmax)} ohm at {at}{extra} (limit {s['zout_max_ohm']:g} ohm)")

    peak, at = worst("zout_peaking_max", ["LDO-03"], "zout_peaking_max")
    extra = f" ({v.note(at, 'LDO-03', 'zout_peaking_at')})" if peak is not None else ""
    check("output_impedance_peaking", le(peak, s["zout_peaking_max"]),
          f"worst abs(Zout) x 2 pi f CL {fmt(peak)} at {at}{extra} (limit {s['zout_peaking_max']:g})")

    noise, at = worst("noise_max_vrms", ["LDO-03"], "noise_vrms")
    ripple_start, at_rs = worst("ripple_startup_max_v", ["LDO-05"], "ripple_rms_v")
    ripple_seq, at_rq = worst("ripple_sequence_max_v", ["LDO-06"], "on_ripple_rms_max_v")
    ripple_step, at_rh = worst("ripple_step_max_v", STEP_TESTS, "ripple_rms_v")
    band = COND["noise"]
    check("output_noise", all(le(x, s["noise_max_vrms"]) for x in (noise, ripple_start, ripple_seq, ripple_step)),
          f"worst output noise {fmt(noise, 1e6)} uVrms from {band['f_start']:g} Hz to {band['f_stop']:g} Hz at {at}; "
          f"worst ripple (rms about a least-squares cubic) {fmt(ripple_start, 1e6)} uVrms from 4 ms to 10 ms "
          f"after the en edge in start-up at {at_rs}, {fmt(ripple_seq, 1e6)} uVrms in an ON phase of the mode "
          f"sequence at {at_rq} and {fmt(ripple_step, 1e6)} uVrms at the end of a load-step hold, {at_rh} "
          f"(limit {s['noise_max_vrms'] * 1e6:g} uVrms each)")

    parts, within = [], True
    for test_id in STEP_TESTS:
        dev, at = worst(f"transient_deviation_max_v_{test_id}", [test_id], "deviation_max_v")
        within = within and le(dev, s["transient_deviation_max_v"])
        run = f" ({v.note(at, test_id, 'deviation_max_run')})" if dev is not None else ""
        parts.append(f"{STEP_LABELS[test_id]}: {fmt(dev, 1e3)} mV at {at}{run}")
    check("load_transient", within,
          "worst excursion of VOUT from its DC value after a load edge (the 5 to 300 mA steps run from the DC "
          "operating point and after an enable edge): " + "; ".join(parts)
          + f" (limit {s['transient_deviation_max_v'] * 1e3:g} mV)")

    settle, at = worst("settle_max_s", STEP_TESTS, "settle_max_s")
    test_id, _, tag = at.partition(" at ")
    run = f", {v.note(tag, test_id, 'settle_max_run')}" if tag else ""
    check("load_settling", le(settle, s["settle_max_s"]),
          (f"worst time to stay within {s['settle_band_v'] * 1e3:g} mV of the DC value after a load edge "
           f"{fmt(settle, 1e6)} us, {at}{run} (limit {s['settle_max_s'] * 1e6:g} us)") if settle is not None
          else f"VOUT does not stay within {s['settle_band_v'] * 1e3:g} mV of its DC value after a load edge, {at}{run}")

    def entry(name: str, test_id: str, time_key: str, overshoot_key: str, what: str) -> tuple[bool, str]:
        t_on, at_t = worst(f"{name}_time_max_s", [test_id], time_key)
        over, at_o = worst(f"{name}_overshoot_max_v", [test_id], overshoot_key)
        ok = le(t_on, s["startup_max_s"]) and le(over, s["startup_overshoot_max_v"])
        timing = (f"{fmt(t_on, 1e6)} us at {at_t}" if t_on is not None
                  else f"VOUT does not reach and hold that band at {at_t}")
        return ok, (f"{what}: time until VOUT stays within {s['settle_band_v'] * 1e3:g} mV of 2 VREF {timing} "
                    f"(limit {s['startup_max_s'] * 1e6:g} us); overshoot above 2 VREF {fmt(over, 1e3)} mV at {at_o} "
                    f"(limit {s['startup_overshoot_max_v'] * 1e3:g} mV)")

    check("startup", *entry("startup", "LDO-05", "startup_time_s", "startup_overshoot_v",
                            f"enable at {COND['startup']['iload'] * 1e3:g} mA"))
    ok_on, message_on = entry("mode_sequence", "LDO-06", "on_entry_time_max_s", "on_overshoot_max_v",
                              "worst ON phase of the mode sequence")
    off_level, at_off_level = worst("off_vout_sequence_max_v", ["LDO-06"], "off_vout_max_v")
    check("mode_sequence", ok_on and le(off_level, s["off_vout_max_v"]),
          f"{message_on}; highest VOUT over the last 20 % of an OFF phase {fmt(off_level, 1e3)} mV at "
          f"{at_off_level} (limit {s['off_vout_max_v'] * 1e3:g} mV)")

    mc = result["monte_carlo"]
    sigma = meas["mismatch_sigma_v"] = mc["sigma"] if mc["runs"] == mc["requested_runs"] else None
    check("mismatch", le(sigma, s["mismatch_sigma_max_v"]),
          f"VOUT sigma {fmt(sigma, 1e3)} mV over {mc['runs']}/{mc['requested_runs']} mismatch runs, mean "
          f"{fmt(mc['mean'])} V (limit {s['mismatch_sigma_max_v'] * 1e3:g} mV)")
    return checks, meas


def available_cpus() -> int:
    """CPUs this container may use: the affinity mask capped by the cgroup quota."""
    count = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    try:  # cgroup v2
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()[:2]
        if quota != "max":
            count = min(count, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    try:  # cgroup v1
        quota = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read_text())
        period = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read_text())
        if quota > 0 and period > 0:
            count = min(count, max(1, quota // period))
    except (OSError, ValueError):
        pass
    return max(1, int(os.environ.get("VERIFIER_JOBS", count)))


def main() -> int:
    started = time.time()
    jobs = available_cpus()
    work = Path(tempfile.mkdtemp(prefix="ldo-signoff-"))
    result = signoff(work, jobs)
    shutil.rmtree(work, ignore_errors=True)
    checks, measurements = score(result)
    complete, runs = completeness(result)
    print(f"{'COMPLETE' if complete else 'INCOMPLETE'} signoff runs: {runs}")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "metrics.json").write_text(json.dumps(clean(result), indent=1) + "\n")
    (REPORT_DIR / "summary.json").write_text(json.dumps(clean({
        "task_id": TASK_ID,
        "tests_total": len(checks),
        "tests_passed": sum(ok for _, ok, _ in checks),
        "checks": [{"name": n, "passed": ok, "message": m} for n, ok, m in checks],
        "measurements": measurements,
        "runs_complete": complete,
        "runs": runs,
        "jobs": jobs,
        "elapsed_s": round(time.time() - started, 1),
    }), indent=2) + "\n")
    write_results(checks)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
