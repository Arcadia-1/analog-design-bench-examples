#!/usr/bin/env python3
"""Task netlist rules for ldo, checked after check_circuit.py; exit 0 when they hold.

`node_rules.py <circuit.spi>`:
- comments are whole lines whose first non-blank character is `*`; every other line
  may contain only letters, digits, `_`, `.`, `=`, `+`, `-`, spaces and tabs (no
  inline comments, parentheses, commas, quotes, braces or backslashes);
- no node may be a ground name (0, 00, 0.0, gnd in any case): the design reaches
  the bench only through its nine pins;
- a `.subckt` line carries only the name and the pins, and an X line of a local
  subcircuit only its nodes and the subcircuit name: no parameters on either;
- an ideal resistor or capacitor is written `Rname n1 n2 <value>` or
  `Cname n1 n2 <value>` with a literal value, optionally followed by an integer
  multiplier `m=<n>` (n >= 1); no other instance parameter is allowed;
- a PDK MIM capacitor or poly resistor takes only `w`, `l`, `m` and `mult`: a MIM
  capacitor with w and l from 1 to 30 um, a poly resistor with w from 0.35 to
  5.73 um and l of at least 1 um (w and l default to 1 um);
- on every PDK device `mult` equals `m`, so a device with `m=<n>`, n > 1, also
  carries `mult=<n>`; no parameter is given twice on a line;
- a PDK MOS device drawn with `nf` > 1 has its finger width w/nf and its l inside
  a model bin of that device (ngspice selects the model by w/nf; check_circuit.py
  checks the total width), using the bins of sky130_mos_geometry.json;
- the capacitance budget counts every instance reached from ldo through the
  subcircuit hierarchy (a subcircuit instantiated n times counts n times), at most
  1.2 nF in all: an ideal capacitor counts its value x m, a PDK MIM capacitor
  2 fF/um^2 x (w + 0.15) x (l + 0.15) x m, a PDK poly resistor its parasitic
  capacitance, 0.106 fF/um^2 x w x (l + 2.08) x m, and a PDK MOS device its gate,
  10 fF/um^2 x w x l, plus its overlap and gate-edge capacitance, 1 fF/um x w, plus,
  when it is drawn with ad, as, pd or ps (um^2 and um), its junctions,
  1.7 fF/um^2 x (ad + as) + 0.11 fF/um x (pd + ps), all x m (w is the total width
  of the instance).
"""
import json
import math
import re
import sys
from pathlib import Path

C_TOTAL_MAX = 1.2e-9
MIM_F_PER_UM2 = 2e-15
MIM_EDGE_UM = 0.15
POLY_F_PER_UM2 = 1.06e-16
POLY_HEAD_UM = 2.08
GATE_F_PER_UM2 = 1e-14
GATE_EDGE_F_PER_UM = 1e-15
JUNCTION_F_PER_UM2 = 1.7e-15
JUNCTION_F_PER_UM = 1.1e-16
TOP = "ldo"
MOS = re.compile(r"sky130_fd_pr__(?:esd_|rf_|special_)?[np]fet_")
MIM = re.compile(r"sky130_fd_pr__cap_mim_")
POLY = re.compile(r"sky130_fd_pr__res_")
PASSIVE_PARAMETERS = {"w", "l", "m", "mult"}
# Drawn ranges in um: (w min, w max, l min, l max).
MIM_RANGE = (1.0, 30.0, 1.0, 30.0)
POLY_RANGE = (0.35, 5.73, 1.0, math.inf)
SCALE = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "mil": 25.4e-6, "m": 1e-3, "u": 1e-6, "n": 1e-9,
         "p": 1e-12, "f": 1e-15}
NUMBER = re.compile(r"([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)(?:(meg|mil|[tgkmunpf])[a-z]*)?")
LINE_CHARACTERS = r"A-Za-z0-9_.=+\- \t"


# The MOS model bins: next to this file in the task's tests/ folder, or where both images keep the shared checker.
GEOMETRY_PLACES = [Path(__file__).resolve().parent / "analog-arena" / "sky130_mos_geometry.json",
                   Path("/opt/analog-arena/sky130_mos_geometry.json")]


def mos_geometry() -> dict:
    for place in GEOMETRY_PLACES:
        if place.exists():
            return json.loads(place.read_text())
    raise FileNotFoundError("sky130_mos_geometry.json not found in " + ", ".join(map(str, GEOMETRY_PLACES)))


def in_model_bin(length_um: float, width_um: float, bins: list[dict]) -> bool:
    """Whether a bin holds the device, compared in metres with ngspice's tolerance, as check_circuit.py does."""
    def inside(x: float, low: float, high: float) -> bool:
        return abs(x - low) < 1e-9 or abs(x - high) < 1e-9 or low < x < high
    return any(inside(length_um * 1e-6, float(b["lmin"]), float(b["lmax"]))
               and inside(width_um * 1e-6, float(b["wmin"]), float(b["wmax"])) for b in bins)


def is_ground(node: str) -> bool:
    low = node.lower()
    return low == "gnd" or re.fullmatch(r"0+(\.0*)?|\.0+", low) is not None


def value(token: str) -> float:
    m = NUMBER.fullmatch(token.lower())
    if not m:
        raise ValueError(f"the value {token!r} is not a literal number")
    return float(m.group(1)) * SCALE.get(m.group(2) or "", 1.0)


def words_of(text: str) -> list[str]:
    """SPICE words as ngspice reads them, with the optional space around '=' removed."""
    return re.sub(r"\s*=\s*", "=", text).split()


def logical_lines(text: str, problems: list[str]) -> list[tuple[int, str]]:
    """The lines ngspice sees: `*` lines and blank lines dropped, `+` lines joined to the line before.
    ngspice also ends a line at `;`, at `//` and at some `$`, joins lines at a backslash and splits
    words at parentheses and commas; a line with any character that could do that is refused."""
    out: list[tuple[int, str]] = []
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw[:-1] if raw.endswith("\r") else raw
        if not line.strip(" \t") or line.lstrip(" \t").startswith("*"):
            continue
        other = sorted(set(re.sub(f"[{LINE_CHARACTERS}]", "", line)))
        if other:
            problems.append(f"line {number}: outside `*` comment lines only letters, digits, _ . = + - spaces "
                            f"and tabs are allowed, found {' '.join(repr(c) for c in other)}: {line.strip()}")
            continue
        if line.lstrip(" \t").startswith("+") and out:
            out[-1] = (out[-1][0], out[-1][1] + " " + line.lstrip(" \t")[1:])
        else:
            out.append((number, line.strip(" \t")))
    return out


def integer_m(setting: str) -> int | None:
    return int(setting) if re.fullmatch(r"\d+", setting) and int(setting) >= 1 else None


def split_instance(words: list[str]) -> tuple[list[str], list[str]]:
    """The positional words of an X line (nodes, then the subcircuit) and its parameters."""
    for k, w in enumerate(words[1:], 1):
        if "=" in w:
            return words[1:k], words[k:]
    return words[1:], []


def settings(params: list[str]) -> dict[str, str]:
    return {key.lower(): setting for key, _, setting in (p.partition("=") for p in params)}


def check(path: Path) -> list[str]:
    problems: list[str] = []
    subckts: dict[str, list[tuple[int, str, list[str]]]] = {}
    current = None
    for number, line in logical_lines(path.read_text(errors="replace"), problems):
        words = words_of(line)
        head = words[0].lower()
        if head == ".subckt" and len(words) > 1:
            current = words[1].lower()
            subckts[current] = []
            nodes = words[2:]
            if any("=" in word for word in nodes):
                problems.append(f"line {number}: a .subckt line carries only the name and the pins, "
                                f"no parameters: {line}")
        elif head == ".ends":
            current = None
            continue
        elif head.startswith("."):
            continue
        elif head[0] == "x":
            nodes = split_instance(words)[0][:-1]
        else:
            nodes = words[1:3]
        for node in nodes:
            if is_ground(node):
                problems.append(f"line {number}: node {node!r} is a ground name, which is not allowed: {line}")
        if current is not None and not head.startswith("."):
            subckts[current].append((number, line, words))
    if TOP not in subckts:
        return problems + [f"subcircuit {TOP} not found"]

    total = {"capacitors": 0.0, "resistor parasitics": 0.0, "MOS gates and edges": 0.0, "MOS junctions": 0.0}
    # A subcircuit's lines are visited once per instance; syntax problems are reported once.
    seen_lines: set[int] = set()

    def device(number: int, line: str, target: str, params: list[str], first: bool) -> None:
        """One PDK device: its parameter rules and its share of the capacitance budget."""
        given = settings(params)
        try:
            w, length = value(given.get("w", "1")), value(given.get("l", "1"))
            m, mult = value(given.get("m", "1")), value(given.get("mult", "1"))
            ad, as_, pd, ps = (value(given.get(key, "0")) for key in ("ad", "as", "pd", "ps"))
        except ValueError as error:
            if first:
                problems.append(f"line {number}: {error}: {line}")
            return
        if first and mult != m:
            problems.append(f"line {number}: mult must equal m on a PDK device (write m={m:g} mult={m:g}): {line}")
        if MOS.match(target):
            total["MOS gates and edges"] += (GATE_F_PER_UM2 * w * length + GATE_EDGE_F_PER_UM * w) * m
            total["MOS junctions"] += (JUNCTION_F_PER_UM2 * (ad + as_) + JUNCTION_F_PER_UM * (pd + ps)) * m
            if first and "nf" in given:
                try:
                    nf = value(given["nf"])
                except ValueError as error:
                    problems.append(f"line {number}: {error}: {line}")
                    return
                geometry = mos_geometry()
                wrapper = geometry["wrappers"].get(target)
                if nf > 1 and wrapper and not in_model_bin(length, w / nf, geometry["model_bins"][wrapper["model"]]):
                    problems.append(f"line {number}: finger width w/nf = {w / nf:g} um with l = {length:g} um is "
                                    f"outside every model bin of {target} (ngspice selects the model by w/nf): {line}")
            return
        kind, limits = ("MIM capacitor", MIM_RANGE) if MIM.match(target) else ("poly resistor", POLY_RANGE)
        if first:
            for key in sorted(given.keys() - PASSIVE_PARAMETERS):
                problems.append(f"line {number}: parameter {key!r} is not allowed on a PDK {kind} "
                                f"(only w, l, m, mult): {line}")
            w_min, w_max, l_min, l_max = limits
            if not (w_min <= w <= w_max and l_min <= length <= l_max):
                l_text = f"from {l_min:g} to {l_max:g} um" if math.isfinite(l_max) else f"of at least {l_min:g} um"
                problems.append(f"line {number}: a PDK {kind} takes w from {w_min:g} to {w_max:g} um and "
                                f"l {l_text}, got w={w:g} l={length:g}: {line}")
        if MIM.match(target):
            total["capacitors"] += MIM_F_PER_UM2 * (w + MIM_EDGE_UM) * (length + MIM_EDGE_UM) * m
        else:
            total["resistor parasitics"] += POLY_F_PER_UM2 * w * (length + POLY_HEAD_UM) * m

    def walk(name: str, stack: tuple[str, ...]) -> None:
        for number, line, words in subckts[name]:
            head = words[0].lower()
            first = number not in seen_lines
            seen_lines.add(number)
            if head[0] == "x":
                positional, params = split_instance(words)
                target = positional[-1].lower() if positional else ""
                if first and not all(re.fullmatch(r"[^=]+=[^=]+", p) for p in params):
                    problems.append(f"line {number}: after the subcircuit name every word is name=value: {line}")
                if first and len(settings(params)) != len(params):
                    problems.append(f"line {number}: a parameter is given more than once: {line}")
                if target in subckts:
                    if params and first:
                        problems.append(f"line {number}: an X line of a local subcircuit takes no parameters "
                                        f"(put multipliers on the device lines): {line}")
                    if target in stack:
                        problems.append(f"line {number}: recursive subcircuit {target}: {line}")
                    else:
                        walk(target, stack + (target,))
                elif MOS.match(target) or MIM.match(target) or POLY.match(target):
                    device(number, line, target, params, first)
                continue
            if head[0] not in "rc":
                continue
            if len(words) < 4 or "=" in words[3]:
                if first:
                    problems.append(f"line {number}: write the value as the fourth word, a literal number: {line}")
                continue
            try:
                v = value(words[3])
            except ValueError as error:
                if first:
                    problems.append(f"line {number}: {error}: {line}")
                continue
            extras = words[4:]
            key, _, setting = extras[0].partition("=") if extras else ("m", "=", "1")
            if len(extras) > 1 or key.lower() != "m" or integer_m(setting) is None:
                if first:
                    problems.append(f"line {number}: after the value only one multiplier m=<n> (an integer >= 1) "
                                    f"is allowed: {line}")
                continue
            if head[0] == "c":
                total["capacitors"] += v * integer_m(setting)

    walk(TOP, (TOP,))
    c_total = sum(total.values())
    parts = ", ".join(f"{name} {amount * 1e12:.4g} pF" for name, amount in total.items())
    if c_total > C_TOTAL_MAX:
        problems.append(f"the capacitance reached from {TOP} adds up to {c_total * 1e12:.5g} pF ({parts}), "
                        f"more than {C_TOTAL_MAX * 1e12:g} pF")
    if not problems:
        print(f"{path}: capacitance {c_total * 1e12:.4g} pF of {C_TOTAL_MAX * 1e12:g} pF ({parts})")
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


if __name__ == "__main__":
    raise SystemExit(main())
