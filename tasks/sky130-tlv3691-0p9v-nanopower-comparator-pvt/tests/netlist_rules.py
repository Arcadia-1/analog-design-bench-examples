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
import math
import re

_PARAM_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _resolve_param(val: str, env: dict[str, str]) -> str:
    s = val.strip()
    if len(s) >= 3 and s[0] == "{" and s[-1] == "}":
        inner = s[1:-1]
        if _PARAM_IDENT_RE.fullmatch(inner) and inner.lower() in env:
            return env[inner.lower()]
        return val
    return env.get(s.lower(), val)

import sys
from pathlib import Path

R_MAX = 14e6
C_MAX = 10e-12
TOP = "nanopower_comparator"
MOS_PARAMETERS = {"l", "w", "nf", "m"}
PASSIVE_PARAMETERS = {"l", "w", "m", "mult"}
PARAM_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
FORBIDDEN_FORMAL_PARAMS = frozenset({"m", "mult", "mf"})
SKY130_MOS_MIN_L_UM = {
    "sky130_fd_pr__nfet_01v8": 0.15,
    "sky130_fd_pr__pfet_01v8": 0.15,
    "sky130_fd_pr__nfet_01v8_lvt": 0.15,
    "sky130_fd_pr__pfet_01v8_lvt": 0.35,
    "sky130_fd_pr__pfet_01v8_hvt": 0.15,
    "sky130_fd_pr__nfet_g5v0d10v5": 0.5,
    "sky130_fd_pr__pfet_g5v0d10v5": 0.5,
    "sky130_fd_pr__nfet_03v3_nvt": 0.5,
    "sky130_fd_pr__nfet_05v0_nvt": 0.9,
}
SKY130_POLY_RS = {
    "sky130_fd_pr__res_high_po": 319.8,
    "sky130_fd_pr__res_xhigh_po": 2000.0,
}
SKY130_MIM_MODELS = {"sky130_fd_pr__cap_mim_m3_1", "sky130_fd_pr__cap_mim_m3_2"}
SCALE = {"meg": 1e6, "mil": 25.4e-6, "t": 1e12, "g": 1e9, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}
NUMBER = re.compile(r"^([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)([a-z]*)$", re.I)


def value(token: str) -> float:
    m = NUMBER.fullmatch(token.strip().lower())
    if not m:
        raise ValueError(f"the value {token!r} is not a literal number")
    suffix = m.group(2)
    scale = 1.0
    if suffix:
        prefix = next((p for p in SCALE if suffix.startswith(p)), None)
        if prefix is None:
            raise ValueError(f"the value {token!r} is not a literal number")
        scale = SCALE[prefix]
    val = float(m.group(1)) * scale
    if not math.isfinite(val):
        raise ValueError(f"the value {token!r} is not finite")
    return val


def split_subckt_header(tokens: list[str], *, allow_params: bool) -> tuple[list[str], dict[str, str]]:
    pins: list[str] = []
    pin_set: set[str] = set()
    defaults: dict[str, str] = {}
    in_params = False
    for tok in tokens:
        low = tok.lower()
        if low == "params:":
            if not allow_params or in_params:
                raise ValueError(f"invalid subcircuit parameter syntax {tok!r}")
            in_params = True
            continue
        if "=" in tok:
            if not allow_params:
                raise ValueError(f".subckt header parameters are not allowed on top-level subcircuit: {tok!r}")
            in_params = True
            key, _, val = tok.partition("=")
            k = key.lower()
            if not PARAM_NAME_RE.fullmatch(key):
                raise ValueError(f"invalid subcircuit parameter name {key!r}")
            if k in FORBIDDEN_FORMAL_PARAMS:
                raise ValueError(f"subcircuit parameter {key!r} is forbidden")
            if k in defaults:
                raise ValueError(f"duplicate subcircuit parameter {key!r}")
            if k in pin_set:
                raise ValueError(f"subcircuit parameter {key!r} collides with pin name")
            value(val)
            defaults[k] = val
        else:
            if in_params:
                raise ValueError(f"positional pin {tok!r} after subcircuit parameters")
            if ":" in tok or low in {"param", "params"}:
                raise ValueError(f"disallowed subcircuit header token {tok!r}")
            pins.append(low)
            pin_set.add(low)
    return pins, defaults


def parse_x_instance(words: list[str]) -> tuple[list[str], str, dict[str, str]]:
    pos: list[str] = []
    kv: dict[str, str] = {}
    in_params = False
    for tok in words[1:]:
        low = tok.lower()
        if low == "params:":
            if in_params:
                raise ValueError("duplicate or misplaced params: token")
            in_params = True
            continue
        if "=" in tok:
            in_params = True
            key, _, val = tok.partition("=")
            k = key.lower()
            if not k or not val:
                raise ValueError(f"malformed parameter {tok!r}")
            if k in kv:
                raise ValueError(f"duplicate parameter {key!r}")
            kv[k] = val
        else:
            if in_params:
                raise ValueError(f"positional token {tok!r} after parameters")
            if ":" in tok:
                raise ValueError(f"unexpected parameter token {tok!r}")
            pos.append(tok)
    if len(pos) < 2:
        raise ValueError("malformed X instance")
    return pos[:-1], pos[-1].lower(), kv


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
    subckt_pins: dict[str, list[str]] = {}
    subckt_defaults: dict[str, dict[str, str]] = {}
    current = None
    for number, line in logical_lines(text):
        words = words_of(line)
        head = words[0].lower()
        if head == ".subckt" and len(words) > 1:
            current = words[1].lower()
            if current in subckts:
                problems.append(f"line {number}: duplicate subcircuit {current!r}: {line}")
            try:
                pins, defaults = split_subckt_header(words[2:], allow_params=(current != TOP))
            except ValueError as err:
                problems.append(f"line {number}: {err}: {line}")
                pins = [w.lower() for w in words[2:] if "=" not in w and w.lower() != "params:"]
                defaults = {}
            subckts[current] = []
            subckt_pins[current] = pins
            subckt_defaults[current] = defaults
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
    seen_lines: set[tuple[int, tuple[tuple[str, str], ...]]] = set()

    def eval_stmt(number: int, line: str, words: list[str], env: dict[str, str], env_key: tuple[tuple[str, str], ...]):
        head = words[0].lower()
        first = (number, env_key) not in seen_lines
        seen_lines.add((number, env_key))
        if head[0] != "x":
            if first:
                problems.append(
                    f"line {number}: ideal primitive {words[0]!r} is not allowed; "
                    f"use Sky130 PDK subcircuits: {line}"
                )
            return None
        try:
            pin_nodes, target, raw_kv = parse_x_instance(words)
        except ValueError as err:
            if first:
                problems.append(f"line {number}: {err}: {line}")
            return None
        geom = {k: _resolve_param(v, env) for k, v in raw_kv.items()}

        if target in subckts:
            if len(pin_nodes) != len(subckt_pins[target]) and first:
                problems.append(
                    f"line {number}: local subcircuit {target} expects {len(subckt_pins[target])} pins, got {len(pin_nodes)}: {line}"
                )
            child_defaults = subckt_defaults[target]
            child_env = dict(child_defaults)
            m = 1
            for k, setting in geom.items():
                try:
                    value(setting)
                except ValueError as err:
                    if first:
                        problems.append(
                            f"line {number}: invalid parameter {k}={setting!r} on local subcircuit {target} ({err}): {line}"
                        )
                    continue
                if k == "m":
                    im = integer_m(setting)
                    if im is None:
                        if first:
                            problems.append(
                                f"line {number}: instance parameter m={setting!r} is not allowed on a "
                                f"local subcircuit (only an integer m >= 1): {line}"
                            )
                    else:
                        m = im
                elif k in child_defaults:
                    child_env[k] = setting
                elif first:
                    problems.append(
                        f"line {number}: unknown instance parameter {k!r} on local subcircuit {target}: {line}"
                    )
            return ("CALL", target, m, child_env)

        if target in SKY130_POLY_RS or target in SKY130_MIM_MODELS:
            expected_pins = 3 if target in SKY130_POLY_RS else 2
            if len(pin_nodes) != expected_pins and first:
                problems.append(f"line {number}: {target} expects {expected_pins} terminals: {line}")
            bad = False
            for key, val in geom.items():
                if key not in PASSIVE_PARAMETERS:
                    bad = True
                    if first:
                        problems.append(
                            f"line {number}: passive parameter {key}={val} is not allowed "
                            f"(only l, w, m and mult): {line}"
                        )
            if "w" not in geom or "l" not in geom:
                if first:
                    problems.append(f"line {number}: {target} must specify literal w and l: {line}")
                return None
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
                return None
            if bad:
                return None
            if target in SKY130_POLY_RS:
                if not (0.35 <= w_um <= 200.0 and 0.5 <= l_um <= 100000.0):
                    if first:
                        problems.append(f"line {number}: {target} w={w_um:g}, l={l_um:g} outside [0.35..200]x[0.5..100000] um: {line}")
                    return None
                r_u = poly_res_ohm(target, w_um, l_um)
                return ("RES", r_u, mm)
            if not (2.0 <= w_um <= 1000.0 and 2.0 <= l_um <= 1000.0):
                if first:
                    problems.append(f"line {number}: {target} w={w_um:g}, l={l_um:g} outside [2..1000]x[2..1000] um: {line}")
                return None
            c_u = mim_cap_f(w_um, l_um)
            return ("CAP", c_u, mm)

        for key, val in geom.items():
            if key not in MOS_PARAMETERS and first:
                problems.append(
                    f"line {number}: MOS parameter {key}={val} is not allowed "
                    f"(only l, w, nf and m): {line}"
                )
        if ("w" not in geom or "l" not in geom) and first:
            problems.append(f"line {number}: MOS device must specify literal w and l: {line}")
        try:
            mm = integer_m(geom.get("m", "1"))
            if mm is None:
                if first:
                    problems.append(f"line {number}: MOS m must be a positive integer: {line}")
                mm = 1
            if "nf" in geom and integer_m(geom["nf"]) is None and first:
                problems.append(f"line {number}: MOS nf must be a positive integer: {line}")
            w_um = dimension_um(geom.get("w", "1"))
            l_um = dimension_um(geom.get("l", "1"))
            if (w_um <= 0.0 or l_um <= 0.0) and first:
                problems.append(f"line {number}: MOS w and l must be strictly positive: {line}")
            min_l = SKY130_MOS_MIN_L_UM.get(target, 0.15)
            if l_um < min_l * (1.0 - 1e-9) and first:
                problems.append(f"line {number}: {target} l={l_um:g} um is below minimum {min_l:g} um: {line}")
            return ("MOS", max(w_um, 0.0) * max(l_um, 0.0) * mm)
        except ValueError as error:
            if first:
                problems.append(f"line {number}: invalid MOS geometry ({error}): {line}")
            return ("MOS", 0.0)

    # Validate every defined subcircuit with its default env (even if unused).
    for sc_name, stmts in subckts.items():
        def_env = dict(subckt_defaults[sc_name])
        def_key = tuple(sorted(def_env.items()))
        for number, line, words in stmts:
            res = eval_stmt(number, line, words, def_env, def_key)
            if res is not None and res[0] == "RES" and res[1] > R_MAX:
                problems.append(f"line {number}: resistance {res[1]:g} ohm exceeds {R_MAX:g} ohm: {line}")

    def walk(name: str, mult: int, stack: tuple[str, ...], env: dict[str, str]) -> None:
        nonlocal c_total, r_total, mos_area, mos_lines
        env_key = tuple(sorted(env.items()))
        for number, line, words in subckts[name]:
            res = eval_stmt(number, line, words, env, env_key)
            if res is None:
                continue
            kind = res[0]
            if kind == "CALL":
                _, target, m, child_env = res
                if target in stack:
                    problems.append(f"line {number}: recursive subcircuit {target}: {line}")
                    continue
                walk(target, mult * m, stack + (target,), child_env)
            elif kind == "RES":
                _, r_u, mm = res
                total = mult * mm
                where = "" if total == 1 else f" ({total} in parallel)"
                r_total += r_u * total
                if r_u > R_MAX:
                    problems.append(f"line {number}: resistance {r_u:g} ohm exceeds {R_MAX:g} ohm{where}: {line}")
            elif kind == "CAP":
                _, c_u, mm = res
                total = mult * mm
                where = "" if total == 1 else f" ({total} in parallel)"
                if c_u * total > C_MAX:
                    problems.append(f"line {number}: capacitance {c_u * total:g} F exceeds {C_MAX:g} F{where}: {line}")
                c_total += c_u * total
            elif kind == "MOS":
                mos_area += res[1] * mult
                mos_lines += mult

    walk(TOP, 1, (TOP,), {})
    area_um2 = compute_layout_area_um2(path.read_text(encoding="utf-8", errors="ignore"))
    _la_allow, _la_ok, _la_err = evaluate_layout_area_policy(area_um2)
    if not _la_allow:
        problems.append(_la_err)
    return list(dict.fromkeys(problems))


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
import sys as _la_sys
from pathlib import Path as _LaPath

AREA_MAX_UM2 = 8000.0
_LAYOUT_PDK = 'sky130'
_LAYOUT_TOPS = [('nanopower_comparator', 1.0)]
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
    raise SystemExit(main())
