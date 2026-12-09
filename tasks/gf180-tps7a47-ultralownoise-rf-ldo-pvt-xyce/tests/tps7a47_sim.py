"""Xyce 7.10 runner under this task's GF180MCU signoff rules (/app/spec/signoff-rules.md).

Xyce runs one analysis per netlist. `run(deck)` validates the included circuit via `check_circuit.py`
(including flattened budgets and p-substrate/NMOS-bulk ties to `gnd`), rewrites it for signoff
(expanding `m=K` on every X instance and adding GF180MCU xschem diffusion geometry
`ad = as = w * 0.18u`, `pd = ps = 2 * (w + 0.18u)` to every M instance), simulates the deck in a fresh
temporary directory, reads all binary raw plots (or noise CSV), and enforces model-specific MOS and BJT
SOA and pn-junction forward-bias ratings across every operating point, DC sweep point, and transient time point.

Shared byte-identical between `/app/signoff/tps7a47_sim.py` and the verifier.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import check_circuit as cc
import tps7a47_metrics as m

SIMULATOR = "xyce"
EXT = ".cir"
XYCE = os.environ.get("XYCE", "Xyce")
DC_RETRIES = (
    ".options nonlin searchmethod=2 maxstep=300 rhstol=1e-9",
    ".options nonlin searchmethod=2 maxstep=300 rhstol=1e-9\n.options device gmin=1e-11",
    None,
    ".options nonlin searchmethod=2 maxstep=300 rhstol=1e-9\n.options device gmin=1e-10",
)
TRAN_RETRIES = (
    None,
    ".options nonlin searchmethod=2 maxstep=300 rhstol=1e-9",
    ".options nonlin searchmethod=2 maxstep=300 rhstol=1e-9\n.options device gmin=1e-11",
    ".options nonlin searchmethod=2 maxstep=300 rhstol=1e-9\n.options timeint method=gear",
)
RUN_TIMEOUT_S = int(os.environ.get("XYCE_TIMEOUT", "180"))
DEADLINE = None  # optional time.monotonic() ceiling

DIFFUSION_M = 0.18e-6
NOT_THE_CIRCUIT = ("/opt/gf180/", "/app/analog_arena_tests/")
INCLUDE_RE = re.compile(r'^(\s*\.inc(?:lude)?\s+)("?)([^"\s]+)("?)\s*$', re.I)
ANALYSIS_LINE = re.compile(r"^\s*(\.dc|\.ac|\.tran|\.noise|\.op)\b", re.I | re.M)
KIND = re.compile(r"bench:\s*(\w+)")


class RunError(Exception):
    pass


def render(
    template: str,
    corner: str,
    supply: float = m.NOMINAL_SUPPLY_V,
    temp: float = m.NOMINAL_TEMP_C,
    circuit: str = "/app/circuit.spi",
    iload: str = "50m",
    ven: str = "2.0",
    cout: str = "10u",
    esr: str = "10m",
    cnr: str = "100n",
) -> str:
    """Fill a bench template with GF180MCU corner sections, supply, temperature, circuit path, and passives."""
    mos, bjt, res, cap = m.CORNER_SECTIONS[corner]
    values = {
        "mos": mos,
        "bjt": bjt,
        "res": res,
        "cap": cap,
        "vin": f"{supply:.6g}",
        "temp": f"{temp:g}",
        "circuit": circuit,
        "iload": iload,
        "ven": ven,
        "cout": cout,
        "esr": esr,
        "cnr": cnr,
    }

    def sub(match: re.Match[str]) -> str:
        key = match.group(1).lower()
        if key not in values:
            raise KeyError(f"bench token {match.group(0)} has no value")
        return values[key]

    return re.sub(r"__([A-Z0-9_]+)__", sub, template)


def _params(words: list[str]) -> dict[str, str]:
    return {w.split("=", 1)[0].lower(): w.split("=", 1)[1] for w in words if "=" in w}


def rewrite(circuit_text: str) -> str:
    """Expand X-line multipliers into parallel copies and add GF180MCU xschem diffusion geometry to every MOS."""
    out: list[str] = []
    for _, line in cc.logical_lines(circuit_text):
        words = line.split()
        kind = words[0][0].lower()
        params = _params(words)
        if kind == "x" and "m" in params:
            k = int(cc.spice_number(params["m"]) or 1)
            keep = [w for w in words[1:] if not w.lower().startswith("m=")]
            if k > 1:
                out += [" ".join([f"{words[0]}_m{i}"] + keep) for i in range(1, k + 1)]
            else:
                out.append(" ".join([words[0]] + keep))
        elif kind == "m":
            w = cc.spice_number(params["w"])
            area, perimeter = w * DIFFUSION_M, 2.0 * (w + DIFFUSION_M)
            out.append(
                " ".join(
                    words
                    + [
                        f"{k}={v:.6g}"
                        for k, v in (("ad", area), ("as", area), ("pd", perimeter), ("ps", perimeter))
                    ]
                )
            )
        else:
            out.append(line)
    return "\n".join(out) + "\n"


def _subckts(text: str) -> dict[str, dict]:
    found: dict[str, dict] = {}
    current = None
    for _, line in cc.logical_lines(text):
        words = line.split()
        head = words[0].lower()
        if head == ".subckt":
            current = words[1].lower()
            found[current] = {"pins": [w.lower() for w in words[2:]], "lines": []}
        elif head == ".ends":
            current = None
        elif current:
            found[current]["lines"].append(words)
    return found


def flatten_devices(
    circuit_text: str, top: str, nodemap: dict[str, str], prefix: str
) -> tuple[list[dict], list[dict]]:
    """Return (flattened MOS list, flattened BJT list) inside one instance of `top`."""
    subckts = _subckts(circuit_text)
    mos: list[dict] = []
    bjt: list[dict] = []

    def walk(name: str, pfx: str, nmap: dict[str, str], depth: int) -> None:
        if depth > 32:
            raise ValueError("subcircuit nesting deeper than 32 levels")

        def node(n: str) -> str:
            nl = n.lower()
            return "0" if nl == "0" else nmap.get(nl, f"{pfx}{nl}")

        for words in subckts[name]["lines"]:
            kind = words[0][0].lower()
            plain = [w for w in words if "=" not in w]
            path = f"{pfx}{words[0].lower()}"
            if kind == "x":
                target = plain[-1].lower()
                if target in subckts:
                    walk(
                        target,
                        f"{path}.",
                        {p: node(n) for p, n in zip(subckts[target]["pins"], plain[1:-1])},
                        depth + 1,
                    )
                elif target in cc.PNP_MODELS:
                    bjt.append(
                        {
                            "path": path,
                            "model": target,
                            "kind": "pnp",
                            "pins": {"c": node(plain[1]), "b": node(plain[2]), "e": node(plain[3])},
                        }
                    )
                elif target in cc.NPN_MODELS:
                    bjt.append(
                        {
                            "path": path,
                            "model": target,
                            "kind": "npn",
                            "pins": {
                                "c": node(plain[1]),
                                "b": node(plain[2]),
                                "e": node(plain[3]),
                                "s": node(plain[4]),
                            },
                        }
                    )
            elif kind == "m":
                mos.append(
                    {
                        "path": path,
                        "model": plain[5].lower(),
                        "pins": {"d": node(plain[1]), "g": node(plain[2]), "s": node(plain[3]), "b": node(plain[4])},
                    }
                )

    walk(top, prefix, nodemap, 0)
    return mos, bjt


def flat_devices_in_deck(circuit_text: str, deck_text: str) -> tuple[list[dict], list[dict]]:
    """Every MOS and BJT inside every top-level instance of a circuit subcircuit in `deck_text`."""
    subckts = _subckts(circuit_text)
    mos: list[dict] = []
    bjt: list[dict] = []
    in_sub = False
    for _, line in cc.logical_lines(deck_text):
        words = line.split()
        head = words[0].lower()
        if head == ".subckt":
            in_sub = True
        elif head == ".ends":
            in_sub = False
        elif not in_sub and head[0] == "x":
            plain = [w for w in words if "=" not in w]
            target = plain[-1].lower()
            if target in subckts:
                nodemap = {p: ("0" if n == "0" else n.lower()) for p, n in zip(subckts[target]["pins"], plain[1:-1])}
                dm, db = flatten_devices(circuit_text, target, nodemap, f"{head}.")
                mos += dm
                bjt += db
    return mos, bjt


def _error_line(log: str) -> str:
    dc = [ln.strip() for ln in log.splitlines() if re.search(r"DC path to ground", ln, re.I)]
    if dc:
        return dc[0][:200]
    lines = [
        ln.strip()
        for ln in log.splitlines()
        if re.search(r"error|fatal|abort|too small|failed to|unable|bound", ln, re.I)
        and not re.search(r"failed steps|failed linear|convergence failures|steps attempted", ln, re.I)
    ]
    return (lines[-1] if lines else log.strip().splitlines()[-1] if log.strip() else "no output")[:200]


def _simulate_raw(deck_text: str, work: Path, raw: Path, timeout: int) -> tuple[int, str]:
    (work / "bench.cir").write_text(deck_text)
    if raw.exists():
        raw.unlink()
    env = {**os.environ, "OMP_NUM_THREADS": "1"}
    try:
        result = subprocess.run(
            [XYCE, "-r", str(raw), "bench.cir"],
            cwd=work,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        ok = result.returncode == 0 and raw.exists() and raw.stat().st_size > 0
        return (0 if ok else (result.returncode or 1)), result.stdout + result.stderr
    except subprocess.TimeoutExpired:
        return 124, f"run stopped after {timeout} s\n"


def _simulate_noise(deck_text: str, work: Path, csv_path: Path, timeout: int) -> tuple[int, str]:
    (work / "bench.cir").write_text(deck_text)
    if csv_path.exists():
        csv_path.unlink()
    env = {**os.environ, "OMP_NUM_THREADS": "1"}
    try:
        result = subprocess.run(
            [XYCE, "bench.cir"],
            cwd=work,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        ok = result.returncode == 0 and csv_path.exists() and csv_path.stat().st_size > 0
        return (0 if ok else (result.returncode or 1)), result.stdout + result.stderr
    except subprocess.TimeoutExpired:
        return 124, f"run stopped after {timeout} s\n"


def _merge_options(lines: list[str], opt: str) -> str:
    merged_lines = list(lines)
    extra_opts: list[str] = []
    for raw_opt in opt.splitlines():
        m_opt = re.match(r"^\s*\.options\s+(\S+)\s+(.*)$", raw_opt.strip(), re.I)
        if not m_opt:
            if raw_opt.strip():
                extra_opts.append(raw_opt)
            continue
        grp = m_opt.group(1).lower()
        new_toks = m_opt.group(2).split()
        new_keys = {t.split("=", 1)[0].lower() for t in new_toks if "=" in t}
        merged = False
        for li, bln in enumerate(merged_lines):
            m_ex = re.match(rf"^\s*\.options\s+{re.escape(grp)}\b(.*)$", bln, re.I)
            if m_ex:
                kept = [
                    t
                    for t in m_ex.group(1).split()
                    if not ("=" in t and t.split("=", 1)[0].lower() in new_keys)
                ]
                merged_lines[li] = f".options {grp} " + " ".join(kept + new_toks)
                merged = True
                break
        if not merged:
            extra_opts.append(raw_opt)
    if extra_opts:
        return "\n".join(merged_lines[:1] + extra_opts + merged_lines[1:]) + "\n"
    return "\n".join(merged_lines) + "\n"


def run(
    deck: str,
    keep: Path | None = None,
    base_dir: Path | None = None,
    timeout: int = RUN_TIMEOUT_S,
) -> tuple[list[m.Plot], list[str], str, tuple | None]:
    """Simulate one Xyce bench deck under GF180MCU signoff rules."""
    if DEADLINE is not None and time.monotonic() > DEADLINE:
        raise RunError("not run: grading deadline reached")
    analyses = [a.lower() for a in ANALYSIS_LINE.findall(deck)]
    if len(analyses) != 1:
        raise RunError(f"a Xyce bench runs exactly one analysis (found {analyses})")
    is_noise = analyses[0] == ".noise"
    is_tran = analyses[0] == ".tran"
    is_ac = analyses[0] == ".ac"
    is_uic = is_tran and bool(re.search(r"^\s*\.tran\b.*\buic\b", deck, re.I | re.M))
    kind = KIND.search(deck)
    label = kind.group(1) if kind else "bench"
    work = Path(tempfile.mkdtemp(prefix="tps7a47-"))
    try:
        lines = deck.splitlines()
        circuit_parts: list[str] = []
        violations: list[str] = []
        for i, line in enumerate(lines):
            match = INCLUDE_RE.match(line)
            if not match:
                continue
            inc_path = Path(match.group(3))
            if not inc_path.is_absolute() and base_dir is not None:
                inc_path = base_dir / inc_path
            resolved = str(inc_path.resolve())
            if any(resolved.startswith(p) for p in NOT_THE_CIRCUIT):
                continue
            try:
                included = inc_path.read_text(errors="replace")
            except OSError as error:
                raise RunError(f"cannot read {inc_path}: {error}") from error
            found = cc.violations(included, [m.TOP, *m.TOP_PINS])
            if found:
                raise RunError("netlist: " + "; ".join(found[:5]))
            graded = rewrite(included)
            circuit_parts.append(graded)
            copy = work / f"circuit_{i}.spi"
            copy.write_text(graded)
            lines[i] = f'{match.group(1)}"{copy}"'
        if not circuit_parts:
            raise RunError("bench must include the circuit under test")
        rewritten_deck = "\n".join(lines) + "\n"
        mos_devices, bjt_devices = flat_devices_in_deck("\n".join(circuit_parts), rewritten_deck)
        if not mos_devices:
            raise RunError(f"bench does not instantiate {m.TOP}")

        # Non-uic transient decks run DC OP first, so start with searchmethod=2 just like DC/AC/Noise!
        retries = TRAN_RETRIES if is_uic else (
            (
                ".options nonlin searchmethod=2 maxstep=300 rhstol=1e-9",
                ".options nonlin searchmethod=2 maxstep=300 rhstol=1e-9\n.options device gmin=1e-11",
                None,
                ".options nonlin searchmethod=2 maxstep=300 rhstol=1e-9\n.options timeint method=gear",
            )
            if is_tran
            else DC_RETRIES
        )
        code, log = 1, ""
        raw = work / "signoff.raw"
        csv_path = work / "noise.csv"
        winning_deck = rewritten_deck
        for idx, opt in enumerate(retries):
            if DEADLINE is not None and time.monotonic() > DEADLINE:
                raise RunError("not run: grading deadline reached")
            attempt_deck = rewritten_deck if opt is None else _merge_options(lines, opt)
            is_last = idx == len(retries) - 1
            if is_last:
                step_cap = timeout
            elif is_tran:
                step_cap = min(timeout, 45 if idx == 0 else 90)
            elif is_ac:
                step_cap = min(timeout, 30)
            else:
                step_cap = min(timeout, 25)
            if is_noise:
                code, log = _simulate_noise(attempt_deck, work, csv_path, step_cap)
            else:
                code, log = _simulate_raw(attempt_deck, work, raw, step_cap)
            if code == 0:
                winning_deck = attempt_deck
                break
        if code != 0:
            raise RunError(f"Xyce failed (exit {code}): {_error_line(log)}")

        if is_noise:
            noise_data = m.read_noise_csv(csv_path)
            op_lines = []
            for ln in winning_deck.splitlines():
                if re.match(r"^\s*\.noise\b", ln, re.I):
                    op_lines.append(".op")
                elif re.match(r"^\s*\.print\s+noise\b", ln, re.I):
                    continue
                else:
                    op_lines.append(ln)
            op_code, op_log = _simulate_raw("\n".join(op_lines) + "\n", work, raw, min(timeout, 30))
            if op_code != 0:
                raise RunError(f"Xyce noise shadow .op failed (exit {op_code}): {_error_line(op_log)}")
            op_plots = m.read_raw(raw)
            for plot in op_plots:
                violations += m.rating_violations(mos_devices, bjt_devices, plot, f"{label} op", is_tran=False)
            return op_plots, violations, log, noise_data

        plots = m.read_raw(raw)
        has_op_in_ac = any("operating point" in p.name.lower() for p in plots)
        for plot in plots:
            name = plot.name.lower()
            if "ac analysis" in name:
                continue
            tran_plot = "transient" in name
            where = re.search(r"step (\d+) of", name)
            tag = f"{label} step {where.group(1)}" if where else label
            violations += m.rating_violations(mos_devices, bjt_devices, plot, tag, is_tran=tran_plot)

        if is_ac and not has_op_in_ac:
            op_lines = []
            for ln in winning_deck.splitlines():
                if re.match(r"^\s*\.ac\b", ln, re.I):
                    op_lines.append(".op")
                else:
                    op_lines.append(ln)
            op_code, op_log = _simulate_raw("\n".join(op_lines) + "\n", work, raw, min(timeout, 30))
            if op_code != 0:
                raise RunError(f"Xyce AC shadow .op failed (exit {op_code}): {_error_line(op_log)}")
            op_plots = m.read_raw(raw)
            for plot in op_plots:
                violations += m.rating_violations(mos_devices, bjt_devices, plot, f"{label} op", is_tran=False)
            plots = op_plots + plots

        return plots, violations, log, None
    finally:
        if keep:
            shutil.copytree(work, keep, dirs_exist_ok=True)
        shutil.rmtree(work, ignore_errors=True)
