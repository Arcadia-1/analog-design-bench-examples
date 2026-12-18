#!/usr/bin/env python3
"""Netlist legality checker for the 7-bit 300 MS/s IHP SG13G2 SAR ADC task.

Usage:
    check_circuit.py <circuit.spi>
"""

from __future__ import annotations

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
METAL_CAP_TOTAL_MAX = 10.0e-12
MOS_AREA_TOTAL_MAX = 1000.0e-12
MIM_AREA_TOTAL_MAX = 7000.0e-12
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
    return float(m.group(1)) * SI.get(m.group(2) or "", 1.0)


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


def parse(path: str, errs: list[str]) -> dict[str, tuple[str, list[str], list[str]]]:
    subs: dict[str, tuple[str, list[str], list[str]]] = {}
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
            if s.startswith("+"):
                if not lines:
                    errs.append("continuation line without a preceding line")
                    continue
                lines[-1] += " " + s[1:].strip()
            else:
                lines.append(s)
    for ln in lines:
        low = ln.lower()
        if re.search(r"[;$\\{}'\"`]", ln):
            errs.append(f"characters ; $ \\ {{ }} ` and quotes are not allowed: {ln[:70]}")
            continue
        if low.startswith(".subckt"):
            f = ln.split()
            if cur is not None:
                errs.append(f"nested .subckt: {ln[:70]}")
            if len(f) < 2 or any("=" in t for t in f[1:]):
                errs.append(f"malformed .subckt (subcircuit parameters are not allowed): {ln[:70]}")
                cur = None
                continue
            raw_name = f[1]
            name = raw_name.lower()
            if name in subs:
                errs.append(f"subcircuit {raw_name} defined twice")
            cur = name
            subs[name] = (raw_name, f[2:], [])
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

    subs = parse(path, errs)
    cells = stdcells()
    if not cells:
        errs.append(f"IHP SG13G2 standard-cell library not found at {_stdcell_path()}")
        return
    for low, (raw_name, _, _) in subs.items():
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

    calls: dict[str, list[tuple[str, int]]] = {s: [] for s in subs}
    local_mom_c: dict[str, float] = {s: 0.0 for s in subs}
    local_mos_area: dict[str, float] = {s: 0.0 for s in subs}
    local_mim_area: dict[str, float] = {s: 0.0 for s in subs}

    for s, (sname, _ports, body) in subs.items():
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
                try:
                    c = num(f[3])
                except ValueError:
                    errs.append(f"{sname}: {iname}: value {f[3]} is not a plain number")
                    continue
                if c < METAL_CAP_MIN * (1.0 - 1e-9):
                    errs.append(f"{sname}: {iname}: value {f[3]} below {METAL_CAP_MIN:g} F")
                elif c > METAL_CAP_MAX * (1.0 + 1e-9):
                    errs.append(f"{sname}: {iname}: value {f[3]} above {METAL_CAP_MAX:g} F")
                local_mom_c[s] += max(0.0, c)
                continue

            pos = [t for t in f[1:] if "=" not in t]
            params: dict[str, str] = {}
            for t in f[1:]:
                if "=" in t:
                    k, v = t.split("=", 1)
                    kl = k.lower()
                    if kl in params:
                        errs.append(f"{sname}: {iname}: duplicate parameter '{kl}'")
                    params[kl] = v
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
                parsed_num: dict[str, float] = {}
                for k, v in params.items():
                    if k not in RANGES[kind]:
                        errs.append(f"{sname}: {iname}: parameter {k} not allowed for {target}")
                        continue
                    try:
                        x = num(v)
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
                        if "l" in parsed_num:
                            m_val = max(1.0, parsed_num.get("m", 1.0))
                            local_mos_area[s] += max(0.0, w_val) * max(0.0, parsed_num["l"]) * m_val
                if kind == "cap":
                    if "w" not in params or "l" not in params:
                        errs.append(f"{sname}: {iname}: w and l are required")
                    elif "w" in parsed_num and "l" in parsed_num:
                        m_val = max(1.0, parsed_num.get("m", 1.0))
                        local_mim_area[s] += (
                            max(0.0, parsed_num["w"]) * max(0.0, parsed_num["l"]) * m_val
                        )
                continue

            if tlow in cells:
                if params:
                    errs.append(f"{sname}: {iname}: parameters are not allowed on standard cell {target}")
                if len(nodes) != cells[tlow]:
                    errs.append(f"{sname}: {iname} ({target}) needs {cells[tlow]} terminals")
            elif tlow in subs:
                if params:
                    errs.append(
                        f"{sname}: {iname}: parameters are not allowed on local subcircuit {target}; "
                        "apply m on individual devices instead"
                    )
                calls[s].append((tlow, 1))
                if len(nodes) != len(subs[tlow][1]):
                    errs.append(f"{sname}: {iname} ({target}) needs {len(subs[tlow][1])} terminals")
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

    if not has_cycle and TOP in subs:
        memo_d: dict[str, int] = {}
        memo_c: dict[str, float] = {}
        memo_mos: dict[str, float] = {}
        memo_mim: dict[str, float] = {}

        def depth(s: str) -> int:
            if s not in memo_d:
                children = [callee for callee, _ in calls[s]]
                memo_d[s] = 1 + (max((depth(t) for t in children), default=0))
            return memo_d[s]

        def total_c(s: str) -> float:
            if s not in memo_c:
                memo_c[s] = local_mom_c[s] + sum(mult * total_c(t) for t, mult in calls[s])
            return memo_c[s]

        def total_mos(s: str) -> float:
            if s not in memo_mos:
                memo_mos[s] = local_mos_area[s] + sum(mult * total_mos(t) for t, mult in calls[s])
            return memo_mos[s]

        def total_mim(s: str) -> float:
            if s not in memo_mim:
                memo_mim[s] = local_mim_area[s] + sum(mult * total_mim(t) for t, mult in calls[s])
            return memo_mim[s]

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
import math
from pathlib import Path as _LaPath

AREA_MAX_UM2 = 2000.0
_LAYOUT_PDK = 'ihp'
_LAYOUT_TOPS = [('sar_adc', 1.0)]
_LAYOUT_IS_VACASK = False

_LA_SCALE = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18, "mil": 25.4e-6}
_LA_VACASK_SCALE = {"T": 1e12, "t": 1e12, "G": 1e9, "g": 1e9, "MEG": 1e6, "meg": 1e6, "M": 1e6, "K": 1e3, "k": 1e3, "m": 1e-3, "U": 1e-6, "u": 1e-6, "N": 1e-9, "n": 1e-9, "P": 1e-12, "p": 1e-12, "F": 1e-15, "f": 1e-15, "A": 1e-18, "a": 1e-18, "mil": 25.4e-6}
_LA_NUM_RE = __import__("re").compile(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)(meg|mil|[tgkmunpfa])?(?:[a-z_]*)$", __import__("re").IGNORECASE)
_LA_T08_IND = {"ind_sym_1n0": 65000.0, "ind_sym_1n5": 124000.0, "ind_sym_2n0": 130000.0, "ind_sym_2n5": 67000.0, "ind_sym_3n0": 127000.0, "ind_sym_3n5": 186000.0, "ind_sym_4n0": 95000.0, "ind_sym_4n5": 128000.0, "ind_sym_5n5": 130000.0, "ind_sym_6n5": 194000.0, "ind_sym_8n0": 168000.0}
_LA_IHP_STDCELL = {"sg13g2_a21o_1": 12.81, "sg13g2_a21o_2": 16.9, "sg13g2_a21oi_1": 10.55, "sg13g2_a21oi_2": 21.09, "sg13g2_a221oi_1": 17.58, "sg13g2_a22oi_1": 14.06, "sg13g2_and2_1": 9.11, "sg13g2_and2_2": 12.63, "sg13g2_and3_1": 11.91, "sg13g2_and3_2": 15.42, "sg13g2_and4_1": 14.7, "sg13g2_and4_2": 18.22, "sg13g2_antennanp": 5.44, "sg13g2_buf_1": 6.14, "sg13g2_buf_16": 77.34, "sg13g2_buf_2": 10.13, "sg13g2_buf_4": 18.64, "sg13g2_buf_8": 38.67, "sg13g2_decap_4": 6.39, "sg13g2_decap_8": 12.78, "sg13g2_dfrbp_1": 40.03, "sg13g2_dfrbp_2": 46.65, "sg13g2_dfrbpq_1": 36.51, "sg13g2_dfrbpq_2": 39.61, "sg13g2_dlhq_1": 25.38, "sg13g2_dlhr_1": 34.66, "sg13g2_dlhrq_1": 28.07, "sg13g2_dllr_1": 34.66, "sg13g2_dllrq_1": 28.07, "sg13g2_dlygate4sd1_1": 10.47, "sg13g2_dlygate4sd2_1": 11.32, "sg13g2_dlygate4sd3_1": 13.62, "sg13g2_ebufn_2": 20.26, "sg13g2_ebufn_4": 35.15, "sg13g2_ebufn_8": 66.79, "sg13g2_einvn_2": 16.07, "sg13g2_einvn_4": 31.64, "sg13g2_einvn_8": 59.76, "sg13g2_fill_1": 1.81, "sg13g2_fill_2": 3.63, "sg13g2_fill_4": 7.26, "sg13g2_fill_8": 14.52, "sg13g2_inv_1": 3.52, "sg13g2_inv_16": 56.25, "sg13g2_inv_2": 7.03, "sg13g2_inv_4": 14.06, "sg13g2_inv_8": 28.12, "sg13g2_lgcp_1": 27.97, "sg13g2_mux2_1": 19.3, "sg13g2_mux2_2": 22.81, "sg13g2_mux4_1": 40.71, "sg13g2_nand2_1": 7.03, "sg13g2_nand2_2": 13.91, "sg13g2_nand2b_1": 9.66, "sg13g2_nand2b_2": 16.54, "sg13g2_nand3_1": 10.55, "sg13g2_nand3b_1": 13.17, "sg13g2_nand4_1": 14.06, "sg13g2_nor2_1": 7.03, "sg13g2_nor2_2": 14.06, "sg13g2_nor2b_1": 9.66, "sg13g2_nor2b_2": 17.01, "sg13g2_nor3_1": 10.72, "sg13g2_nor3_2": 21.09, "sg13g2_nor4_1": 14.06, "sg13g2_nor4_2": 28.12, "sg13g2_o21ai_1": 10.88, "sg13g2_or2_1": 8.77, "sg13g2_or2_2": 12.29, "sg13g2_or3_1": 12.3, "sg13g2_or3_2": 15.82, "sg13g2_or4_1": 15.23, "sg13g2_or4_2": 18.75, "sg13g2_sdfbbp_1": 60.06, "sg13g2_sdfrbp_1": 58.91, "sg13g2_sdfrbp_2": 65.94, "sg13g2_sdfrbpq_1": 52.3, "sg13g2_sdfrbpq_2": 55.81, "sg13g2_sighold": 3.58, "sg13g2_slgcp_1": 29.65, "sg13g2_tiehi": 5.5, "sg13g2_tielo": 4.93, "sg13g2_xnor2_1": 16.14, "sg13g2_xor2_1": 16.41}
_LA_CAP_UM2_PER_PF = {"gf180": 500.0, "sky130": 500.0, "ihp": 500.0}
_LA_RES_UM2_PER_KOHM = {"gf180": 0.25, "sky130": 0.25, "ihp": 0.25}


def _la_split_tokens(ln):
    raw_toks, buf, bdepth, quote = [], [], 0, None
    for ch in ln:
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in ("'", '"') and bdepth == 0:
            quote = ch
            buf.append(ch)
        elif ch == "{":
            bdepth += 1
            buf.append(ch)
        elif ch == "}":
            if bdepth > 0:
                bdepth -= 1
            buf.append(ch)
        elif ch.isspace() and bdepth == 0:
            if buf:
                raw_toks.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if buf:
        raw_toks.append("".join(buf))
    out, i = [], 0
    while i < len(raw_toks):
        t = raw_toks[i]
        if t == "=" and out and i + 1 < len(raw_toks):
            out[-1] = out[-1] + "=" + raw_toks[i + 1]
            i += 2
        elif t.endswith("=") and i + 1 < len(raw_toks):
            out.append(t + raw_toks[i + 1])
            i += 2
        elif t.startswith("=") and out:
            out[-1] = out[-1] + t
            i += 1
        else:
            out.append(t)
            i += 1
    return out


def _la_parse_num(raw, is_vacask=False):
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip().strip("{}").strip("'\"")
    if not s:
        return None
    m = _LA_NUM_RE.match(s)
    if m:
        suf = m.group(2) or ""
        scale = _LA_VACASK_SCALE.get(suf, 1.0) if is_vacask else _LA_SCALE.get(suf.lower(), 1.0)
        return float(m.group(1)) * scale
    _re = __import__("re")
    def _repl(mm):
        suf = mm.group(2) or ""
        scale = _LA_VACASK_SCALE.get(suf, 1.0) if is_vacask else _LA_SCALE.get(suf.lower(), 1.0)
        return repr(float(mm.group(1)) * scale)
    expr = _re.sub(r"(\d+(?:\.\d*)?|\.\d+)(meg|mil|[tgkmunpfa])(?![a-z0-9_])", _repl, s, flags=_re.IGNORECASE)
    if _re.fullmatch(r"[\d\s.+\-*/()eE]+", expr):
        try:
            return float(eval(expr, {"__builtins__": {}}, {}))
        except Exception:
            pass
    return None


def _la_resolve(val_str, env, is_vacask=False):
    if val_str is None:
        return None
    if isinstance(val_str, (int, float)):
        return float(val_str)
    s = str(val_str).strip().strip("{}").strip("'\"")
    if env:
        _re = __import__("re")
        items = sorted(env.items(), key=lambda kv: -len(kv[0]))
        for _ in range(8):
            prev = s
            for k, v in items:
                rep = repr(v) if isinstance(v, (int, float)) else str(v).strip().strip("{}").strip("'\"")
                s = _re.sub(rf"(?<![0-9a-zA-Z_.]){_re.escape(k)}(?![0-9a-zA-Z_])", f"({rep})", s, flags=_re.IGNORECASE)
            if s == prev:
                break
    return _la_parse_num(s, is_vacask=is_vacask)


def _la_parse_spice(text):
    _re = __import__("re")
    lines = []
    for raw in text.splitlines():
        body = raw.split(";", 1)[0]
        body = _re.split(r"(?:^|(?<=[ \t]))\$", body, maxsplit=1)[0]
        s = body.strip()
        if not s or s.startswith("*"):
            continue
        if s.startswith("+") and lines:
            lines[-1] += " " + s[1:].strip()
        else:
            lines.append(s)
    global_params, subckts, cur = {}, {}, None
    for ln in lines:
        low = ln.lower()
        if _re.match(r"^\.param(?:s)?(?:\s|$)", low):
            toks = _la_split_tokens(ln)
            target = cur["params"] if cur is not None else global_params
            for tok in toks[1:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    if k:
                        target[k.lower()] = v
        elif _re.match(r"^\.subckt(?:\s|$)", low):
            toks = _la_split_tokens(ln)
            if len(toks) < 2:
                continue
            name = toks[1].lower()
            defaults = {}
            for tok in toks[2:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    if k:
                        defaults[k.lower()] = v
            cur = {"name": name, "global_params": global_params, "defaults": defaults, "params": {}, "lines": []}
            subckts[name] = cur
        elif _re.match(r"^\.ends(?:\s|$)", low):
            cur = None
        elif cur is not None and not low.startswith("."):
            cur["lines"].append(ln)
    return subckts


def _la_parse_vacask(text):
    _re = __import__("re")
    stripped = _re.sub(
        r"//[^\n]*|/\*.*?\*/",
        lambda m: ("\n" * m.group(0).count("\n")) if "\n" in m.group(0) else " ",
        text,
        flags=_re.S,
    )
    lines, pending = [], ""
    for raw in stripped.splitlines():
        cleaned = raw.rstrip()
        if not pending and not cleaned.strip():
            continue
        if not pending and cleaned.lstrip().startswith("+") and lines:
            part = cleaned.lstrip()[1:].strip()
            if part:
                lines[-1] += " " + part
            continue
        if cleaned.endswith("\\"):
            pending += cleaned[:-1] + " "
            continue
        pending += cleaned
        if pending.count("(") > pending.count(")"):
            pending += " "
            continue
        if pending.strip():
            lines.append(pending.strip())
        pending = ""
    if pending.strip():
        lines.append(pending.strip())
    global_params, subckts, cur = {}, {}, None
    for ln in lines:
        low = ln.lower()
        m = _re.match(r"^subckt\s+([A-Za-z_][A-Za-z0-9_]*)", ln, _re.IGNORECASE)
        if m:
            name = m.group(1).lower()
            cur = {"name": name, "global_params": global_params, "defaults": {}, "params": {}, "lines": []}
            subckts[name] = cur
        elif _re.match(r"^ends(?:\s|$)", low):
            cur = None
        elif _re.match(r"^parameters?(?:\s|$)", low):
            toks = _la_split_tokens(ln)
            target = cur["defaults"] if cur is not None else global_params
            for tok in toks[1:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    if k:
                        target[k.lower()] = v
        elif cur is not None:
            cur["lines"].append(ln)
    return subckts


def _la_strip_outer_parens(text):
    s = text.strip()
    if len(s) >= 2 and s[0] == "(" and s[-1] == ")":
        depth, encloses = 0, True
        for idx, ch in enumerate(s):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and idx < len(s) - 1:
                    encloses = False
                    break
        if encloses and depth == 0:
            return s[1:-1].strip()
    return s


def _la_device_area(pdk, kind, mod, kv, pos, env, is_vacask=False):
    _math = __import__("math")
    _re = __import__("re")
    m_val = _la_resolve(kv.get("m"), env, is_vacask)
    mult_val = _la_resolve(kv.get("mult"), env, is_vacask)
    mf_val = _la_resolve(kv.get("mf"), env, is_vacask)
    vm_val = _la_resolve(kv.get("vm"), env, is_vacask)
    s_val = _la_resolve(kv.get("s"), env, is_vacask)
    par_val = _la_resolve(kv.get("par"), env, is_vacask)
    mf_val = 1.0 if mf_val is None else mf_val
    vm_val = 1.0 if vm_val is None else vm_val
    s_val = 1.0 if s_val is None else s_val
    par_val = 1.0 if par_val is None else par_val
    if m_val is not None and mult_val is not None:
        copies = m_val if (_math.isfinite(m_val) and _math.isfinite(mult_val) and abs(m_val - mult_val) < 1e-9) else m_val * mult_val
    elif m_val is not None:
        copies = m_val
    elif mult_val is not None:
        copies = mult_val
    else:
        copies = 1.0
    copies *= mf_val * vm_val * s_val * par_val
    ml = mod.lower()
    if ml in _LA_T08_IND:
        return _LA_T08_IND[ml] * copies
    if kind == "prim_l" or ml.startswith("ind_"):
        l_h = _la_resolve(kv.get("l"), env, is_vacask)
        if l_h is None and pos:
            l_h = _la_resolve(pos[-1], env, is_vacask)
        l_nh = max(0.0, (l_h or 0.0) * 1e9)
        return 0.0 if l_nh <= 0.0 else max(2000.0, 12000.0 * (l_nh ** 0.7)) * copies
    if kind == "prim_c" or ml == "gf180_default_mod_c":
        c_val = _la_resolve(kv.get("c"), env, is_vacask)
        if c_val is None and pos:
            c_val = _la_resolve(pos[-1], env, is_vacask)
        c_pf = max(0.0, (c_val or 0.0) * 1e12)
        return 2.0 * c_pf * _LA_CAP_UM2_PER_PF[pdk] * copies
    if kind == "prim_r" or ml == "gf180_default_mod_r":
        r_val = _la_resolve(kv.get("r"), env, is_vacask)
        if r_val is None and pos:
            r_val = _la_resolve(pos[-1], env, is_vacask)
        r_kohm = max(0.0, (r_val or 0.0) / 1e3)
        return 2.0 * r_kohm * _LA_RES_UM2_PER_KOHM[pdk] * copies
    if pdk == "sky130" or ml.startswith("sky130_fd_pr__"):
        w = _la_resolve(kv.get("w"), env, is_vacask)
        l = _la_resolve(kv.get("l"), env, is_vacask)
        if "fet_" in ml:
            return 3.0 * max(0.0, w or 0.0) * (max(0.0, l or 0.0) + 0.5) * copies
        if "cap_mim" in ml:
            w_um = max(0.0, w if w is not None else 2.0)
            l_um = max(0.0, l if l is not None else 2.0)
            return 2.0 * w_um * l_um * copies
        if "cap_var" in ml:
            w_um = max(0.0, w if w is not None else 1.0)
            l_um = max(0.0, l if l is not None else 0.18)
            return 2.0 * w_um * l_um * copies
        m_vpp = _re.search(r"cap_vpp_(\d+)p(\d+)x(\d+)p(\d+)", ml)
        if m_vpp:
            vw = float(f"{m_vpp.group(1)}.{m_vpp.group(2)}")
            vl = float(f"{m_vpp.group(3)}.{m_vpp.group(4)}")
            return 2.0 * vw * vl * copies
        if "res_" in ml:
            m_fw = _re.search(r"res_x?high_po_(\d+)p(\d+)", ml)
            w_um = float(f"{m_fw.group(1)}.{m_fw.group(2)}") if m_fw else max(0.0, w if w is not None else 0.35)
            l_um = max(0.0, l or 0.0)
            return 2.0 * w_um * l_um * copies
        m_bjt = _re.search(r"w(\d+)p(\d+)l(\d+)p(\d+)", ml)
        if m_bjt:
            vw = float(f"{m_bjt.group(1)}.{m_bjt.group(2)}")
            vl = float(f"{m_bjt.group(3)}.{m_bjt.group(4)}")
            return 3.0 * (vw + 4.0) * (vl + 4.0) * copies
        return 0.0
    if pdk == "gf180":
        if "fet" in ml:
            w_um = max(0.0, (_la_resolve(kv.get("w"), env, is_vacask) or 0.0) * 1e6)
            l_um = max(0.0, (_la_resolve(kv.get("l"), env, is_vacask) or 0.0) * 1e6)
            return 3.0 * w_um * (l_um + 0.5) * copies
        if "cap_mim" in ml or "cap_nmos" in ml or "cap_pmos" in ml:
            w_um = max(0.0, (_la_resolve(kv.get("c_width") or kv.get("w"), env, is_vacask) or 0.0) * 1e6)
            l_um = max(0.0, (_la_resolve(kv.get("c_length") or kv.get("l"), env, is_vacask) or 0.0) * 1e6)
            return 2.0 * w_um * l_um * copies
        if "polyf" in ml or "plus_" in ml or ml in ("rm1", "rm2", "rm3", "rm4", "tm6k", "tm9k", "tm11k", "tm30k", "nwell"):
            w_um = max(0.0, (_la_resolve(kv.get("r_width") or kv.get("w"), env, is_vacask) or 0.0) * 1e6)
            l_um = max(0.0, (_la_resolve(kv.get("r_length") or kv.get("l"), env, is_vacask) or 0.0) * 1e6)
            return 2.0 * w_um * l_um * copies
        m_bjt = _re.search(r"(?:pnp|npn)_(\d+)p(\d+)x(\d+)p(\d+)", ml)
        if m_bjt:
            vw = float(f"{m_bjt.group(1)}.{m_bjt.group(2)}")
            vl = float(f"{m_bjt.group(3)}.{m_bjt.group(4)}")
            return 3.0 * (vw + 4.0) * (vl + 4.0) * copies
        return 0.0
    if pdk == "ihp":
        if "nmos" in ml or "pmos" in ml:
            w_um = max(0.0, (_la_resolve(kv.get("w"), env, is_vacask) or 0.0) * 1e6)
            l_um = max(0.0, (_la_resolve(kv.get("l"), env, is_vacask) or 0.0) * 1e6)
            return 3.0 * w_um * (l_um + 0.5) * copies
        if "cap_cmim" in ml or "cap_rfcmim" in ml:
            w_um = max(0.0, (_la_resolve(kv.get("w"), env, is_vacask) or 0.0) * 1e6)
            l_um = max(0.0, (_la_resolve(kv.get("l"), env, is_vacask) or 0.0) * 1e6)
            return 2.0 * w_um * l_um * copies
        if "svaricap" in ml:
            w_um = max(0.0, (_la_resolve(kv.get("w"), env, is_vacask) or 0.0) * 1e6)
            l_um = max(0.0, (_la_resolve(kv.get("l"), env, is_vacask) or 0.0) * 1e6)
            nx = _la_resolve(kv.get("nx"), env, is_vacask) or 1.0
            return 2.0 * w_um * l_um * nx * copies
        if ml.startswith(("rhigh", "rppd", "rsil")):
            w_um = max(0.0, (_la_resolve(kv.get("w"), env, is_vacask) or 0.0) * 1e6)
            l_um = max(0.0, (_la_resolve(kv.get("l"), env, is_vacask) or 0.0) * 1e6)
            b_val = _la_resolve(kv.get("b"), env, is_vacask) or 0.0
            return 2.0 * w_um * l_um * (b_val + 1.0) * copies
        if ml.startswith(("npn13g2", "pnp")):
            nx = _la_resolve(kv.get("nx"), env, is_vacask) or 1.0
            return (60.0 + 30.0 * nx) * copies
        if ml in _LA_IHP_STDCELL:
            return _LA_IHP_STDCELL[ml] * copies
        if ml.startswith("sg13g2_") and not ml.startswith(
            ("sg13g2_default_mod_", "sg13g2_mos", "sg13g2_esd", "sg13g2_bondpad", "sg13g2_svaricap")
        ):
            return 15.0 * copies
        return 0.0
    return 0.0


def _la_eval_subckt(pdk, subckts, is_vacask, name, mult, env, depth=0):
    if depth > 40 or name not in subckts:
        return 0.0
    _re = __import__("re")
    sub = subckts[name]
    cur_env = dict(sub.get("global_params") or {})
    cur_env.update(sub.get("defaults") or {})
    if env:
        cur_env.update(env)
    cur_env.update(sub.get("params") or {})
    total = 0.0
    for ln in sub["lines"]:
        if not is_vacask:
            toks = _la_split_tokens(ln)
            if len(toks) < 3:
                continue
            inst = toks[0]
            pos = []
            kv = {}
            for tok in toks[1:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    kv[k.lower()] = v
                elif tok.lower() != "params:":
                    pos.append(tok)
            lead = inst[0].lower()
            if lead in ("r", "c", "l"):
                mod_cand = pos[-1].lower() if len(pos) >= 3 else ""
                is_pdk_rcl = bool(
                    mod_cand
                    and _la_resolve(pos[-1], cur_env, False) is None
                    and (
                        mod_cand in subckts
                        or mod_cand.startswith(("sky130_fd_pr__", "sg13_", "sg13g2_", "gf180", "ind_"))
                        or mod_cand in (
                            "rm1", "rm2", "rm3", "rm4", "tm6k", "tm9k", "tm11k", "tm30k", "nwell",
                            "rhigh", "rppd", "rsil", "cap_cmim", "cap_rfcmim",
                        )
                        or "polyf" in mod_cand
                        or "plus_" in mod_cand
                    )
                )
                if is_pdk_rcl and mod_cand in subckts:
                    cm = _la_resolve(kv.get("m"), cur_env, False)
                    cmult = _la_resolve(kv.get("mult"), cur_env, False)
                    c_copies = cm if cm is not None else (cmult if cmult is not None else 1.0)
                    child_env = {k: (_la_resolve(v, cur_env, False) if _la_resolve(v, cur_env, False) is not None else v) for k, v in kv.items() if k not in ("m", "mult")}
                    total += _la_eval_subckt(pdk, subckts, False, mod_cand, mult * c_copies, child_env, depth + 1)
                elif is_pdk_rcl:
                    total += _la_device_area(pdk, "pdk", mod_cand, kv, pos, cur_env, False) * mult
                else:
                    total += _la_device_area(pdk, f"prim_{lead}", lead, kv, pos, cur_env, False) * mult
            elif lead in ("x", "m", "q", "d"):
                if not pos:
                    continue
                mod = pos[-1].lower()
                if mod in subckts:
                    cm = _la_resolve(kv.get("m"), cur_env, False)
                    cmult = _la_resolve(kv.get("mult"), cur_env, False)
                    c_copies = cm if cm is not None else (cmult if cmult is not None else 1.0)
                    child_env = {k: (_la_resolve(v, cur_env, False) if _la_resolve(v, cur_env, False) is not None else v) for k, v in kv.items() if k not in ("m", "mult")}
                    total += _la_eval_subckt(pdk, subckts, False, mod, mult * c_copies, child_env, depth + 1)
                else:
                    total += _la_device_area(pdk, "pdk", mod, kv, pos, cur_env, False) * mult
        else:
            m = _re.match(r"^(\S+?)\s*\([^)]*\)\s*([^\s(]+)\s*(.*)$", ln)
            if not m:
                continue
            mod, rest = m.group(2).lower(), _la_strip_outer_parens(m.group(3))
            kv = {}
            for tok in _la_split_tokens(rest):
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    if k:
                        kv[k.lower()] = v
            if mod in subckts:
                cm = _la_resolve(kv.get("m"), cur_env, True)
                c_copies = 1.0 if cm is None else cm
                child_env = {k: (_la_resolve(v, cur_env, True) if _la_resolve(v, cur_env, True) is not None else v) for k, v in kv.items() if k != "m"}
                total += _la_eval_subckt(pdk, subckts, True, mod, mult * c_copies, child_env, depth + 1)
            else:
                total += _la_device_area(pdk, "pdk", mod, kv, [], cur_env, True) * mult
    return total


def compute_layout_area_um2(text, tops=None):
    """Canonical unified layout-planning area estimator (um^2) shared across all 50 v3-final tasks."""
    subckts = _la_parse_vacask(text) if _LAYOUT_IS_VACASK else _la_parse_spice(text)
    use_tops = tops if tops is not None else _LAYOUT_TOPS
    if not use_tops and subckts:
        use_tops = [(list(subckts.keys())[-1], 1.0)]
    return sum(_la_eval_subckt(_LAYOUT_PDK, subckts, _LAYOUT_IS_VACASK, str(nm).lower(), float(mult), None) for nm, mult in use_tops)

AREA_HARD_ABORT_MULT = 10.0


def evaluate_layout_area_policy(area_um2: float, area_max_um2: float | None = None):
    """Apply strict vs soft layout-area policy and record area_status.json when configured.

    Returns (allow_continue, within_limit, error_message).
    """
    import json as _la_json
    import os as _la_os
    import sys as _la_sys

    limit = float(AREA_MAX_UM2 if area_max_um2 is None else area_max_um2)
    hard_cap = AREA_HARD_ABORT_MULT * limit
    finite = (
        isinstance(area_um2, (int, float))
        and not isinstance(area_um2, bool)
        and math.isfinite(area_um2)
    )
    val = float(area_um2) if finite else float("nan")
    pos = finite and val > 0.0
    within_limit = pos and val <= limit * (1.0 + 1e-9)
    runaway = (not finite) or (val > hard_cap * (1.0 + 1e-9))
    area_score = min(1.0, limit / val) if (pos and not runaway) else 0.0
    status_path = _la_os.environ.get("ADB_AREA_STATUS_JSON", "").strip()
    soft_enabled = _la_os.environ.get("ADB_SOFT_AREA", "").strip() == "1"
    if not status_path and soft_enabled and _la_os.path.isdir("/logs/verifier"):
        status_path = "/logs/verifier/area_status.json"
    if status_path:
        payload = {
            "area_um2": round(val, 4) if finite else None,
            "area_max_um2": limit,
            "passed": bool(within_limit),
            "area_score": round(float(area_score), 6),
            "runaway": bool(runaway),
        }
        try:
            sp = _LaPath(status_path)
            sp.parent.mkdir(parents=True, exist_ok=True)
            tmp = sp.with_name(sp.name + f".tmp.{_la_os.getpid()}")
            tmp.write_text(_la_json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            _la_os.replace(tmp, sp)
        except Exception:
            try:
                _LaPath(status_path).write_text(_la_json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            except Exception:
                pass
    if within_limit:
        return (True, True, None)
    if not finite:
        return (False, False, f"estimated layout area is non-finite ({area_um2!r})")
    if val <= 0.0:
        return (False, False, f"estimated layout area {val:.1f} um^2 must be positive")
    if runaway:
        return (
            False,
            False,
            f"estimated layout area {val:.1f} um^2 exceeds the {hard_cap:g} um^2 "
            f"({AREA_HARD_ABORT_MULT:g}x hard abort cap over {limit:g} um^2)",
        )
    if soft_enabled:
        print(
            f"[SOFT-AREA] estimated layout area {val:.1f} um^2 exceeds {limit:g} um^2 "
            f"(<= {hard_cap:g} um^2 hard cap; area_score={area_score:.4f}); "
            "continuing to functional verification",
            file=_la_sys.stderr,
        )
        return (True, False, None)
    return (
        False,
        False,
        f"estimated layout area {val:.1f} um^2 exceeds {limit:g} um^2",
    )

# --- End unified layout-planning area model ---


if __name__ == "__main__":
    main()
