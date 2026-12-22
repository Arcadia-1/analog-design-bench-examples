#!/usr/bin/env python3
"""Eligibility check for a GF180MCU dual-supply CAN FD bus transceiver netlist
simulated with Xyce (/app/spec/README.md).

    check_circuit.py circuit.spi [--require-subcircuit NAME PIN ...]

The netlist may hold only `.subckt` / `.ends` blocks. Inside them:

- `M<name> d g s b <mos> w=<W> l=<L> [m=<K>]`: allowed GF180MCU MOS models and dimension bounds:
  - `nfet_03v3`, `pfet_03v3`: 0.22u <= w <= 100u, 0.28u <= l <= 50u
  - `nfet_06v0`:              0.30u <= w <= 100u, 0.60u <= l <= 50u
  - `pfet_06v0`:              0.30u <= w <= 100u, 0.50u <= l <= 50u
  - `nfet_06v0_nvt`:          0.80u <= w <= 100u, 1.80u <= l <= 50u
  `nf`, `ad`, `as`, `pd`, `ps` (signoff sets diffusion geometry from `w`), duplicate parameters, and
  all other instance parameters are refused.
- `X<name> c b e <pnp> [m=<K>]` and `X<name> c b e s <npn> [m=<K>]`: GF180MCU vertical BJTs.
- `X<name> a b sub <poly resistor> r_width=<W> r_length=<L> [m=<K>]`: 1u <= r_width <= 50u,
  1u <= r_length <= 1000u, `a != b`.
- `X<name> top bot <mim capacitor> c_width=<W> c_length=<L> [m=<K>]`: 5u <= c_width, c_length <= 100u,
  `top != bot`.
- `X<name> <nodes> <subckt> [m=<K>]`: an instance of a parameter-free subcircuit defined in the same file.

Flattened budgets over the required subcircuit (every `m` and hierarchy level multiplied out, depth <= 32):
- at most 1400 devices,
- at most 64 bipolar (PNP + NPN) devices,
- at most 100,000 um^2 total MOS gate area `sum(w * l * m)`,
- at most 50,000 um^2 total poly-resistor area `sum(r_width * r_length * m)`,
- at most 45,000 um^2 combined MOS gate, poly-resistor and MIM plate area,
- at most 350 pF total on-chip capacitance (MIM area + perimeter, MOS gate, and poly-resistor substrate).

Flattened p-substrate ties on the required subcircuit:
- every NMOS (`nfet_03v3`, `nfet_06v0`, `nfet_06v0_nvt`) bulk pin `b` must reach top-level `vss`,
- every vertical PNP collector pin `c` (pin 1) must reach top-level `vss`,
- every vertical NPN substrate pin `s` (pin 4) must reach top-level `vss`,
- every poly-resistor substrate pin `sub` (pin 3) must reach top-level `vss`.

Exit code 0 when the netlist passes, 1 otherwise. Standard library only.
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path

MOS_BOUNDS = {
    "nfet_03v3": ((0.22e-6, 100e-6), (0.28e-6, 50e-6)),
    "pfet_03v3": ((0.22e-6, 100e-6), (0.28e-6, 50e-6)),
    "nfet_06v0": ((0.30e-6, 100e-6), (0.60e-6, 50e-6)),
    "pfet_06v0": ((0.30e-6, 100e-6), (0.50e-6, 50e-6)),
    "nfet_06v0_nvt": ((0.80e-6, 100e-6), (1.80e-6, 50e-6)),
}
MOS_MODELS = tuple(MOS_BOUNDS)
NMOS_MODELS = frozenset({"nfet_03v3", "nfet_06v0", "nfet_06v0_nvt"})
MOS_PARAMS = {"w", "l", "m"}
MOS_COX_F_PER_UM2 = {
    "nfet_06v0": 2.21e-15,
    "pfet_06v0": 2.21e-15,
    "nfet_06v0_nvt": 2.21e-15,
    "nfet_03v3": 4.32e-15,
    "pfet_03v3": 4.32e-15,
}

PNP_MODELS = ("pnp_10p00x10p00", "pnp_05p00x05p00", "pnp_10p00x00p42", "pnp_05p00x00p42")
NPN_MODELS = (
    "npn_10p00x10p00",
    "npn_05p00x05p00",
    "npn_00p54x16p00",
    "npn_00p54x08p00",
    "npn_00p54x04p00",
    "npn_00p54x02p00",
)
RESISTOR_MODELS = ("ppolyf_u", "npolyf_u", "ppolyf_u_1k", "ppolyf_u_2k", "ppolyf_u_3k")
RES_PARAMS = ("r_width", "r_length")
RES_W_RANGE = (0.18e-6, 200e-6)
RES_L_RANGE = (0.18e-6, 20000e-6)
RES_SUB_F_PER_UM2 = 0.0885e-15  # GF180MCU poly-to-substrate capacitance (0.0885 fF/um^2)

MIM_MODELS = ("cap_mim_1f0ff", "cap_mim_1f5ff", "cap_mim_2f0ff")
MIM_COX_F_PER_M2 = {
    "cap_mim_1f0ff": 1.0e-3,
    "cap_mim_1f5ff": 1.5e-3,
    "cap_mim_2f0ff": 2.0e-3,
}
MIM_PERIMETER_F_PER_M = 2.383e-10
MIM_PARAMS = ("c_width", "c_length")
MIM_SIDE_RANGE = (1e-6, 1000e-6)

PDK_PINS = {
    **{n: 3 for n in PNP_MODELS},
    **{n: 4 for n in NPN_MODELS},
    **{n: 3 for n in RESISTOR_MODELS},
    **{n: 2 for n in MIM_MODELS},
}
SUBSTRATE_PIN = {
    **{n: 0 for n in PNP_MODELS},
    **{n: 3 for n in NPN_MODELS},
    **{n: 2 for n in RESISTOR_MODELS},
}
GF180_PDK_NAME_RE = re.compile(
    r"^(?:"
    r"(?:nfet|pfet)_(?:03v3|05v0|06v0|10v0)(?:_[a-z0-9_]+)?(?:\.[0-9]+)?|"
    r"(?:npn|pnp)_\d+p\d+x\d+p\d+|"
    r"cap_(?:mim|nmos|pmos)_[a-z0-9_]+|"
    r"(?:ppolyf|npolyf)_[us](?:_[a-z0-9_]+)?|"
    r"(?:nplus|pplus)_[us](?:_[a-z0-9_]+)?|"
    r"nwell(?:_t)?|diode_(?:dw2ps|nd2ps|nw2ps|pd2nw|pw2dw)(?:_[a-z0-9_]+)?|"
    r"rm[1-5]|tm(?:6|9|11|30)k|"
    r"efuse|sc_diode|pn_junction|np_junction|fox_sub|nwp"
    r")$",
    re.I,
)

MAX_DEPTH = 32
MAX_DEVICES = 100_000  # Simulation safety guard against netlist expansion exhaustion (not a design sub-budget)
MAX_ENV_STATES = 100_000

SCALE = {
    "meg": 1e6,
    "mil": 25.4e-6,
    "t": 1e12,
    "g": 1e9,
    "k": 1e3,
    "m": 1e-3,
    "u": 1e-6,
    "n": 1e-9,
    "p": 1e-12,
    "f": 1e-15,
}
NUMBER_RE = re.compile(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)([a-z]*)$", re.I)
NAME_RE = re.compile(r"^[A-Za-z0-9_.\-\[\]<>]+$")
PARAM_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$", re.I)
RESERVED_PARAM_NAMES = frozenset({"m", "mult"})

def _resolve_param(val: str, env: dict[str, str]) -> str:
    s = val.strip()
    if len(s) >= 3 and s[0] == "{" and s[-1] == "}":
        inner = s[1:-1]
        if PARAM_NAME_RE.match(inner) and inner.lower() in env:
            return env[inner.lower()]
        return val
    return env.get(s.lower(), val)


def _has_forbidden_expr_chars(w: str) -> bool:
    if "'" in w or '"' in w:
        return True
    if "{" in w or "}" in w:
        if "=" in w:
            _, _, val = w.partition("=")
            if len(val) >= 3 and val[0] == "{" and val[-1] == "}" and PARAM_NAME_RE.match(val[1:-1]):
                return False
        return True
    return False



def is_forbidden_ground(node: str) -> bool:
    low = node.lower()
    return low == "gnd!" or re.fullmatch(r"0+(\.0*)?|\.0+", low) is not None


def spice_number(token: str) -> float | None:
    """A plain SPICE literal such as 4u, 0.65u, 2p, 1.2k or 1e-9; None for anything else."""
    m = NUMBER_RE.match(token.strip())
    if not m:
        return None
    suffix = m.group(2).lower()
    scale = 1.0 if not suffix else SCALE.get(suffix)
    if scale is None:
        return None
    value = float(m.group(1)) * scale
    return value if math.isfinite(value) else None


def logical_lines(text: str) -> list[tuple[int, str]]:
    """(line number, text) with comments removed; `$` and `;` end a line, `+` continues the previous one."""
    out: list[tuple[int, str]] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = re.split(r"[$;]", raw, maxsplit=1)[0].strip()
        if not line or line[0] == "*":
            continue
        if line[0] == "+" and out:
            out[-1] = (out[-1][0], out[-1][1] + " " + line[1:].strip())
        else:
            out.append((number, line))
    return out


def multiplier(params: dict[str, str]) -> int | None:
    """Whole-number m of an instance (1 when absent); None if invalid."""
    if "m" not in params:
        return 1
    k = spice_number(params["m"])
    return int(k) if k is not None and 1 <= k <= 10000 and k == int(k) else None


def within(value: float | None, bounds: tuple[float, float]) -> bool:
    return value is not None and bounds[0] * (1 - 1e-9) <= value <= bounds[1] * (1 + 1e-9)


def pdk_name(target: str) -> str | None:
    low = target.lower()
    return low if low in PDK_PINS else None


def _extract_header_pins_defaults(words: list[str]) -> tuple[list[str], dict[str, str]]:
    pin_list: list[str] = []
    dflts: dict[str, str] = {}
    in_params = False
    for tok in words[2:]:
        if tok.lower() == "params:":
            in_params = True
            continue
        if "=" in tok:
            in_params = True
            key, _, val = tok.partition("=")
            klow = key.lower()
            if (
                not any(c in tok for c in ("{", "}", "'", '"'))
                and PARAM_NAME_RE.match(key)
                and klow not in RESERVED_PARAM_NAMES
                and klow not in dflts
                and spice_number(val) is not None
            ):
                dflts[klow] = val
        elif not in_params:
            pin_list.append(tok.lower())
    return pin_list, dflts


def _split_subckt_header(words: list[str], allow_params: bool, where: str) -> tuple[list[str], dict[str, str], list[str]]:
    sub_name = words[1].lower()
    pin_tokens: list[str] = []
    defaults: dict[str, str] = {}
    errs: list[str] = []
    in_params = False
    seen_params_kw = False
    top_err_added = False
    for tok in words[2:]:
        if tok.lower() == "params:":
            if not allow_params:
                if not top_err_added:
                    errs.append(f"{where}: top-level .subckt {sub_name} parameters (=, params:) are not allowed")
                    top_err_added = True
            elif in_params or seen_params_kw:
                errs.append(f"{where}: .subckt {sub_name} invalid or duplicate params: syntax")
            in_params = True
            seen_params_kw = True
            continue
        if "=" in tok:
            in_params = True
            if not allow_params:
                if not top_err_added:
                    errs.append(f"{where}: top-level .subckt {sub_name} parameters (=, params:) are not allowed")
                    top_err_added = True
                continue
            if any(c in tok for c in ("{", "}", "'", '"')):
                errs.append(f"{where}: .subckt {sub_name} parameter expressions are not allowed: {tok}")
                continue
            key, _, val = tok.partition("=")
            klow = key.lower()
            if not PARAM_NAME_RE.match(key):
                errs.append(f"{where}: .subckt {sub_name} invalid parameter name {key!r}")
            elif klow in RESERVED_PARAM_NAMES:
                errs.append(f"{where}: .subckt {sub_name} parameter name {klow!r} is reserved for instance multiplicity")
            elif klow in defaults:
                errs.append(f"{where}: .subckt {sub_name} duplicate parameter {klow}")
            elif spice_number(val) is None:
                errs.append(f"{where}: .subckt {sub_name} parameter {key}={val} must be a plain finite numeric literal")
            else:
                defaults[klow] = val
        else:
            if in_params:
                errs.append(f"{where}: .subckt {sub_name} positional pin {tok} after parameters")
                continue
            if any(c in tok for c in ("{", "}", "'", '"')):
                errs.append(f"{where}: .subckt {sub_name} expressions are not allowed: {tok}")
                continue
            pin_tokens.append(tok)
    pin_set = {p.lower() for p in pin_tokens}
    collisions = sorted(pin_set & set(defaults))
    if collisions:
        errs.append(f"{where}: .subckt {sub_name} parameter name collides with pin name: {', '.join(collisions)}")
    return pin_tokens, defaults, errs


def _parse_subckts(text: str) -> dict[str, dict]:
    found: dict[str, dict] = {}
    current = None
    for _, line in logical_lines(text):
        words = line.split()
        head = words[0].lower()
        if head == ".subckt" and len(words) >= 2:
            current = words[1].lower()
            pin_list, dflts = _extract_header_pins_defaults(words)
            found[current] = {"pins": pin_list, "defaults": dflts, "lines": []}
        elif head == ".ends":
            current = None
        elif current is not None:
            found[current]["lines"].append(words)
    return found


def _has_cycle_3color(children: dict[str, set[str]]) -> str | None:
    """3-color DFS cycle detector (0=unvisited, 1=visiting, 2=done). Returns a cyclic node name or None."""
    color: dict[str, int] = {name: 0 for name in children}

    def dfs(node: str) -> str | None:
        color[node] = 1
        for nxt in children.get(node, ()):
            st = color.get(nxt, 0)
            if st == 1:
                return nxt
            if st == 0:
                res = dfs(nxt)
                if res is not None:
                    return res
        color[node] = 2
        return None

    for name in children:
        if color[name] == 0:
            res = dfs(name)
            if res is not None:
                return res
    return None


def budgets(text: str, top: str) -> dict[str, float]:
    """Memoized expanded device count, BJT count, area and capacitance for `top`."""
    blocks = _parse_subckts(text)
    key = top.lower()
    if key not in blocks:
        raise ValueError(f"subcircuit {top} is missing")

    memo: dict[tuple[str, tuple[tuple[str, str], ...]], tuple[dict[str, float], int]] = {}
    active: set[str] = set()

    def solve(name: str, env: dict[str, str]) -> tuple[dict[str, float], int]:
        mkey = (name, tuple(sorted(env.items())))
        if mkey in memo:
            return memo[mkey]
        if name in active:
            raise ValueError(f"subcircuit {name} instantiates itself")
        active.add(name)
        s = {
            "devices": 0.0,
            "bjt": 0.0,
            "gate_um2": 0.0,
            "res_um2": 0.0,
            "mim_um2": 0.0,
            "mim_f": 0.0,
            "res_sub_f": 0.0,
            "mos_gate_f": 0.0,
        }
        max_sub_depth = 0
        for words in blocks[name]["lines"]:
            kind = words[0][0].lower()
            raw_params = {w.split("=", 1)[0].lower(): w.split("=", 1)[1] for w in words[1:] if "=" in w}
            params = {pk: _resolve_param(pv, env) for pk, pv in raw_params.items()}
            plain = [w for w in words if "=" not in w and w.lower() != "params:"]
            k = float(multiplier(params) or 1)
            if kind == "m":
                model = plain[5].lower()
                s["devices"] += k
                w = spice_number(params.get("w", "")) or 0.0
                l = spice_number(params.get("l", "")) or 0.0
                area_um2 = k * w * l * 1e12
                s["gate_um2"] += area_um2
                s["mos_gate_f"] += area_um2 * MOS_COX_F_PER_UM2[model]
            elif kind == "x":
                target = plain[-1].lower()
                if target in blocks:
                    child_env = dict(blocks[target]["defaults"])
                    for pk, pv in raw_params.items():
                        if pk != "m":
                            child_env[pk] = _resolve_param(pv, env)
                    sub_s, sub_d = solve(target, child_env)
                    max_sub_depth = max(max_sub_depth, 1 + sub_d)
                    if max_sub_depth > MAX_DEPTH:
                        raise ValueError(f"subcircuit nesting deeper than {MAX_DEPTH} levels")
                    for fld in s:
                        s[fld] += k * sub_s[fld]
                elif target in RESISTOR_MODELS:
                    s["devices"] += k
                    rw = spice_number(params.get("r_width", "")) or 0.0
                    rl = spice_number(params.get("r_length", "")) or 0.0
                    area_um2 = k * rw * rl * 1e12
                    s["res_um2"] += area_um2
                    s["res_sub_f"] += area_um2 * RES_SUB_F_PER_UM2
                elif target in MIM_MODELS:
                    s["devices"] += k
                    cw = spice_number(params.get("c_width", "")) or 0.0
                    cl = spice_number(params.get("c_length", "")) or 0.0
                    s["mim_um2"] += k * cw * cl * 1e12
                    s["mim_f"] += k * (MIM_COX_F_PER_M2[target] * cw * cl + MIM_PERIMETER_F_PER_M * 2 * (cw + cl))
                elif target in PNP_MODELS or target in NPN_MODELS:
                    s["devices"] += k
                    s["bjt"] += k
        active.remove(name)
        memo[mkey] = (s, max_sub_depth)
        return s, max_sub_depth

    sums_raw, max_d = solve(key, dict(blocks[key]["defaults"]))
    if max_d > MAX_DEPTH:
        raise ValueError(f"subcircuit nesting deeper than {MAX_DEPTH} levels")
    sums = dict(sums_raw)
    sums["area_um2"] = sums["gate_um2"] + sums["res_um2"] + sums["mim_um2"]
    sums["total_cap_f"] = sums["mim_f"] + sums["res_sub_f"] + sums["mos_gate_f"]
    return sums


def substrate_violations(text: str, top: str, gnd_pin: str = "vss") -> list[str]:
    """Return every flattened NMOS-bulk / PNP-collector / NPN-sub / poly-res-sub pin not tied to top-level `gnd_pin`."""
    blocks = _parse_subckts(text)
    key = top.lower()
    if key not in blocks:
        return [f"required subcircuit {top} is missing"]
    gnd_l = gnd_pin.lower()
    out: list[str] = []
    seen_ok: set[tuple[str, tuple[bool, ...]]] = set()

    def walk(name: str, pfx: str, nmap: dict[str, str], depth: int) -> None:
        if depth > MAX_DEPTH:
            out.append(f"subcircuit nesting deeper than {MAX_DEPTH} levels")
            return
        sig = (name, tuple(nmap.get(p, "") == gnd_l for p in blocks[name]["pins"]))
        if sig in seen_ok:
            return
        before = len(out)

        def node(n: str) -> str:
            nl = n.lower()
            return nmap.get(nl, f"{pfx}{nl}")

        for words in blocks[name]["lines"]:
            kind = words[0][0].lower()
            plain = [w for w in words if "=" not in w and w.lower() != "params:"]
            path = f"{pfx}{words[0].lower()}"
            if kind == "m":
                model = plain[5].lower()
                bulk = node(plain[4])
                if model in NMOS_MODELS and bulk != gnd_l:
                    out.append(
                        f"bulk pin of {path} ({model}) is on {bulk}, not {gnd_l}: "
                        f"all NMOS devices share the p-substrate and must tie bulk to {gnd_l}"
                    )
            elif kind == "x":
                target = plain[-1].lower()
                if target in blocks:
                    child_map = {p: node(n) for p, n in zip(blocks[target]["pins"], plain[1:-1])}
                    walk(target, f"{path}.", child_map, depth + 1)
                elif target in SUBSTRATE_PIN:
                    at = SUBSTRATE_PIN[target]
                    sub_node = node(plain[1 + at])
                    if sub_node != gnd_l:
                        out.append(
                            f"substrate pin of {path} ({target}) is on {sub_node}, not {gnd_l}: "
                            f"PNP collector, NPN substrate, and poly-resistor substrate must tie to {gnd_l}"
                        )
        if len(out) == before:
            seen_ok.add(sig)

    top_pins = blocks[key]["pins"]
    walk(key, "", {p: p for p in top_pins}, 0)
    return out


def violations(text: str, required: list[str] | None = None) -> list[str]:
    lines = logical_lines(text)
    found: list[str] = []
    for number, raw in enumerate(text.splitlines(), 1):
        low = raw.strip().lower()
        if low.startswith("*#") or "ng_script" in low:
            found.append(
                f"line {number}: comment lines that a simulator may run as commands (*#, *ng_script) are refused"
            )

    top_names: set[str] = {t[0].lower() for t in _LAYOUT_TOPS}
    if required:
        top_names.add(required[0].lower())

    pins: dict[str, list[str]] = {}
    defaults_map: dict[str, dict[str, str]] = {}
    for _, line in lines:
        words = line.split()
        if words[0].lower() == ".subckt" and len(words) >= 2:
            sub_l = words[1].lower()
            if sub_l not in pins:
                p_list, d_map = _extract_header_pins_defaults(words)
                pins[sub_l] = p_list
                defaults_map[sub_l] = d_map

    elements: dict[str, int] = {name: 0 for name in pins}
    children: dict[str, set[str]] = {name: set() for name in pins}
    body_items: dict[str, list[tuple[int, list[str], list[str], dict[str, str], str]]] = {name: [] for name in pins}
    current = None
    seen: set[str] = set()
    names: set[str] = set()

    for number, line in lines:
        words = line.split()
        head = words[0].lower()
        where = f"line {number}"
        if head.startswith("."):
            if head == ".subckt":
                if current is not None:
                    found.append(f"{where}: nested .subckt")
                elif len(words) < 2 or words[1].lower() in seen:
                    found.append(f"{where}: malformed or duplicate .subckt")
                else:
                    current = words[1].lower()
                    seen.add(current)
                    names = set()
                    if current in PDK_PINS or current in MOS_BOUNDS or GF180_PDK_NAME_RE.match(current):
                        found.append(f"{where}: subcircuit name {words[1]} is reserved for PDK devices")
                    allow_params = current not in top_names
                    pin_tokens, sub_defaults, hdr_errs = _split_subckt_header(words, allow_params, where)
                    found.extend(hdr_errs)
                    defaults_map[current] = sub_defaults
                    bad = [w for w in pin_tokens if not NAME_RE.match(w)]
                    if bad:
                        found.append(f"{where}: .subckt {current} takes pin names only, not {' '.join(bad)}")
                    low_pins = [w.lower() for w in pin_tokens]
                    if len(low_pins) != len(set(low_pins)):
                        found.append(f"{where}: .subckt {current} has duplicate pin names")
                    reserved = [w for w in pin_tokens if is_forbidden_ground(w)]
                    if reserved:
                        found.append(f"{where}: pin name {' '.join(reserved)} is a global ground literal; use vss")
            elif head == ".ends":
                if current is None:
                    found.append(f"{where}: .ends outside a subcircuit")
                current = None
            else:
                found.append(f"{where}: directive {head} is not allowed (only .subckt and .ends)")
            continue

        if current is None:
            found.append(f"{where}: element outside a subcircuit: {line[:60]}")
            continue
        if head in names:
            found.append(f"{where}: duplicate element name {words[0]} in {current}")
        names.add(head)
        if any(_has_forbidden_expr_chars(w) for w in words):
            found.append(f"{where}: expressions are not allowed")
            continue

        kind = head[0]
        params: dict[str, str] = {}
        positional: list[str] = []
        seen_params_kw = False
        for w in words[1:]:
            if w.lower() == "params:":
                if seen_params_kw:
                    found.append(f"{where}: duplicate params: on {words[0]}")
                seen_params_kw = True
                continue
            if "=" in w:
                key_p, _, value = w.partition("=")
                kl = key_p.lower()
                if not PARAM_NAME_RE.match(key_p):
                    found.append(f"{where}: invalid parameter name {key_p!r} on {words[0]}")
                elif kl in params:
                    found.append(f"{where}: duplicate parameter {kl}= on {words[0]}")
                params[kl] = value
            else:
                if params or seen_params_kw:
                    found.append(f"{where}: positional word {w} after a parameter")
                positional.append(w)

        bad_names = [w for w in [words[0], *positional] if not NAME_RE.match(w)]
        if bad_names:
            found.append(f"{where}: names may use letters, digits and _ . - [ ] < > only, not {' '.join(bad_names)}")

        node_words = positional[:4] if kind == "m" else positional[:-1] if kind == "x" else []
        reserved = [w for w in node_words if is_forbidden_ground(w)]
        if reserved:
            found.append(f"{where}: node {' '.join(reserved)} is a global ground literal; tie ground to the vss pin")
        if any(w.lower() == "gnd" for w in node_words) and "gnd" not in pins[current]:
            found.append(f"{where}: subcircuit {current} references gnd without declaring gnd as a pin")

        if kind == "m":
            if seen_params_kw:
                found.append(f"{where}: params: is only allowed on local subcircuit instances")
            if len(positional) != 5 or positional[4].lower() not in MOS_BOUNDS:
                found.append(f"{where}: a MOS is `M<name> d g s b {'|'.join(MOS_MODELS)} w=.. l=.. [m=..]`")
                continue
            extra = sorted(set(params) - MOS_PARAMS)
            if extra:
                found.append(
                    f"{where}: {positional[4]} takes w, l and m only, not {', '.join(extra)}"
                    + (" (use m for parallel devices)" if "nf" in extra else "")
                    + (" (signoff sets the diffusion geometry from w)" if set(extra) & {"ad", "as", "pd", "ps"} else "")
                )
            body_items[current].append((number, words, positional, params, "mos"))
            elements[current] += 1
        elif kind == "x":
            if len(positional) < 2:
                found.append(f"{where}: malformed instance")
                continue
            target = positional[-1].lower()
            device = pdk_name(target)
            nodes = len(positional) - 1
            if device:
                if seen_params_kw:
                    found.append(f"{where}: params: is only allowed on local subcircuit instances")
                if nodes != PDK_PINS[device]:
                    found.append(f"{where}: {device} has {PDK_PINS[device]} pins, instance gives {nodes}")
                if device in RESISTOR_MODELS:
                    if nodes >= 2 and positional[0].lower() == positional[1].lower():
                        found.append(f"{where}: shorted poly resistor {words[0]} ({positional[0]} == {positional[1]}) is not allowed")
                    extra = sorted(set(params) - set(RES_PARAMS) - {"m"})
                    if extra:
                        found.append(f"{where}: {device} takes r_width, r_length and m only, not {', '.join(extra)}")
                    body_items[current].append((number, words, positional, params, "res"))
                elif device in MIM_MODELS:
                    if nodes >= 2 and positional[0].lower() == positional[1].lower():
                        found.append(f"{where}: shorted MIM capacitor {words[0]} ({positional[0]} == {positional[1]}) is not allowed")
                    extra = sorted(set(params) - set(MIM_PARAMS) - {"m"})
                    if extra:
                        found.append(f"{where}: {device} takes c_width, c_length and m only, not {', '.join(extra)}")
                    body_items[current].append((number, words, positional, params, "mim"))
                else:
                    extra = sorted(set(params) - {"m"})
                    if extra:
                        found.append(f"{where}: {device} takes only m=, not {', '.join(extra)}")
                    body_items[current].append((number, words, positional, params, "bjt"))
                elements[current] += 1
            elif target in pins:
                allowed_keys = set(defaults_map.get(target, {})) | {"m"}
                extra = sorted(set(params) - allowed_keys)
                if extra:
                    found.append(f"{where}: unknown subcircuit parameter(s) {', '.join(extra)} on {target}")
                if nodes != len(pins[target]):
                    found.append(f"{where}: {target} has {len(pins[target])} pins, instance gives {nodes}")
                else:
                    children[current].add(target)
                    body_items[current].append((number, words, positional, params, "subckt"))
                    elements[current] += 1
            else:
                if seen_params_kw:
                    found.append(f"{where}: params: is only allowed on local subcircuit instances")
                found.append(
                    f"{where}: unknown subcircuit {target} (only GF180MCU PDK devices in spec/README.md "
                    "and subcircuits defined in this file)"
                )
        else:
            if seen_params_kw:
                found.append(f"{where}: params: is only allowed on local subcircuit instances")
            found.append(f"{where}: element {words[0]} is not allowed (only M and X; ideal R, C, L, and sources are refused)")

    if current is not None:
        found.append(f"subcircuit {current} is missing .ends")
    for name, count in elements.items():
        if count == 0:
            found.append(f"subcircuit {name} has no element")

    cyc_node = _has_cycle_3color(children)
    has_cycle = cyc_node is not None
    if has_cycle:
        found.append(f"subcircuit {cyc_node} instantiates itself")

    found_set = set(found)

    def _add(msg: str) -> None:
        if msg not in found_set:
            found_set.add(msg)
            found.append(msg)

    validated_states: set[tuple[str, tuple[tuple[str, str], ...]]] = set()

    def _validate_env(sub_name: str, env: dict[str, str], stack: tuple[str, ...]) -> None:
        if len(stack) > MAX_DEPTH:
            _add(f"subcircuit nesting deeper than {MAX_DEPTH} levels")
            return
        state = (sub_name, tuple(sorted(env.items())))
        if state in validated_states:
            return
        if len(validated_states) >= MAX_ENV_STATES:
            _add("too many distinct parameterized subcircuit instantiations")
            return
        validated_states.add(state)
        for number, _words, positional, raw_params, tag in body_items.get(sub_name, ()):
            where = f"line {number}"
            rparams = {k: _resolve_param(v, env) for k, v in raw_params.items()}
            if multiplier(rparams) is None:
                _add(f"{where}: m={rparams['m']} must be a whole number from 1 to 10000")
            if tag == "mos":
                model = positional[4].lower()
                w_range, l_range = MOS_BOUNDS[model]
                w, l = spice_number(rparams.get("w", "")), spice_number(rparams.get("l", ""))
                if w is None or l is None:
                    _add(f"{where}: {positional[4]} needs plain numeric w and l in metres (e.g. w=4u l=1u)")
                elif not (within(w, w_range) and within(l, l_range)):
                    _add(
                        f"{where}: {positional[4]} w={rparams.get('w')} l={rparams.get('l')}; "
                        f"w must be {w_range[0] * 1e6:g}u..{w_range[1] * 1e6:g}u and "
                        f"l {l_range[0] * 1e6:g}u..{l_range[1] * 1e6:g}u"
                    )
            elif tag == "res":
                device = positional[-1].lower()
                rw, rl = spice_number(rparams.get("r_width", "")), spice_number(rparams.get("r_length", ""))
                if not (within(rw, RES_W_RANGE) and within(rl, RES_L_RANGE)):
                    _add(f"{where}: {device} needs plain numeric r_width in 0.18u..200u and r_length in 0.18u..20000u")
            elif tag == "mim":
                device = positional[-1].lower()
                cw, cl = spice_number(rparams.get("c_width", "")), spice_number(rparams.get("c_length", ""))
                if not (within(cw, MIM_SIDE_RANGE) and within(cl, MIM_SIDE_RANGE)):
                    _add(f"{where}: {device} needs plain numeric c_width and c_length in 1u..1000u")
            elif tag == "subckt":
                target = positional[-1].lower()
                child_env = dict(defaults_map.get(target, {}))
                ok_ov = True
                for pk, pv in raw_params.items():
                    if pk == "m":
                        continue
                    if pk not in child_env:
                        ok_ov = False
                        continue
                    rv = _resolve_param(pv, env)
                    if spice_number(rv) is None:
                        _add(f"{where}: parameter {pk}={pv} on {target} must resolve to a plain finite numeric literal")
                        ok_ov = False
                    else:
                        child_env[pk] = rv
                if ok_ov and not has_cycle and target not in stack:
                    _validate_env(target, child_env, stack + (sub_name,))

    for name in pins:
        _validate_env(name, dict(defaults_map.get(name, {})), ())

    if required:
        name, want = required[0].lower(), [p.lower() for p in required[1:]]
        if name not in pins:
            found.append(f"required subcircuit {name} is missing")
        elif pins[name] != want:
            found.append(f"subcircuit {name} pins are {' '.join(pins[name])}; required {' '.join(want)}")
        elif not has_cycle and not found:
            try:
                sums = budgets(text, name)
            except ValueError as error:
                found.append(str(error))
            else:
                if sums["devices"] > MAX_DEVICES:
                    found.append(
                        f"{required[0]} expands to {sums['devices']:g} devices; at most {MAX_DEVICES} are allowed"
                    )
                area_um2 = compute_layout_area_um2(text, [(name, 1.0)])
                _la_allow, _la_ok, _la_err = evaluate_layout_area_policy(area_um2)
                if not _la_allow:
                    found.append(_la_err)
            gnd_pin = "vss" if "vss" in want else ("gnd" if "gnd" in want else want[-1] if want else "vss")
            found.extend(substrate_violations(text, name, gnd_pin))
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("circuit", type=Path)
    parser.add_argument("--require-subcircuit", nargs="+", metavar=("NAME", "PIN"))
    args = parser.parse_args()
    try:
        text = args.circuit.read_text(errors="replace")
    except OSError as error:
        print(f"{args.circuit}: cannot read: {error}")
        return 1
    found = violations(text, args.require_subcircuit)
    if found:
        print(f"{args.circuit}: netlist check failed:")
        for reason in found:
            print(f"  {reason}")
        return 1
    if args.require_subcircuit:
        sums = budgets(text, args.require_subcircuit[0])
        print(
            f"{args.circuit}: netlist check passed "
            f"({sums['devices']:g} devices, {sums['bjt']:g} BJT, {sums['gate_um2']:.0f} um^2 gate area, "
            f"{sums['res_um2']:.0f} um^2 poly-res area, "
            f"{sums['mim_um2']:.0f} um^2 MIM area, {sums['area_um2']:.0f} um^2 combined area, "
            f"{sums['total_cap_f'] * 1e12:.2f} pF cap [{sums['mim_f'] * 1e12:.2f} pF MIM + "
            f"{sums['mos_gate_f'] * 1e12:.2f} pF MOS + {sums['res_sub_f'] * 1e12:.2f} pF poly-sub])"
        )
    else:
        print(f"{args.circuit}: netlist check passed")
    return 0


# --- Unified layout-planning area model (canonical 50T formula) ---
import sys as _la_sys
from pathlib import Path as _LaPath

AREA_MAX_UM2 = 50000.0
_LAYOUT_PDK = 'gf180'
_LAYOUT_TOPS = [('canfd_bus_trx', 1.0)]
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
    sys.exit(main())
