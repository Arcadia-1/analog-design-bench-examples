#!/usr/bin/env python3
"""Netlist legality checker for the 7-bit 300 MS/s IHP SG13G2 SAR ADC task.

Usage:
    check_circuit.py <circuit.spi>
"""

from __future__ import annotations

import math
import os
import re
import sys

TOP = "sar_adc"
TOP_PORTS = "vinp vinn clk rst_n start done D6 D5 D4 D3 D2 D1 D0 VDD VSS".split()
RANGES = {
    "mos": {
        "w": (0.15e-6, 100e-3),
        "l": (0.13e-6, 20e-6),
        "ng": (1, 100000),
        "m": (1, 100000),
        "ad": (0.0, 1e-9),
        "as": (0.0, 1e-9),
        "pd": (0.0, 1e-3),
        "ps": (0.0, 1e-3),
    },
    "cap": {
        "w": (1.14e-6, 1000e-6),
        "l": (1.14e-6, 1000e-6),
        "m": (1, 100000),
    },
}
METAL_CAP_MIN = 0.5e-15
METAL_CAP_MAX = 2.0e-12
DIFF_LEN_MAX = 0.6e-6
MAX_HIER_DEPTH = 32
GLOBAL_GROUNDS = {"0", "gnd", "gnd!", "0.0", ".0", "00"}
DEVICES = {
    "sg13_lv_nmos": ("mos", 4),
    "sg13_lv_pmos": ("mos", 4),
    "cap_cmim": ("cap", 2),
}
PDK_RESERVED = {
    "cap_cmim_mm",
    "dantenna",
    "dpantenna",
    "isolbox",
    "dpwdnw",
    "ddnwpsub",
    "schottky_nbl1",
    "diodevdd_2kv",
    "diodevdd_4kv",
    "diodevss_2kv",
    "diodevss_4kv",
}
SI = {
    "f": 1e-15,
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "m": 1e-3,
    "k": 1e3,
    "meg": 1e6,
    "g": 1e9,
}
MAX_BYTES = 2_000_000
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$", re.I)


def _stdcell_path() -> str:
    pdk = os.environ.get("IHP_PDK_ROOT")
    if not pdk:
        pdk_root = os.environ.get("PDK_ROOT", "/opt/ihp/pdk")
        pdk = os.path.join(pdk_root, "ihp-sg13g2")
    return os.path.join(pdk, "libs.ref/sg13g2_stdcell/spice/sg13g2_stdcell.spice")


def num(s: str) -> float:
    m = re.fullmatch(
        r"([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)(meg|[fpnumkg])?", s.lower()
    )
    if not m:
        raise ValueError(s)
    val = float(m.group(1)) * SI.get(m.group(2) or "", 1.0)
    if not math.isfinite(val):
        raise ValueError(s)
    return val


def stdcells() -> dict[str, int]:
    cells: dict[str, int] = {}
    std_path = _stdcell_path()
    if os.path.exists(std_path):
        with open(std_path, errors="replace") as fh:
            for ln in fh:
                if ln.lower().startswith(".subckt "):
                    f = ln.split()
                    cells[f[1].lower()] = len(f) - 2
    return cells


def _parse_full(
    path: str, errs: list[str]
) -> dict[str, tuple[str, list[str], list[str], dict[str, float], bool]]:
    subs: dict[str, tuple[str, list[str], list[str], dict[str, float], bool]] = {}
    cur: str | None = None
    lines: list[str] = []
    with open(path, errors="replace") as fh:
        for raw in fh:
            s = raw.strip()
            if not s:
                continue
            if s.startswith("*"):
                low_c = s.lower()
                if low_c.startswith("*#") or "ng_script" in low_c:
                    errs.append(f"ngspice script comment directive is not allowed: {s[:70]}")
                continue
            s = s.split(";", 1)[0].strip()
            if not s:
                continue
            if s.startswith("+"):
                if not lines:
                    errs.append("continuation line without a preceding line")
                    continue
                lines[-1] += " " + s[1:].strip()
            else:
                lines.append(s)
    for ln in lines:
        low = ln.lower()
        if re.search(r"[$\\'\"`]", ln) or (
            ("{" in ln or "}" in ln) and (
                low.startswith(".subckt") or any(
                    ("{" in t or "}" in t) and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=\{[A-Za-z_][A-Za-z0-9_]*\}", t)
                    for t in ln.split()
                )
            )
        ):
            errs.append(f"characters ; $ \\ {{ }} ` and quotes are not allowed: {ln[:70]}")
            continue
        if low.startswith(".subckt"):
            f = ln.split()
            if cur is not None:
                errs.append(f"nested .subckt: {ln[:70]}")
            if len(f) < 3:
                errs.append(f"malformed .subckt: {ln[:70]}")
                cur = None
                continue
            raw_name = f[1]
            name = raw_name.lower()
            if name in subs:
                errs.append(f"subcircuit {raw_name} defined twice")
            ports: list[str] = []
            defaults: dict[str, float] = {}
            in_params = False
            has_params_kw = False
            for tok in f[2:]:
                tl = tok.lower()
                if tl == "params:":
                    if in_params:
                        errs.append(f"malformed .subckt (duplicate or misplaced params:): {ln[:70]}")
                    in_params = True
                    has_params_kw = True
                    continue
                if "=" in tok:
                    in_params = True
                    k, v = tok.split("=", 1)
                    kl = k.lower()
                    if not kl or not NAME_RE.fullmatch(kl) or kl in ("m", "mult"):
                        errs.append(f"subcircuit {raw_name}: invalid parameter name '{k}'")
                        continue
                    if kl in defaults:
                        errs.append(f"subcircuit {raw_name}: duplicate parameter '{kl}'")
                        continue
                    try:
                        defaults[kl] = num(v)
                    except ValueError:
                        errs.append(f"subcircuit {raw_name}: default {k}={v} is not a plain number")
                else:
                    if in_params:
                        errs.append(f"subcircuit {raw_name}: positional port '{tok}' after parameters")
                    elif ":" in tok or tl in ("param", "params"):
                        errs.append(f"subcircuit {raw_name}: invalid header token '{tok}'")
                    else:
                        ports.append(tok)
            if not ports:
                errs.append(f"subcircuit {raw_name}: missing ports")
            pin_set = {p.lower() for p in ports}
            if set(defaults) & pin_set:
                errs.append(f"subcircuit {raw_name}: parameter collides with pin name")
            cur = name
            subs[name] = (raw_name, ports, [], defaults, bool(defaults) or has_params_kw)
        elif re.match(r"^\.ends(?:\s|$)", low):
            if cur is None:
                errs.append(".ends without .subckt")
            cur = None
        elif low == ".end":
            continue
        elif ln.startswith("."):
            errs.append(f"statement not allowed: {ln[:70]}")
        elif cur is None:
            errs.append(f"element outside a subcircuit: {ln[:70]}")
        else:
            subs[cur][2].append(ln)
    if cur is not None:
        errs.append(f"missing .ends for {subs[cur][0]}")
    return subs


def parse(path: str, errs: list[str]) -> dict[str, tuple[str, list[str], list[str]]]:
    full = _parse_full(path, errs)
    return {k: (v[0], v[1], v[2]) for k, v in full.items()}


def _parse_x_tokens(
    tokens: list[str], sname: str, iname: str, errs: list[str]
) -> tuple[list[str], dict[str, str], bool]:
    pos: list[str] = []
    params: dict[str, str] = {}
    in_params = False
    has_params_kw = False
    for t in tokens:
        tl = t.lower()
        if tl == "params:":
            if in_params:
                errs.append(f"{sname}: {iname}: duplicate or misplaced params:")
            in_params = True
            has_params_kw = True
            continue
        if "=" in t:
            in_params = True
            k, v = t.split("=", 1)
            kl = k.lower()
            if not kl or not NAME_RE.fullmatch(kl):
                errs.append(f"{sname}: {iname}: invalid parameter name '{k}'")
                continue
            if kl in params:
                errs.append(f"{sname}: {iname}: duplicate parameter '{kl}'")
            params[kl] = v
        else:
            if in_params:
                errs.append(f"{sname}: {iname}: positional token '{t}' after parameters")
            elif ":" in t or tl in ("param", "params"):
                errs.append(f"{sname}: {iname}: invalid token '{t}'")
            else:
                pos.append(t)
    return pos, params, has_params_kw


def _resolve_val(v: str, env: dict[str, float]) -> float:
    s = v[1:-1] if (len(v) >= 3 and v[0] == "{" and v[-1] == "}") else v
    vl = s.lower()
    if re.fullmatch(r"[a-z_][a-z0-9_]*", vl) and vl in env:
        return env[vl]
    return num(v)


def _check_pdk_params(
    sname: str,
    iname: str,
    target: str,
    kind: str,
    params: dict[str, str],
    env: dict[str, float],
    errs: list[str],
) -> None:
    parsed_num: dict[str, float] = {}
    for k, v in params.items():
        if k not in RANGES[kind]:
            errs.append(f"{sname}: {iname}: parameter {k} not allowed for {target}")
            continue
        try:
            x = _resolve_val(v, env)
        except ValueError:
            errs.append(f"{sname}: {iname}: {k}={v} is not a plain number")
            continue
        lo, hi = RANGES[kind][k]
        if not lo * (1.0 - 1e-9) <= x <= hi * (1.0 + 1e-9) or (
            k in ("m", "ng") and x != int(x)
        ):
            errs.append(f"{sname}: {iname}: {k}={v} outside [{lo:g}, {hi:g}]")
        parsed_num[k] = x
    if kind == "mos":
        if "w" not in params or "l" not in params:
            errs.append(f"{sname}: {iname}: w and l are required")
        elif "w" in parsed_num:
            w_val = parsed_num["w"]
            ng_val = parsed_num.get("ng", 1.0)
            if ng_val >= 1.0 and ng_val == int(ng_val) and (w_val / ng_val) < 0.15e-6 * (1.0 - 1e-9):
                errs.append(f"{sname}: {iname}: per-finger width w/ng={w_val / ng_val:g} below 0.15u")
            area_lim = DIFF_LEN_MAX * w_val * (1.0 + 1e-9)
            perim_lim = 2.0 * (w_val + DIFF_LEN_MAX) * (1.0 + 1e-9)
            for ak in ("ad", "as"):
                if ak in parsed_num and parsed_num[ak] > area_lim:
                    errs.append(
                        f"{sname}: {iname}: {ak}={params[ak]} exceeds 0.6u*w ({area_lim:g})"
                    )
            for pk in ("pd", "ps"):
                if pk in parsed_num and parsed_num[pk] > perim_lim:
                    errs.append(
                        f"{sname}: {iname}: {pk}={params[pk]} exceeds 2*(w+0.6u) ({perim_lim:g})"
                    )
    if kind == "cap":
        if "w" not in params or "l" not in params:
            errs.append(f"{sname}: {iname}: w and l are required")


def _resolve_subckt_call(
    sname: str,
    iname: str,
    target: str,
    params: dict[str, str],
    env: dict[str, float],
    target_defaults: dict[str, float],
    errs: list[str],
) -> dict[str, float]:
    overrides: dict[str, float] = {}
    for k, v in params.items():
        if k in ("m", "mult"):
            errs.append(
                f"{sname}: {iname}: parameter '{k}' is not allowed on local subcircuit {target}; "
                "apply m on individual devices instead"
            )
            continue
        if k not in target_defaults:
            errs.append(f"{sname}: {iname}: unknown parameter '{k}' for local subcircuit {target}")
            continue
        try:
            overrides[k] = _resolve_val(v, env)
        except ValueError:
            errs.append(f"{sname}: {iname}: {k}={v} is not a plain number")
    return {**target_defaults, **overrides}


def check_circuit(path: str, errs: list[str]) -> None:
    if os.path.islink(path):
        errs.append("circuit.spi must be a regular file")
        return
    if not os.path.isfile(path):
        errs.append(f"{path} is missing")
        return
    if os.path.getsize(path) > MAX_BYTES:
        errs.append(f"circuit.spi is larger than {MAX_BYTES} bytes")
        return

    subs = _parse_full(path, errs)
    cells = stdcells()
    if not cells:
        errs.append(f"IHP SG13G2 standard-cell library not found at {_stdcell_path()}")
        return
    for low, (raw_name, _, _, _, _) in subs.items():
        if (
            low in DEVICES
            or low in PDK_RESERVED
            or low.startswith(("sg13_", "sg13g2_"))
            or low in cells
        ):
            errs.append(f"subcircuit name {raw_name} is reserved (PDK device or standard cell)")
    if TOP not in subs:
        errs.append(f"subcircuit {TOP} is not defined")
        return
    if [p.lower() for p in subs[TOP][1]] != [p.lower() for p in TOP_PORTS]:
        errs.append(f"{TOP} ports must be: {' '.join(TOP_PORTS)}")
    if subs[TOP][3] or subs[TOP][4]:
        errs.append(f"{TOP} must not declare subcircuit parameters")

    calls: dict[str, list[tuple[str, int]]] = {s: [] for s in subs}
    parsed_body: dict[str, list[tuple[str, str, str, str, dict[str, str]]]] = {s: [] for s in subs}

    for s, (sname, _ports, body, _defaults, _has_p) in subs.items():
        seen: set[str] = set()
        for ln in body:
            f = ln.split()
            iname = f[0]
            if iname[0] not in "XxCc":
                errs.append(f"{sname}: only X instances and C metal capacitors are allowed: {ln[:70]}")
                continue
            if iname.upper() in seen:
                errs.append(f"{sname}: duplicate instance {iname}")
            seen.add(iname.upper())

            if iname[0] in "Cc":
                if len(f) != 4 or "=" in ln:
                    errs.append(
                        f"{sname}: {iname}: a metal capacitor takes two nodes and one plain value: {ln[:70]}"
                    )
                    continue
                for nd in f[1:3]:
                    if nd.lower() in GLOBAL_GROUNDS:
                        errs.append(f"{sname}: {iname}: global ground node '{nd}' is not allowed")
                parsed_body[s].append(("c", iname, f[3], "", {}))
                continue

            pos, params, has_params_kw = _parse_x_tokens(f[1:], sname, iname, errs)
            if not pos:
                errs.append(f"{sname}: {iname} has no subcircuit")
                continue
            target, nodes = pos[-1], pos[:-1]
            for nd in nodes:
                if nd.lower() in GLOBAL_GROUNDS:
                    errs.append(f"{sname}: {iname}: global ground node '{nd}' is not allowed")
            tlow = target.lower()

            if tlow in DEVICES:
                kind, nterm = DEVICES[tlow]
                if len(nodes) != nterm:
                    errs.append(f"{sname}: {iname} ({target}) needs {nterm} terminals")
                parsed_body[s].append(("x", iname, target, tlow, params))
                continue

            if tlow in cells:
                if params or has_params_kw:
                    errs.append(f"{sname}: {iname}: parameters are not allowed on standard cell {target}")
                if len(nodes) != cells[tlow]:
                    errs.append(f"{sname}: {iname} ({target}) needs {cells[tlow]} terminals")
            elif tlow in subs:
                calls[s].append((tlow, 1))
                if len(nodes) != len(subs[tlow][1]):
                    errs.append(f"{sname}: {iname} ({target}) needs {len(subs[tlow][1])} terminals")
                parsed_body[s].append(("x", iname, target, tlow, params))
            else:
                errs.append(f"{sname}: {iname}: unknown subcircuit or device {target}")

    # 3-color cycle detection + hierarchy depth check
    state: dict[str, int] = {}
    has_cycle = False

    def visit(s: str, stack: list[str]) -> None:
        nonlocal has_cycle
        state[s] = 1
        for t in {callee for callee, _ in calls.get(s, ())}:
            if state.get(t) == 1:
                has_cycle = True
                errs.append(
                    f"recursive subcircuit instantiation: {' -> '.join(subs[u][0] for u in stack + [t])}"
                )
            elif not state.get(t):
                visit(t, stack + [t])
        state[s] = 2

    for s in subs:
        if not state.get(s):
            visit(s, [s])

    validated_envs: set[tuple[str, tuple[tuple[str, float], ...]]] = set()

    def validate_env(s_name: str, env: dict[str, float], recurse: bool, depth_cur: int = 1) -> None:
        if depth_cur > MAX_HIER_DEPTH:
            return
        key = (s_name, tuple(sorted(env.items())))
        if key in validated_envs:
            return
        validated_envs.add(key)
        sname = subs[s_name][0]
        for etype, iname, target, tlow, params in parsed_body[s_name]:
            if etype == "c":
                try:
                    c = _resolve_val(target, env)
                except ValueError:
                    errs.append(f"{sname}: {iname}: value {target} is not a plain number")
                    continue
                if c < METAL_CAP_MIN * (1.0 - 1e-9):
                    errs.append(f"{sname}: {iname}: value {target} below {METAL_CAP_MIN:g} F")
                elif c > METAL_CAP_MAX * (1.0 + 1e-9):
                    errs.append(f"{sname}: {iname}: value {target} above {METAL_CAP_MAX:g} F")
            elif tlow in DEVICES:
                kind, _ = DEVICES[tlow]
                _check_pdk_params(sname, iname, target, kind, params, env, errs)
            elif tlow in subs:
                child_env = _resolve_subckt_call(sname, iname, target, params, env, subs[tlow][3], errs)
                if recurse:
                    validate_env(tlow, child_env, True, depth_cur + 1)

    if has_cycle:
        for s in subs:
            validate_env(s, dict(subs[s][3]), False)
    else:
        validate_env(TOP, {}, True)
        for s in subs:
            validate_env(s, dict(subs[s][3]), True)

    if not has_cycle and TOP in subs:
        memo_d: dict[str, int] = {}

        def depth(s: str) -> int:
            if s not in memo_d:
                children = [callee for callee, _ in calls[s]]
                memo_d[s] = 1 + (max((depth(t) for t in children), default=0))
            return memo_d[s]

        d_top = depth(TOP)
        if d_top > MAX_HIER_DEPTH:
            errs.append(f"subcircuit hierarchy depth {d_top} exceeds limit {MAX_HIER_DEPTH}")

        area_um2 = compute_layout_area_um2(_LaPath(path).read_text(encoding="utf-8", errors="ignore"))
        _la_allow, _la_ok, _la_err = evaluate_layout_area_policy(area_um2)
        if not _la_allow:
            errs.append(_la_err)


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    circuit = sys.argv[1]
    errs: list[str] = []
    check_circuit(circuit, errs)
    for e in errs:
        print("RULE:", e)
    print("netlist rules:", "clean" if not errs else f"{len(errs)} violation(s)")
    sys.exit(1 if errs else 0)


# --- Unified layout-planning area model (canonical 50T formula) ---
import sys as _la_sys
from pathlib import Path as _LaPath

AREA_MAX_UM2 = 2000.0
_LAYOUT_PDK = 'ihp'
_LAYOUT_TOPS = [('sar_adc', 1.0)]
_LAYOUT_IS_VACASK = False
for _la_d in ((str(_LaPath(__file__).resolve().parent),) if "__file__" in globals() else ()) + ("/tests",):
    if _LaPath(_la_d, "layout_area_v3.py").is_file():
        if _la_d not in _la_sys.path: _la_sys.path.append(_la_d)
        break
from layout_area_v3 import AREA_HARD_ABORT_MULT, compute_layout_area_um2 as _la_compute, evaluate_layout_area_policy as _la_policy

def compute_layout_area_um2(text, tops=None):
    return _la_compute(text, _LAYOUT_PDK, _LAYOUT_TOPS if tops is None else tops, is_vacask=_LAYOUT_IS_VACASK)

def evaluate_layout_area_policy(area_um2: float, area_max_um2: float | None = None):
    return _la_policy(area_um2, AREA_MAX_UM2 if area_max_um2 is None else area_max_um2)
# --- End unified layout-planning area model ---


if __name__ == "__main__":
    main()
