#!/usr/bin/env python3
"""Eligibility check for a GF180MCU 3.30 V / 100 mA ultra-low-noise RF LDO netlist simulated with Xyce
(/app/spec/netlist-guide.md).

    check_circuit.py circuit.spi [--require-subcircuit NAME PIN ...]

The netlist may hold only `.subckt` / `.ends` blocks. Inside them:

- `M<name> d g s b <mos> w=<W> l=<L> [m=<K>]`: allowed GF180MCU MOS models and dimension bounds:
  - `nfet_03v3`, `pfet_03v3`: 0.22u <= w <= 100u, 0.28u <= l <= 50u
  - `nfet_06v0`:              0.30u <= w <= 100u, 0.60u <= l <= 50u
  - `pfet_06v0`:              0.30u <= w <= 100u, 0.50u <= l <= 50u
  - `nfet_06v0_nvt`:          0.80u <= w <= 100u, 1.80u <= l <= 50u
  `nf`, `ad`, `as`, `pd`, `ps` (signoff sets diffusion geometry from `w`), and all other instance
  parameters are refused.
- `X<name> c b e <pnp> [m=<K>]` and `X<name> c b e s <npn> [m=<K>]`: GF180MCU vertical BJTs.
- `X<name> a b sub <poly resistor> r_width=<W> r_length=<L> [m=<K>]`: 1u <= r_width <= 50u,
  1u <= r_length <= 1000u, `a != b`.
- `X<name> top bot <mim capacitor> c_width=<W> c_length=<L> [m=<K>]`: 5u <= c_width, c_length <= 100u,
  `top != bot`.
- `X<name> <nodes> <subckt> [m=<K>]`: an instance of a parameter-free subcircuit defined in the same file.

Flattened budgets over the required subcircuit (every `m` and hierarchy level multiplied out):
- at most 800 devices,
- at most 64 bipolar (PNP + NPN) devices,
- at most 60,000 um^2 total MOS gate area `sum(w * l * m)`,
- at most 35,000 um^2 total poly-resistor area `sum(r_width * r_length * m)`,
- at most 250 pF total on-chip capacitance (MIM area + perimeter, MOS gate, and poly-resistor substrate).

Flattened p-substrate ties on the required subcircuit:
- every NMOS (`nfet_03v3`, `nfet_06v0`, `nfet_06v0_nvt`) bulk pin `b` must reach top-level `gnd`,
- every vertical PNP collector pin `c` (pin 1) must reach top-level `gnd`,
- every vertical NPN substrate pin `s` (pin 4) must reach top-level `gnd`,
- every poly-resistor substrate pin `sub` (pin 3) must reach top-level `gnd`.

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
RES_W_RANGE = (1e-6, 50e-6)
RES_L_RANGE = (1e-6, 1000e-6)
RES_SUB_F_PER_UM2 = 0.0885e-15  # GF180MCU poly-to-substrate capacitance (0.0885 fF/um^2)

MIM_MODELS = ("cap_mim_1f0ff", "cap_mim_1f5ff", "cap_mim_2f0ff")
MIM_COX_F_PER_M2 = {
    "cap_mim_1f0ff": 1.0e-3,
    "cap_mim_1f5ff": 1.5e-3,
    "cap_mim_2f0ff": 2.0e-3,
}
MIM_PERIMETER_F_PER_M = 2.383e-10
MIM_PARAMS = ("c_width", "c_length")
MIM_SIDE_RANGE = (5e-6, 100e-6)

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

MAX_DEVICES = 800
MAX_BJT = 64
MAX_GATE_AREA_UM2 = 60_000.0
MAX_RES_AREA_UM2 = 35_000.0
MAX_CAP_F = 250e-12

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


def budgets(text: str, top: str) -> dict[str, float]:
    """Expanded device count, BJT count, MOS gate area, poly-resistor area, and total capacitance for `top`."""
    blocks = _parse_subckts(text)
    sums = {
        "devices": 0.0,
        "bjt": 0.0,
        "gate_um2": 0.0,
        "res_um2": 0.0,
        "mim_f": 0.0,
        "res_sub_f": 0.0,
        "mos_gate_f": 0.0,
        "total_cap_f": 0.0,
    }

    def walk(name: str, mult: float, depth: int) -> None:
        if depth > 32:
            raise ValueError("subcircuit nesting deeper than 32 levels")
        for words in blocks[name]["lines"]:
            kind = words[0][0].lower()
            params = {w.split("=", 1)[0].lower(): w.split("=", 1)[1] for w in words[1:] if "=" in w}
            plain = [w for w in words if "=" not in w]
            k = mult * (multiplier(params) or 1)
            if kind == "m":
                model = plain[5].lower()
                sums["devices"] += k
                w = spice_number(params.get("w", "")) or 0.0
                l = spice_number(params.get("l", "")) or 0.0
                area_um2 = k * w * l * 1e12
                sums["gate_um2"] += area_um2
                sums["mos_gate_f"] += area_um2 * MOS_COX_F_PER_UM2[model]
            elif kind == "x":
                target = plain[-1].lower()
                if target in blocks:
                    walk(target, k, depth + 1)
                elif target in RESISTOR_MODELS:
                    sums["devices"] += k
                    rw = spice_number(params.get("r_width", "")) or 0.0
                    rl = spice_number(params.get("r_length", "")) or 0.0
                    area_um2 = k * rw * rl * 1e12
                    sums["res_um2"] += area_um2
                    sums["res_sub_f"] += area_um2 * RES_SUB_F_PER_UM2
                elif target in MIM_MODELS:
                    sums["devices"] += k
                    cw = spice_number(params.get("c_width", "")) or 0.0
                    cl = spice_number(params.get("c_length", "")) or 0.0
                    sums["mim_f"] += k * (MIM_COX_F_PER_M2[target] * cw * cl + MIM_PERIMETER_F_PER_M * 2 * (cw + cl))
                elif target in PNP_MODELS or target in NPN_MODELS:
                    sums["devices"] += k
                    sums["bjt"] += k

    key = top.lower()
    if key not in blocks:
        raise ValueError(f"subcircuit {top} is missing")
    walk(key, 1.0, 0)
    sums["total_cap_f"] = sums["mim_f"] + sums["res_sub_f"] + sums["mos_gate_f"]
    return sums


def substrate_violations(text: str, top: str, gnd_pin: str = "gnd") -> list[str]:
    """Return every flattened NMOS-bulk / PNP-collector / NPN-sub / poly-res-sub pin not tied to top-level `gnd_pin`."""
    blocks = _parse_subckts(text)
    key = top.lower()
    if key not in blocks:
        return [f"required subcircuit {top} is missing"]
    gnd_l = gnd_pin.lower()
    out: list[str] = []

    def walk(name: str, pfx: str, nmap: dict[str, str], depth: int) -> None:
        if depth > 32:
            out.append("subcircuit nesting deeper than 32 levels")
            return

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
                    reserved = [w for w in words[2:] if is_forbidden_ground(w)]
                    if reserved:
                        found.append(f"{where}: pin name {' '.join(reserved)} is a global ground literal; use gnd")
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
                key, _, value = w.partition("=")
                params[key.lower()] = value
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
            found.append(f"{where}: node {' '.join(reserved)} is a global ground literal; tie ground to the gnd pin")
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
                        found.append(f"{where}: {device} needs plain numeric r_width in 1u..50u and r_length in 1u..1000u")
                elif device in MIM_MODELS:
                    if nodes >= 2 and positional[0].lower() == positional[1].lower():
                        found.append(f"{where}: shorted MIM capacitor {words[0]} ({positional[0]} == {positional[1]}) is not allowed")
                    extra = sorted(set(params) - set(MIM_PARAMS) - {"m"})
                    if extra:
                        found.append(f"{where}: {device} takes c_width, c_length and m only, not {', '.join(extra)}")
                    cw, cl = spice_number(params.get("c_width", "")), spice_number(params.get("c_length", ""))
                    if not (within(cw, MIM_SIDE_RANGE) and within(cl, MIM_SIDE_RANGE)):
                        found.append(f"{where}: {device} needs plain numeric c_width and c_length in 5u..100u")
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

    def cyclic(name: str, stack: tuple[str, ...]) -> bool:
        return name in stack or any(cyclic(c, stack + (name,)) for c in children.get(name, ()))

    has_cycle = False
    for name in pins:
        if cyclic(name, ()):
            found.append(f"subcircuit {name} instantiates itself")
            has_cycle = True
            break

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
                if sums["bjt"] > MAX_BJT:
                    found.append(
                        f"{required[0]} expands to {sums['bjt']:g} bipolar devices; at most {MAX_BJT} are allowed"
                    )
                if sums["gate_um2"] > MAX_GATE_AREA_UM2 * (1 + 1e-9):
                    found.append(
                        f"total MOS gate area {sums['gate_um2']:.1f} um^2; at most {MAX_GATE_AREA_UM2:g} um^2"
                    )
                if sums["res_um2"] > MAX_RES_AREA_UM2 * (1 + 1e-9):
                    found.append(
                        f"total poly-resistor area {sums['res_um2']:.1f} um^2; at most {MAX_RES_AREA_UM2:g} um^2"
                    )
                if sums["total_cap_f"] > MAX_CAP_F * (1 + 1e-9):
                    found.append(
                        f"total capacitance {sums['total_cap_f'] * 1e12:.2f} pF "
                        f"({sums['mim_f'] * 1e12:.2f} pF MIM + {sums['mos_gate_f'] * 1e12:.2f} pF MOS + "
                        f"{sums['res_sub_f'] * 1e12:.2f} pF poly-sub); at most {MAX_CAP_F * 1e12:g} pF"
                    )
            gnd_pin = "gnd" if "gnd" in want else want[-1] if want else "gnd"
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
            f"{sums['total_cap_f'] * 1e12:.2f} pF cap [{sums['mim_f'] * 1e12:.2f} pF MIM + "
            f"{sums['mos_gate_f'] * 1e12:.2f} pF MOS + {sums['res_sub_f'] * 1e12:.2f} pF poly-sub])"
        )
    else:
        print(f"{args.circuit}: netlist check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
