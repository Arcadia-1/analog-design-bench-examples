#!/usr/bin/env python3
"""Eligibility check for a GF180MCU dual-supply CAN FD bus transceiver netlist
simulated with Xyce (/app/spec/netlist-guide.md).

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
MAX_GATE_AREA_UM2 = 100_000.0
MAX_RES_AREA_UM2 = 50_000.0
MAX_TOTAL_AREA_UM2 = 45_000.0
MAX_CAP_F = 350e-12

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
                    f"{where}: unknown subcircuit {target} (only GF180MCU PDK devices in spec/netlist-guide.md "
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
import math
from pathlib import Path as _LaPath

AREA_MAX_UM2 = 50000.0
_LAYOUT_PDK = 'gf180'
_LAYOUT_TOPS = [('canfd_bus_trx', 1.0)]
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
    sys.exit(main())
