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
PDK_PREFIXES = (
    "nfet_",
    "pfet_",
    "pnp_",
    "npn_",
    "ppolyf",
    "npolyf",
    "nplus",
    "pplus",
    "nwell",
    "cap_mim",
    "cap_",
    "diode",
    "efuse",
    "sc_diode",
)

MAX_DEPTH = 32
MAX_DEVICES = 100_000  # Simulation safety guard against netlist expansion exhaustion (not a design sub-budget)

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


def _parse_subckts(text: str) -> dict[str, dict]:
    found: dict[str, dict] = {}
    current = None
    for _, line in logical_lines(text):
        words = line.split()
        head = words[0].lower()
        if head == ".subckt" and len(words) >= 2:
            current = words[1].lower()
            found[current] = {"pins": [w.lower() for w in words[2:]], "lines": []}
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

    memo: dict[str, tuple[dict[str, float], int]] = {}
    active: set[str] = set()

    def solve(name: str) -> tuple[dict[str, float], int]:
        if name in memo:
            return memo[name]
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
            params = {w.split("=", 1)[0].lower(): w.split("=", 1)[1] for w in words[1:] if "=" in w}
            plain = [w for w in words if "=" not in w]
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
                    sub_s, sub_d = solve(target)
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
        memo[name] = (s, max_sub_depth)
        return s, max_sub_depth

    sums_raw, max_d = solve(key)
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
            plain = [w for w in words if "=" not in w]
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
        if low.startswith("*#") or "ng_script" in low or low.startswith("*.") or low.startswith("* ."):
            found.append(
                f"line {number}: comment lines that a simulator may run as commands (*#, *ng_script, *.) are refused"
            )

    pins: dict[str, list[str]] = {}
    for _, line in lines:
        words = line.split()
        if words[0].lower() == ".subckt" and len(words) >= 2:
            pins[words[1].lower()] = [w.lower() for w in words[2:]]

    elements: dict[str, int] = {name: 0 for name in pins}
    children: dict[str, set[str]] = {name: set() for name in pins}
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
                    if current in PDK_PINS or current in MOS_BOUNDS or current.startswith(PDK_PREFIXES):
                        found.append(f"{where}: subcircuit name {words[1]} is reserved for PDK devices")
                    if any("=" in w or w.lower() == "params:" or "{" in w or "'" in w for w in words[2:]):
                        found.append(f"{where}: .subckt {current} parameters (=, params:, expressions) are not allowed")
                    bad = [
                        w
                        for w in words[2:]
                        if not NAME_RE.match(w) and "=" not in w and w.lower() != "params:" and "{" not in w and "'" not in w
                    ]
                    if bad:
                        found.append(f"{where}: .subckt {current} takes pin names only, not {' '.join(bad)}")
                    low_pins = [w.lower() for w in words[2:]]
                    if len(low_pins) != len(set(low_pins)):
                        found.append(f"{where}: .subckt {current} has duplicate pin names")
                    reserved = [w for w in words[2:] if is_forbidden_ground(w)]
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
        bad_names = [w for w in words if "=" not in w and not NAME_RE.match(w)]
        if bad_names:
            found.append(f"{where}: names may use letters, digits and _ . - [ ] < > only, not {' '.join(bad_names)}")
        names.add(head)

        kind = head[0]
        params: dict[str, str] = {}
        positional: list[str] = []
        for w in words[1:]:
            if "=" in w:
                key_p, _, value = w.partition("=")
                kl = key_p.lower()
                if kl in params:
                    found.append(f"{where}: duplicate parameter {kl}= on {words[0]}")
                params[kl] = value
            else:
                if params:
                    found.append(f"{where}: positional word {w} after a parameter")
                positional.append(w)

        if any(w.lower() == "params:" for w in words) or any("{" in w or "'" in w for w in words):
            found.append(f"{where}: expressions and params: are not allowed")
            continue

        node_words = positional[:4] if kind == "m" else positional[:-1] if kind == "x" else []
        reserved = [w for w in node_words if is_forbidden_ground(w)]
        if reserved:
            found.append(f"{where}: node {' '.join(reserved)} is a global ground literal; tie ground to the vss pin")
        if any(w.lower() == "gnd" for w in node_words) and "gnd" not in pins[current]:
            found.append(f"{where}: subcircuit {current} references gnd without declaring gnd as a pin")

        if multiplier(params) is None:
            found.append(f"{where}: m={params['m']} must be a whole number from 1 to 10000")

        if kind == "m":
            if len(positional) != 5 or positional[4].lower() not in MOS_BOUNDS:
                found.append(f"{where}: a MOS is `M<name> d g s b {'|'.join(MOS_MODELS)} w=.. l=.. [m=..]`")
                continue
            model = positional[4].lower()
            w_range, l_range = MOS_BOUNDS[model]
            extra = sorted(set(params) - MOS_PARAMS)
            if extra:
                found.append(
                    f"{where}: {positional[4]} takes w, l and m only, not {', '.join(extra)}"
                    + (" (use m for parallel devices)" if "nf" in extra else "")
                    + (" (signoff sets the diffusion geometry from w)" if set(extra) & {"ad", "as", "pd", "ps"} else "")
                )
            w, l = spice_number(params.get("w", "")), spice_number(params.get("l", ""))
            if w is None or l is None:
                found.append(f"{where}: {positional[4]} needs plain numeric w and l in metres (e.g. w=4u l=1u)")
            elif not (within(w, w_range) and within(l, l_range)):
                found.append(
                    f"{where}: {positional[4]} w={params.get('w')} l={params.get('l')}; "
                    f"w must be {w_range[0] * 1e6:g}u..{w_range[1] * 1e6:g}u and "
                    f"l {l_range[0] * 1e6:g}u..{l_range[1] * 1e6:g}u"
                )
            elements[current] += 1
        elif kind == "x":
            if len(positional) < 2:
                found.append(f"{where}: malformed instance")
                continue
            target = positional[-1].lower()
            device = pdk_name(target)
            nodes = len(positional) - 1
            if device:
                if nodes != PDK_PINS[device]:
                    found.append(f"{where}: {device} has {PDK_PINS[device]} pins, instance gives {nodes}")
                if device in RESISTOR_MODELS:
                    if nodes >= 2 and positional[0].lower() == positional[1].lower():
                        found.append(f"{where}: shorted poly resistor {words[0]} ({positional[0]} == {positional[1]}) is not allowed")
                    extra = sorted(set(params) - set(RES_PARAMS) - {"m"})
                    if extra:
                        found.append(f"{where}: {device} takes r_width, r_length and m only, not {', '.join(extra)}")
                    rw, rl = spice_number(params.get("r_width", "")), spice_number(params.get("r_length", ""))
                    if not (within(rw, RES_W_RANGE) and within(rl, RES_L_RANGE)):
                        found.append(f"{where}: {device} needs plain numeric r_width in 0.18u..200u and r_length in 0.18u..20000u")
                elif device in MIM_MODELS:
                    if nodes >= 2 and positional[0].lower() == positional[1].lower():
                        found.append(f"{where}: shorted MIM capacitor {words[0]} ({positional[0]} == {positional[1]}) is not allowed")
                    extra = sorted(set(params) - set(MIM_PARAMS) - {"m"})
                    if extra:
                        found.append(f"{where}: {device} takes c_width, c_length and m only, not {', '.join(extra)}")
                    cw, cl = spice_number(params.get("c_width", "")), spice_number(params.get("c_length", ""))
                    if not (within(cw, MIM_SIDE_RANGE) and within(cl, MIM_SIDE_RANGE)):
                        found.append(f"{where}: {device} needs plain numeric c_width and c_length in 1u..1000u")
                else:
                    extra = sorted(set(params) - {"m"})
                    if extra:
                        found.append(f"{where}: {device} takes only m=, not {', '.join(extra)}")
                elements[current] += 1
            elif target in pins:
                extra = sorted(set(params) - {"m"})
                if extra:
                    found.append(f"{where}: a local subcircuit instance takes only m=, not {', '.join(extra)}")
                if nodes != len(pins[target]):
                    found.append(f"{where}: {target} has {len(pins[target])} pins, instance gives {nodes}")
                else:
                    children[current].add(target)
                    elements[current] += 1
            else:
                found.append(
                    f"{where}: unknown subcircuit {target} (only GF180MCU PDK devices in spec/README.md "
                    "and subcircuits defined in this file)"
                )
        else:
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
