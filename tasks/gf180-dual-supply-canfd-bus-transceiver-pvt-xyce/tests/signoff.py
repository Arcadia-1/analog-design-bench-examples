"""GF180MCU geometry and SOA checks adapted from the TPS2052 task."""

from __future__ import annotations

import hashlib
import math
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import check_circuit as cc
import ratings as m

XYCE = os.environ.get("XYCE", "Xyce")
DC_RETRIES = (
    ".options nonlin searchmethod=2 maxstep=500",
    ".options nonlin searchmethod=2 maxstep=500\n.options device gmin=1e-10",
    ".options nonlin searchmethod=2 maxstep=300 rhstol=1e-9\n.options device gmin=1e-11",
    ".options nonlin searchmethod=2 maxstep=300 rhstol=1e-9",
)
TRAN_UIC_RETRIES = (
    None,
    ".options nonlin searchmethod=2 maxstep=500",
    ".options nonlin searchmethod=2 maxstep=500\n.options device gmin=1e-10",
    ".options nonlin searchmethod=2 maxstep=500\n.options timeint method=gear",
)
TRAN_OP_RETRIES = (
    ".options nonlin searchmethod=2 maxstep=500",
    ".options nonlin searchmethod=2 maxstep=500\n.options device gmin=1e-10",
    ".options nonlin searchmethod=2 maxstep=500\n.options device gmin=1e-11",
    ".options nonlin searchmethod=2 maxstep=500\n.options timeint method=gear",
)
RUN_TIMEOUT_S = int(os.environ.get("XYCE_TIMEOUT", "180"))
DEADLINE = None  # optional time.monotonic() ceiling

DIFFUSION_M = 0.18e-6
NOT_THE_CIRCUIT = ("/opt/gf180/", "/app/analog_arena_tests/")
INCLUDE_RE = re.compile(r'^(\s*\.inc(?:lude)?\s+)("?)([^"\s]+)("?)\s*$', re.IGNORECASE)
ANALYSIS_LINE = re.compile(
    r"^\s*(\.dc|\.ac|\.tran|\.noise|\.op)\b", re.IGNORECASE | re.MULTILINE
)
KIND = re.compile(r"bench:\s*(\w+)")


class RunError(Exception):
    pass


def _params(words: list[str]) -> dict[str, str]:
    return {w.split("=", 1)[0].lower(): w.split("=", 1)[1] for w in words if "=" in w}


_PARAM_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _resolve_param(val: str, env: dict[str, str]) -> str:
    s = val.strip()
    if len(s) >= 3 and s[0] == "{" and s[-1] == "}":
        inner = s[1:-1]
        if _PARAM_IDENT_RE.fullmatch(inner) and inner.lower() in env:
            return env[inner.lower()]
        return val
    return env.get(s.lower(), val)


def _header_pins_defaults(words: list[str]) -> tuple[list[str], dict[str, str], bool]:
    pins: list[str] = []
    defaults: dict[str, str] = {}
    in_params = False
    saw_params = False
    for tok in words[2:]:
        if tok.lower() == "params:":
            in_params = True
            saw_params = True
            continue
        if "=" in tok:
            in_params = True
            saw_params = True
            k, _, v = tok.partition("=")
            defaults[k.lower()] = v
        elif not in_params:
            pins.append(tok)
    return pins, defaults, saw_params


def _specialize_parameterized(circuit_text: str) -> str:
    """Resolve and specialize parameterized local .subckt blocks into concrete parameter-free subcircuits."""
    orig: dict[str, tuple[str, list[str], dict[str, str], list[list[str]]]] = {}
    order: list[str] = []
    top_other: list[str] = []
    cur: str | None = None
    has_params = False
    for _, line in cc.logical_lines(circuit_text):
        words = line.split()
        head = words[0].lower()
        if head == ".subckt" and len(words) >= 2:
            cur = words[1].lower()
            pins, defaults, saw_p = _header_pins_defaults(words)
            if saw_p:
                has_params = True
            orig[cur] = (words[1], pins, defaults, [])
            order.append(cur)
        elif head == ".ends":
            cur = None
        elif cur is not None:
            if any(w.lower() == "params:" for w in words[1:]):
                has_params = True
            orig[cur][3].append(words)
        else:
            top_other.append(line)
    if not has_params:
        return circuit_text

    used_names = set(orig)
    emitted: dict[tuple[str, tuple[tuple[str, str], ...]], str] = {}
    blocks_out: list[str] = []
    seq = [0]

    def _alloc_name(base_raw: str, env_key: tuple[tuple[str, str], ...], has_dflts: bool) -> str:
        if not has_dflts and not env_key:
            return base_raw
        while True:
            seq[0] += 1
            cand = f"{base_raw}__p{seq[0]}"
            if cand.lower() not in used_names:
                used_names.add(cand.lower())
                return cand

    def _emit(name_low: str, env: dict[str, str], depth: int = 0) -> str:
        if depth > cc.MAX_DEPTH:
            raise ValueError(f"subcircuit nesting deeper than {cc.MAX_DEPTH} levels")
        env_key = tuple(sorted(env.items()))
        key = (name_low, env_key)
        if key in emitted:
            return emitted[key]
        raw_name, raw_pins, defaults, body = orig[name_low]
        out_name = _alloc_name(raw_name, env_key, bool(defaults))
        emitted[key] = out_name
        body_lines: list[str] = []
        for words in body:
            kind = words[0][0].lower()
            positional: list[str] = []
            kv_pairs: list[tuple[str, str]] = []
            in_p = False
            for tok in words[1:]:
                if tok.lower() == "params:":
                    in_p = True
                    continue
                if "=" in tok:
                    in_p = True
                    rk, _, rv = tok.partition("=")
                    kv_pairs.append((rk, rv))
                elif not in_p:
                    positional.append(tok)
            if kind == "x" and positional and positional[-1].lower() in orig:
                target = positional[-1].lower()
                child_env = dict(orig[target][2])
                m_tok: str | None = None
                for rk, rv in kv_pairs:
                    kl = rk.lower()
                    resolved = _resolve_param(rv, env)
                    if kl == "m":
                        m_tok = f"{rk}={resolved}"
                    else:
                        child_env[kl] = resolved
                spec_target = _emit(target, child_env, depth + 1)
                line_toks = [words[0], *positional[:-1], spec_target]
                if m_tok is not None:
                    line_toks.append(m_tok)
                body_lines.append(" ".join(line_toks))
            else:
                new_toks = [words[0], *positional]
                for rk, rv in kv_pairs:
                    new_toks.append(f"{rk}={_resolve_param(rv, env)}")
                body_lines.append(" ".join(new_toks))
        header = " ".join([".subckt", out_name, *raw_pins])
        blocks_out.append("\n".join([header, *body_lines, f".ends {out_name}"]))
        return out_name

    roots = [n for n in order if not orig[n][2]] or list(order)
    for n in roots:
        _emit(n, dict(orig[n][2]), 0)
    return "\n".join(top_other + blocks_out) + "\n"


def rewrite(circuit_text: str) -> str:
    """Expand X-line multipliers into parallel copies and add GF180MCU xschem diffusion geometry to every MOS."""
    circuit_text = _specialize_parameterized(circuit_text)
    out: list[str] = []
    lines = cc.logical_lines(circuit_text)
    used = {line.split()[0].lower() for _, line in lines}
    for _, line in lines:
        words = line.split()
        kind = words[0][0].lower()
        params = _params(words)
        if kind == "x" and "m" in params:
            k = int(cc.spice_number(params["m"]) or 1)
            keep = [w for w in words[1:] if not w.lower().startswith("m=")]
            if k > 1:
                for i in range(1, k + 1):
                    name = f"{words[0]}_m{i}"
                    while name.lower() in used:
                        name += "_"
                    used.add(name.lower())
                    out.append(" ".join([name, *keep]))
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
                        for k, v in (
                            ("ad", area),
                            ("as", area),
                            ("pd", perimeter),
                            ("ps", perimeter),
                        )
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
            pins, _, _ = _header_pins_defaults(words)
            found[current] = {"pins": [w.lower() for w in pins], "lines": []}
        elif head == ".ends":
            current = None
        elif current:
            found[current]["lines"].append(words)
    return found


def flatten_devices(
    circuit_text: str, top: str, nodemap: dict[str, str], prefix: str
) -> tuple[list[dict], list[dict]]:
    """Return (flattened MOS list, flattened BJT list) inside one instance of `top` (depth <= 32)."""
    subckts = _subckts(circuit_text)
    mos: list[dict] = []
    bjt: list[dict] = []

    def walk(name: str, pfx: str, nmap: dict[str, str], depth: int) -> None:
        if depth > cc.MAX_DEPTH:
            raise ValueError(f"subcircuit nesting deeper than {cc.MAX_DEPTH} levels")

        def node(n: str) -> str:
            nl = n.lower()
            return "0" if nl == "0" else nmap.get(nl, f"{pfx}{nl}")

        for words in subckts[name]["lines"]:
            kind = words[0][0].lower()
            plain = [w for w in words if "=" not in w and w.lower() != "params:"]
            path = f"{pfx}{words[0].lower()}"
            if kind == "x":
                target = plain[-1].lower()
                if target in subckts:
                    walk(
                        target,
                        f"{path}.",
                        {
                            p: node(n)
                            for p, n in zip(subckts[target]["pins"], plain[1:-1])
                        },
                        depth + 1,
                    )
                elif target in cc.PNP_MODELS:
                    bjt.append(
                        {
                            "path": path,
                            "model": target,
                            "kind": "pnp",
                            "pins": {
                                "c": node(plain[1]),
                                "b": node(plain[2]),
                                "e": node(plain[3]),
                            },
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
                        "pins": {
                            "d": node(plain[1]),
                            "g": node(plain[2]),
                            "s": node(plain[3]),
                            "b": node(plain[4]),
                        },
                    }
                )

    walk(top, prefix, nodemap, 0)
    return mos, bjt


def flat_devices_in_deck(
    circuit_text: str, deck_text: str
) -> tuple[list[dict], list[dict]]:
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
            plain = [w for w in words if "=" not in w and w.lower() != "params:"]
            target = plain[-1].lower()
            if target in subckts:
                nodemap = {
                    p: ("0" if n == "0" else n.lower())
                    for p, n in zip(subckts[target]["pins"], plain[1:-1])
                }
                dm, db = flatten_devices(circuit_text, target, nodemap, f"{head}.")
                mos += dm
                bjt += db
    return mos, bjt


def _error_line(log: str) -> str:
    dc = [
        ln.strip()
        for ln in log.splitlines()
        if re.search(r"DC path to ground", ln, re.IGNORECASE)
    ]
    if dc:
        return dc[0][:200]
    lines = [
        ln.strip()
        for ln in log.splitlines()
        if re.search(
            r"error|fatal|abort|too small|failed to|unable|bound", ln, re.IGNORECASE
        )
        and not re.search(
            r"failed steps|failed linear|convergence failures|steps attempted",
            ln,
            re.IGNORECASE,
        )
    ]
    return (
        lines[-1]
        if lines
        else log.strip().splitlines()[-1]
        if log.strip()
        else "no output"
    )[:200]


def _simulate_raw(
    deck_text: str, work: Path, raw: Path, timeout: int
) -> tuple[int, str]:
    (work / "bench.cir").write_text(deck_text)
    if raw.exists():
        raw.unlink()
    env = {**os.environ, "OMP_NUM_THREADS": "1"}
    try:
        result = subprocess.run(
            [XYCE, "-r", str(raw), "bench.cir"],
            cwd=work,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        ok = result.returncode == 0 and raw.exists() and raw.stat().st_size > 0
        return (0 if ok else (result.returncode or 1)), result.stdout + result.stderr
    except subprocess.TimeoutExpired:
        return 124, f"run stopped after {timeout} s\n"


def _merge_options(lines: list[str], opt: str) -> str:
    merged_lines = list(lines)
    extra_opts: list[str] = []
    for raw_opt in opt.splitlines():
        m_opt = re.match(
            r"^\s*\.options\s+(\S+)\s+(.*)$", raw_opt.strip(), re.IGNORECASE
        )
        if not m_opt:
            if raw_opt.strip():
                extra_opts.append(raw_opt)
            continue
        grp = m_opt.group(1).lower()
        new_toks = m_opt.group(2).split()
        new_keys = {t.split("=", 1)[0].lower() for t in new_toks if "=" in t}
        merged = False
        for li, bln in enumerate(merged_lines):
            m_ex = re.match(
                rf"^\s*\.options\s+{re.escape(grp)}\b(.*)$", bln, re.IGNORECASE
            )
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
    seed: int | None = None,
    peer: bool = False,
) -> tuple[list[m.Plot], list[str], str]:
    """Simulate one Xyce bench deck under GF180MCU signoff rules."""
    if DEADLINE is not None and time.monotonic() > DEADLINE:
        raise RunError("not run: grading deadline reached")
    analyses = [a.lower() for a in ANALYSIS_LINE.findall(deck)]
    if len(analyses) != 1:
        raise RunError(f"a Xyce bench runs exactly one analysis (found {analyses})")
    is_tran = analyses[0] == ".tran"
    is_uic = is_tran and bool(
        re.search(r"^\s*\.tran\b.*\buic\b", deck, re.IGNORECASE | re.MULTILINE)
    )
    kind = KIND.search(deck)
    label = kind.group(1) if kind else "bench"
    work = Path(tempfile.mkdtemp(prefix="canfd-"))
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
            if seed is not None:
                graded = mismatch(graded, seed, peer=peer)
            circuit_parts.append(graded)
            copy = work / f"circuit_{i}.spi"
            copy.write_text(graded)
            lines[i] = f'{match.group(1)}"{copy}"'
        if not circuit_parts:
            raise RunError("bench must include the circuit under test")
        rewritten_deck = "\n".join(lines) + "\n"
        mos_devices, bjt_devices = flat_devices_in_deck(
            "\n".join(circuit_parts), rewritten_deck
        )
        if not mos_devices:
            raise RunError(f"bench does not instantiate {m.TOP}")

        retries = (
            TRAN_UIC_RETRIES if is_uic else (TRAN_OP_RETRIES if is_tran else DC_RETRIES)
        )
        code, log = 1, ""
        raw = work / "signoff.raw"
        for opt in retries:
            if DEADLINE is not None and time.monotonic() > DEADLINE:
                raise RunError("not run: grading deadline reached")
            attempt_deck = rewritten_deck if opt is None else _merge_options(lines, opt)
            step_cap = timeout
            code, log = _simulate_raw(attempt_deck, work, raw, step_cap)
            if code in (0, 124):
                break
        if code == 124:
            raise RunError(f"Xyce timed out after {timeout} s (exit 124): {_error_line(log)}")
        if code != 0:
            raise RunError(f"Xyce failed (exit {code}): {_error_line(log)}")

        plots = m.read_raw(raw)
        for plot in plots:
            name = plot.name.lower()
            tran_plot = "transient" in name
            where = re.search(r"step (\d+) of", name)
            tag = f"{label} step {where.group(1)}" if where else label
            violations += m.rating_violations(
                mos_devices,
                bjt_devices,
                plot,
                tag,
                is_tran=tran_plot,
                check_t0_dc=(tran_plot and not is_uic),
            )

        return plots, violations, log
    finally:
        if keep:
            shutil.copytree(work, keep, dirs_exist_ok=True)
        shutil.rmtree(work, ignore_errors=True)


PEER_TOP = "adb_bus_peer"


def _mos_offset_v(seed: int, path: tuple[str, ...], area_um2: float) -> float:
    """Deterministic per-instance-path Gaussian gate offset (invariant to line order)."""
    digest = hashlib.sha256(f"{seed}:{'/'.join(path)}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big")).gauss(
        0.0, 0.004 / math.sqrt(area_um2)
    )


def mismatch(graded: str, seed: int, *, peer: bool = False) -> str:
    """Specialize local cells per instance after rewrite has expanded X multipliers.

    Each flattened MOS instance receives an independent deterministic Gaussian
    gate offset seeded by SHA-256 over ``f"{seed}:{'/'.join(path)}"``, so
    reordering device lines inside any subcircuit yields bit-identical offsets.
    The primary DUT uses prefix ``"dut"`` and the bus peer uses ``"peer"``.
    Retain the local wires and instance names used by the raw probes.
    """
    cells = _subckts(graded)
    result = []
    used = set(graded.lower().split())
    count = 0
    copies = 0

    def emit(cell: str, name: str, depth: int, path: tuple[str, ...]) -> None:
        nonlocal count, copies
        if depth > cc.MAX_DEPTH:
            raise RunError("mismatch hierarchy exceeds allowed depth")
        block = cells[cell]
        lines = [" ".join([".subckt", name, *block["pins"]])]
        for original in block["lines"]:
            words = original.copy()
            kind = words[0][0].lower()
            if kind == "x" and words[-1].lower() in cells:
                copies += 1
                child = f"adb_offset_cell_{copies}"
                emit(words[-1].lower(), child, depth + 1, (*path, words[0].lower()))
                words[-1] = child
            elif kind == "m":
                params = _params(words)
                area = (
                    cc.spice_number(params["w"])
                    * cc.spice_number(params["l"])
                    * 1e12
                    * cc.spice_number(params.get("m", "1"))
                )
                shift = _mos_offset_v(seed, (*path, words[0].lower()), area)
                node = f"adb_local_offset_{count}"
                while node in used:
                    node += "_"
                used.add(node)
                lines.append(f"Voffset{count} {node} {words[2]} {shift:.10g}")
                words[2] = node
                count += 1
            lines.append(" ".join(words))
        result.extend([*lines, f".ends {name}"])

    emit(m.TOP, m.TOP, 0, ("dut",))
    if peer:
        emit(m.TOP, PEER_TOP, 0, ("peer",))
    return "\n".join(result) + "\n"
