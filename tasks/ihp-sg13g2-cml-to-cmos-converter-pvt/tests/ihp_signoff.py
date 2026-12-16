"""Run ngspice under this task's IHP SG13G2 signoff rules (/app/spec/signoff-rules.md).

`run()` takes the same arguments as subprocess.run for an `ngspice -b <deck>` command. Before the run it checks the
included circuit against the netlist rules and writes the run directory's .spiceinit (the PDK's own OSDI init followed
by `set ngbehavior=hsa`, `set num_threads=1` and `set filetype=binary`). After the run it reads every `signoff_*.raw`
file the bench wrote, checks MOS voltage ratings and bulk junctions across every DUT copy at every time point, and
attaches the parsed raw vectors to `result.raw` so the caller measures the exact same data. The same file is in
/app/signoff/ and in the grader.
"""

from array import array
import math
import os
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

try:
    import numpy as np
except ImportError:  # offline environments without NumPy
    np = None

import ihp_netlist

PDK_SPICEINIT = Path(os.environ.get("IHP_PDK_ROOT", "/opt/ihp/pdk/ihp-sg13g2")) / "libs.tech/ngspice/.spiceinit"
SPICEINIT_TAIL = "\nset ngbehavior=hsa\nset num_threads=1\nset filetype=binary\n"
TOP = "cml_to_cmos"
TOP_PINS = ("vdd", "vss", "vinn", "vinp", "ibias", "out", "outb")
GROUND_PIN = "vss"
TOLERANCE_V = 1e-3  # numerical noise tolerance on rail-clamped nodes
VIOLATIONS = []
PEAK = {}  # run directory -> diagnostic peak terminal and junction voltages

NOT_CONVERGED = re.compile(r"timestep too small|simulation\(s\) aborted|operating point could not be simulated", re.I)
RETRY_OPTIONS = (
    ".options gminsteps=50 srcsteps=50 itl1=1000 itl2=500 itl4=200",
    ".options gminsteps=50 srcsteps=50 itl1=1000 itl2=500 itl4=200 method=trap",
)
RUN_TIMEOUT_S = 180
TIMED_OUT = 124
INCLUDE = re.compile(r'^\s*\.include\s+"?([^"\s]+)"?\s*$', re.I | re.M)
DUT = re.compile(r"^\s*(x\w+)\s+(.+?)\s+" + TOP + r"\s*$", re.I | re.M)

# Vectors measured by cml_measure.py; device terminal nets are added automatically before reading.
MEASURED = {
    "time", "vss",
    *(f"{base}{i}" for i in range(4) for base in (
        "vdd", "ib", "sp", "sn", "inp", "inn", "out", "outb",
    )),
    *(f"{src}{i}#branch" for i in range(4) for src in ("vdd", "vap", "van")),
}


class RuleError(Exception):
    pass


def read_raw(path, wanted=None):
    """Real-valued ngspice rawfile (binary or ASCII): {vector name: array/ndarray of float64}.
    Voltage names are stripped of `v()`, currents normalized to `<source>#branch`."""
    with open(path, "rb") as handle:
        header = {}
        names = []
        while True:
            line = handle.readline()
            if not line:
                raise RuleError(f"unreadable rawfile {Path(path).name}")
            text = line.decode("latin-1").rstrip("\n")
            if text == "Variables:":
                break
            key, _, value = text.partition(":")
            header[key] = value.strip()
        try:
            nvars, npts = int(header["No. Variables"]), int(header["No. Points"])
        except (KeyError, ValueError) as error:
            raise RuleError(f"unreadable rawfile {Path(path).name}") from error
        if nvars < 1 or npts < 2:
            raise RuleError(f"empty rawfile {Path(path).name}")
        if "complex" in header.get("Flags", "real").lower():
            raise RuleError(f"rawfile {Path(path).name} is complex")
        for _ in range(nvars):
            raw_line = handle.readline()
            if not raw_line:
                raise RuleError(f"truncated variable list in {Path(path).name}")
            name = raw_line.decode("latin-1").split()[1].lower()
            vmatch = re.fullmatch(r"v\((.+)\)", name)
            imatch = re.fullmatch(r"i\((.+)\)", name)
            names.append(vmatch.group(1) if vmatch else f"{imatch.group(1)}#branch" if imatch else name)
        kind = handle.readline().decode("latin-1").strip()
        keep = [i for i, name in enumerate(names) if wanted is None or name in wanted]
        if kind == "Binary:":
            expected_bytes = 8 * nvars * npts
            raw_bytes = handle.read(expected_bytes)
            if len(raw_bytes) < expected_bytes:
                raise RuleError(f"rawfile {Path(path).name} is truncated")
            if np is not None:
                mat = np.frombuffer(raw_bytes, dtype="<f8").reshape(npts, nvars)
                data = {}
                for i in keep:
                    col = np.ascontiguousarray(mat[:, i])
                    if not np.all(np.isfinite(col)):
                        raise RuleError(f"nonfinite {names[i]} in {Path(path).name}")
                    data[names[i]] = col
                return data
            block = array("d")
            block.frombytes(raw_bytes)
            if sys.byteorder != "little":
                block.byteswap()
            data = {}
            for i in keep:
                col = block[i::nvars]
                if any(not math.isfinite(x) for x in col):
                    raise RuleError(f"nonfinite {names[i]} in {Path(path).name}")
                data[names[i]] = col
            return data
        if kind != "Values:":
            raise RuleError(f"unreadable rawfile {Path(path).name}")
        data = {names[i]: array("d") for i in keep}
        columns = [(i, data[names[i]]) for i in keep]
        tokens = (token for raw in handle for token in raw.split())
        for _ in range(npts):
            next(tokens)  # point index
            row = [next(tokens) for _ in range(nvars)]
            for i, column in columns:
                value = float(row[i])
                if not math.isfinite(value):
                    raise RuleError(f"nonfinite {names[i]} in {Path(path).name}")
                column.append(value)
        if np is not None:
            return {k: np.asarray(v, dtype=np.float64) for k, v in data.items()}
        return data


def _node(data, name, where):
    if name not in data:
        raise RuleError(f"{where}: node {name} missing from the transient output")
    return data[name]


def check_ratings(devices, data, run_name, peak=None):
    """Return the first MOS voltage-rating or junction forward-bias violation in `data`, or None."""
    peak = {} if peak is None else peak
    rating = ihp_netlist.MOS_RATING_V + TOLERANCE_V
    forward = ihp_netlist.JUNCTION_FORWARD_MAX_V + TOLERANCE_V
    for path, model, pins in devices:
        spec = ihp_netlist.PDK[model]
        if spec["kind"] != "mos":
            continue
        d = _node(data, pins["d"], run_name)
        g = _node(data, pins["g"], run_name)
        s = _node(data, pins["s"], run_name)
        b = _node(data, pins["b"], run_name)
        sign = 1.0 if spec["pol"] == "n" else -1.0
        if np is not None and isinstance(d, np.ndarray):
            for label, diff in (("gate-source", g - s), ("gate-drain", g - d),
                                ("drain-source", d - s), ("gate-bulk", g - b)):
                adiff = np.abs(diff)
                idx = int(np.argmax(adiff))
                val = float(diff[idx])
                peak["terminal_v"] = max(peak.get("terminal_v", 0.0), abs(val))
                if abs(val) > rating:
                    return (
                        f"{run_name}: {path} ({model}) {label} {val:+.3f} V exceeds "
                        f"{ihp_netlist.MOS_RATING_V:g} V at point {idx}"
                    )
            for terminal, vterm in (("source", s), ("drain", d)):
                fb = sign * (b - vterm)
                idx = int(np.argmax(fb))
                val = float(fb[idx])
                peak["junction_v"] = max(peak.get("junction_v", -9.0), val)
                if val > forward:
                    return (
                        f"{run_name}: {path} ({model}) bulk-{terminal} junction forward biased "
                        f"({val:+.3f} V > {ihp_netlist.JUNCTION_FORWARD_MAX_V:g} V) at point {idx}"
                    )
        else:
            for i in range(len(d)):
                di, gi, si, bi = d[i], g[i], s[i], b[i]
                for label, val in (("gate-source", gi - si), ("gate-drain", gi - di),
                                   ("drain-source", di - si), ("gate-bulk", gi - bi)):
                    peak["terminal_v"] = max(peak.get("terminal_v", 0.0), abs(val))
                    if abs(val) > rating:
                        return (
                            f"{run_name}: {path} ({model}) {label} {val:+.3f} V exceeds "
                            f"{ihp_netlist.MOS_RATING_V:g} V at point {i}"
                        )
                for terminal, vterm in (("source", si), ("drain", di)):
                    val = sign * (bi - vterm)
                    peak["junction_v"] = max(peak.get("junction_v", -9.0), val)
                    if val > forward:
                        return (
                            f"{run_name}: {path} ({model}) bulk-{terminal} junction forward biased "
                            f"({val:+.3f} V > {ihp_netlist.JUNCTION_FORWARD_MAX_V:g} V) at point {i}"
                        )
    return None


def prepare(deck_path, cwd):
    """Check the circuit the deck includes and return its flattened PDK devices across every DUT instance."""
    deck = Path(deck_path).read_text()
    include = INCLUDE.search(deck)
    duts = DUT.findall(deck)
    if not include or not duts:
        raise RuleError(f"bench has no .include of the circuit or no instance of {TOP}")
    circuit = Path(include.group(1))
    if not circuit.is_absolute():
        circuit = Path(cwd) / circuit
    try:
        subckts = ihp_netlist.check(circuit.read_text(), TOP, TOP_PINS, GROUND_PIN)
    except (OSError, ihp_netlist.NetlistError) as error:
        raise RuleError(f"netlist: {error}") from error
    devices = []
    for name, ports in duts:
        port_list = ports.split()
        if len(port_list) != len(TOP_PINS):
            raise RuleError(f"bench instance {name}: pin count mismatch")
        devices += ihp_netlist.flatten(subckts, TOP, name, port_list)
    init = PDK_SPICEINIT.read_text() + SPICEINIT_TAIL
    (Path(cwd) / ".spiceinit").write_text(init)
    remove_rawfiles(cwd)
    return devices


def remove_rawfiles(cwd):
    for stale in Path(cwd).glob("signoff_*.raw"):
        stale.unlink()


def run(cmd, cwd, budget_s=RUN_TIMEOUT_S, **kwargs):
    """Run ngspice with up to two convergence retries inside one time budget, then check SOA on signoff_*.raw."""
    deck_path = Path(cmd[-1])
    if not deck_path.is_absolute():
        deck_path = Path(cwd) / deck_path
    run_name = deck_path.name
    try:
        devices = prepare(deck_path, cwd)
    except RuleError as error:
        return fail(cmd, str(error))
    mos_nets = {
        net for _path, model, pins in devices
        if ihp_netlist.PDK[model]["kind"] == "mos"
        for net in pins.values()
    }
    wanted = MEASURED | mos_nets
    deadline = time.monotonic() + budget_s
    deck = deck_path.read_text()
    result = None
    valid = False
    for attempt in range(1 + len(RETRY_OPTIONS)):
        if attempt:
            if deck.count("\n.control\n") != 1:
                break
            deck_path.write_text(deck.replace("\n.control\n", "\n" + RETRY_OPTIONS[attempt - 1] + "\n.control\n"))
            remove_rawfiles(cwd)
        remaining = deadline - time.monotonic()
        if remaining <= 1:
            break
        result = simulate(cmd, cwd, kwargs, remaining)
        if result.returncode == TIMED_OUT:
            return result
        if result.returncode == 0 and not NOT_CONVERGED.search(result.stdout or ""):
            valid = True
            break
    if result is None:
        return subprocess.CompletedProcess(cmd, TIMED_OUT, stdout="run budget exhausted\n", stderr="")
    if result.returncode != 0:
        return result
    if not valid:
        return subprocess.CompletedProcess(
            cmd, 1, stdout=(result.stdout or "") + "\nno converged output within the run budget\n", stderr=""
        )
    raw = {}
    try:
        expected_raws = re.findall(r"(?im)^\s*write\s+(signoff_\w+\.raw)\b", deck)
        if not expected_raws:
            raise RuleError(f"{run_name}: bench writes no signoff_*.raw file")
        for filename in expected_raws:
            path = Path(cwd) / filename
            data = read_raw(path, wanted)
            raw[path.stem] = data
            violation = check_ratings(devices, data, f"{run_name}/{path.stem}", PEAK.setdefault(str(cwd), {}))
            if violation:
                return fail(cmd, violation, result.stdout)
    except (RuleError, OSError, ValueError, IndexError, StopIteration, struct.error) as error:
        return fail(cmd, f"ratings: {error}", result.stdout)
    result.raw = raw
    return result


def simulate(cmd, cwd, kwargs, timeout):
    try:
        return subprocess.run(cmd, cwd=cwd, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(
            cmd, TIMED_OUT, stdout=f"run stopped after its {timeout:.0f} s budget\n", stderr=""
        )


def fail(cmd, message, stdout=""):
    line = f"SIGNOFF RULE: {message}"
    VIOLATIONS.append(line)
    return subprocess.CompletedProcess(cmd, 3, stdout=(stdout or "") + "\n" + line + "\n", stderr="")


def rule_check():
    return ("signoff_rules", False, VIOLATIONS[0] + (f" (+{len(VIOLATIONS) - 1} more)" if len(VIOLATIONS) > 1 else ""))
