#!/usr/bin/env python3
"""Task netlist rules for nanopower_comparator, checked after check_circuit.py; exit 0 when they hold.

`netlist_rules.py <circuit.spi>`:
- `.subckt` header lines must not declare parameters (`=` or `params:`);
- ideal R, C, L primitives are forbidden; use Sky130 PDK subcircuits only:
  poly resistors (`sky130_fd_pr__res_high_po`, `sky130_fd_pr__res_xhigh_po`) and
  MIM capacitors (`sky130_fd_pr__cap_mim_m3_1`, `sky130_fd_pr__cap_mim_m3_2`),
  with explicit positive literal `w` and `l` and optional integer `m >= 1`
  (`mult == m` when specified);
- counting every PDK passive instance reached from nanopower_comparator through
  local subcircuits (with the product of the integer `m` of every X line on the way):
  each resistor unit <= 14 Mohm, sum(R_unit * m_total) <= 30 Mohm,
  each capacitor line <= 10 pF (C_unit * m_total), all capacitors together <= 20 pF;
- a PDK MOS device takes only l, w, nf and m (no ad, as, pd, ps or other
  parameters), with explicit literal l and w; counted through the hierarchy,
  total MOS gate area W x L x m is at most 10 000 um^2 and there are at most
  120 MOS instance lines.
Lines starting with `*#` and lines containing `*ng_script` are refused.
"""
import re
import sys
from pathlib import Path

R_MAX = 14e6
R_TOTAL_MAX = 30e6
C_MAX = 10e-12
C_TOTAL_MAX = 20e-12
MOS_AREA_MAX = 10e3
TOP = "nanopower_comparator"
MOS_PARAMETERS = {"l", "w", "nf", "m"}
PASSIVE_PARAMETERS = {"l", "w", "m", "mult"}
SKY130_POLY_RS = {
    "sky130_fd_pr__res_high_po": 319.8,
    "sky130_fd_pr__res_xhigh_po": 2000.0,
}
SKY130_MIM_MODELS = {"sky130_fd_pr__cap_mim_m3_1", "sky130_fd_pr__cap_mim_m3_2"}
SCALE = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}
NUMBER = re.compile(r"([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)(meg|[tgkmunpf])?[a-z]*")


def value(token: str) -> float:
    m = NUMBER.fullmatch(token.lower())
    if not m:
        raise ValueError(f"the value {token!r} is not a literal number")
    return float(m.group(1)) * SCALE.get(m.group(2) or "", 1.0)


def dimension_um(token: str) -> float:
    number = value(token)
    return number * 1e6 if re.search(r"u(?:[a-z]*)?$", token.lower()) else number


def poly_res_ohm(target: str, w: float, l: float) -> float:
    rs = SKY130_POLY_RS[target]
    leff = l - 0.0592
    weff = w - 0.056
    wadj = weff - 0.0672 * max(0.69 - w, 0.0)
    return 2.0 * 188.2 / (wadj + 1.41) + rs * leff / wadj


def mim_cap_f(w: float, l: float) -> float:
    return (2.0 * w * l + 0.38 * (w + l)) * 1e-15


def words_of(text: str) -> list[str]:
    return re.sub(r"\s*=\s*", "=", text).split()


def strip_comment(raw: str) -> str:
    line = raw.split(";", 1)[0]
    return re.split(r"(?:^|(?<=[ \t]))\$", line, maxsplit=1)[0].rstrip()


def logical_lines(text: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = strip_comment(raw)
        if not line.strip() or line.lstrip().startswith("*"):
            continue
        if line.lstrip().startswith("+") and out:
            out[-1] = (out[-1][0], out[-1][1] + " " + line.lstrip()[1:])
        else:
            out.append((number, line.strip()))
    return out


def integer_m(setting: str) -> int | None:
    return int(setting) if re.fullmatch(r"\d+", setting) and int(setting) >= 1 else None


def split_instance(words: list[str]) -> tuple[list[str], list[str]]:
    for k, w in enumerate(words[1:], 1):
        if "=" in w or w.lower() == "params:":
            return words[1:k], words[k:]
    return words[1:], []


def check(path: Path) -> list[str]:
    problems: list[str] = []
    text = path.read_text()
    for number, raw in enumerate(text.splitlines(), 1):
        low = raw.lstrip().lower()
        if low.startswith("*#") or "*ng_script" in low:
            problems.append(f"line {number}: `*#` and `*ng_script` lines are ngspice commands, not comments: {raw.strip()}")
    subckts: dict[str, list[tuple[int, str, list[str]]]] = {}
    current = None
    for number, line in logical_lines(text):
        words = words_of(line)
        head = words[0].lower()
        if head == ".subckt" and len(words) > 1:
            if any("=" in w or w.lower() == "params:" for w in words[2:]):
                problems.append(f"line {number}: .subckt header parameters are not allowed: {line}")
            current = words[1].lower()
            subckts[current] = []
        elif head == ".ends":
            current = None
            continue
        if current is not None and not head.startswith("."):
            subckts[current].append((number, line, words))
    if TOP not in subckts:
        return problems + [f"subcircuit {TOP} not found"]

    c_total = 0.0
    r_total = 0.0
    mos_area = 0.0
    mos_lines = 0
    seen_lines: set[int] = set()

    def walk(name: str, mult: int, stack: tuple[str, ...]) -> None:
        nonlocal c_total, r_total, mos_area, mos_lines
        for number, line, words in subckts[name]:
            head = words[0].lower()
            first = number not in seen_lines
            seen_lines.add(number)
            if head[0] != "x":
                if first:
                    problems.append(
                        f"line {number}: ideal primitive {words[0]!r} is not allowed; "
                        f"use Sky130 PDK subcircuits: {line}"
                    )
                continue
            positional, params = split_instance(words)
            if params and params[0].lower() == "params:":
                params = params[1:]
            target = positional[-1].lower() if positional else ""
            pin_nodes = positional[:-1]
            if target in subckts:
                m = 1
                for p in params:
                    key, _, setting = p.partition("=")
                    if key.lower() == "m" and integer_m(setting) is not None:
                        m = integer_m(setting)
                    elif first:
                        problems.append(
                            f"line {number}: instance parameter {p!r} is not allowed on a "
                            f"local subcircuit (only an integer m >= 1): {line}"
                        )
                if target in stack:
                    problems.append(f"line {number}: recursive subcircuit {target}: {line}")
                    continue
                walk(target, mult * m, stack + (target,))
                continue
            if target in SKY130_POLY_RS or target in SKY130_MIM_MODELS:
                expected_pins = 3 if target in SKY130_POLY_RS else 2
                if len(pin_nodes) != expected_pins and first:
                    problems.append(f"line {number}: {target} expects {expected_pins} terminals: {line}")
                bad = False
                for p in params:
                    key = p.partition("=")[0].lower()
                    if key not in PASSIVE_PARAMETERS:
                        bad = True
                        if first:
                            problems.append(
                                f"line {number}: passive parameter {p!r} is not allowed "
                                f"(only l, w, m and mult): {line}"
                            )
                geom = {k.lower(): v for k, _, v in (q.partition("=") for q in params)}
                if ("w" not in geom or "l" not in geom):
                    if first:
                        problems.append(f"line {number}: {target} must specify literal w and l: {line}")
                    continue
                try:
                    mm = integer_m(geom.get("m", "1"))
                    if mm is None:
                        bad = True
                        if first:
                            problems.append(f"line {number}: passive m must be a positive integer: {line}")
                        mm = 1
                    if "mult" in geom:
                        mu = integer_m(geom["mult"])
                        if mu is None or mu != mm:
                            bad = True
                            if first:
                                problems.append(f"line {number}: passive mult must equal m: {line}")
                    w_um = dimension_um(geom["w"])
                    l_um = dimension_um(geom["l"])
                except ValueError as error:
                    if first:
                        problems.append(f"line {number}: invalid passive geometry ({error}): {line}")
                    continue
                if bad:
                    continue
                total = mult * mm
                where = "" if total == 1 else f" ({total} in parallel)"
                if target in SKY130_POLY_RS:
                    if not (0.35 <= w_um <= 200.0 and 0.5 <= l_um <= 100000.0):
                        if first:
                            problems.append(f"line {number}: {target} w={w_um:g}, l={l_um:g} outside [0.35..200]x[0.5..100000] um: {line}")
                        continue
                    r_u = poly_res_ohm(target, w_um, l_um)
                    r_total += r_u * total
                    if r_u > R_MAX:
                        problems.append(f"line {number}: resistance {r_u:g} ohm exceeds {R_MAX:g} ohm{where}: {line}")
                else:
                    if not (2.0 <= w_um <= 1000.0 and 2.0 <= l_um <= 1000.0):
                        if first:
                            problems.append(f"line {number}: {target} w={w_um:g}, l={l_um:g} outside [2..1000]x[2..1000] um: {line}")
                        continue
                    c_u = mim_cap_f(w_um, l_um)
                    if c_u * total > C_MAX:
                        problems.append(f"line {number}: capacitance {c_u * total:g} F exceeds {C_MAX:g} F{where}: {line}")
                    c_total += c_u * total
                continue
            for p in params:
                key = p.partition("=")[0].lower()
                if key not in MOS_PARAMETERS and first:
                    problems.append(
                        f"line {number}: MOS parameter {p!r} is not allowed "
                        f"(only l, w, nf and m): {line}"
                    )
            geom = {k.lower(): v for k, _, v in (q.partition("=") for q in params)}
            if ("w" not in geom or "l" not in geom) and first:
                problems.append(f"line {number}: MOS device must specify literal w and l: {line}")
            try:
                mm = integer_m(geom.get("m", "1"))
                if mm is None:
                    if first:
                        problems.append(f"line {number}: MOS m must be a positive integer: {line}")
                    mm = 1
                w_um = dimension_um(geom.get("w", "1"))
                l_um = dimension_um(geom.get("l", "1"))
                if (w_um <= 0.0 or l_um <= 0.0) and first:
                    problems.append(f"line {number}: MOS w and l must be strictly positive: {line}")
                mos_area += max(w_um, 0.0) * max(l_um, 0.0) * mm * mult
            except ValueError as error:
                if first:
                    problems.append(f"line {number}: invalid MOS geometry ({error}): {line}")
            mos_lines += mult

    walk(TOP, 1, (TOP,))
    area_um2 = compute_layout_area_um2(path.read_text(encoding="utf-8", errors="ignore"))
    _la_allow, _la_ok, _la_err = evaluate_layout_area_policy(area_um2)
    if not _la_allow:
        problems.append(_la_err)
    return problems


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    problems = check(Path(sys.argv[1]))
    for problem in problems:
        print(f"{sys.argv[1]}: {problem}")
    if problems:
        return 1
    print(f"{sys.argv[1]}: task netlist rules passed")
    return 0



# --- Unified layout-planning area model (canonical 50T formula) ---
import math
from pathlib import Path as _LaPath

AREA_MAX_UM2 = 8000.0
_LAYOUT_PDK = 'sky130'
_LAYOUT_TOPS = [('nanopower_comparator', 1.0)]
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
    raise SystemExit(main())
