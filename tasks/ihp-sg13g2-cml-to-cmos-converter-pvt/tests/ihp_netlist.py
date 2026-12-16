"""IHP SG13G2 netlist rules for the CML-to-CMOS converter: parse, check and flatten a submission.

The same file is shipped in /app/signoff/ (public) and in the grader. The rules are stated in /app/spec/signoff-rules.md.
"""

import math
import re

NUMBER = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?(meg|[tgkmunpf])?$", re.I)
SCALE = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}
NAME = re.compile(r"^[a-z][a-z0-9_]*$", re.I)
NODE = re.compile(r"^[a-z0-9_]+$", re.I)
RESERVED_NODES = {"0", "gnd", "gnd!"}
PDK_PREFIXES = ("sg13", "rsil", "rppd", "rhigh", "cap_cmim")

# Transient voltage rating for 1.2 V lv CMOS devices (allows brief switching-edge coupling up to ~1.5 V at 1.32 V
# supply while rejecting charge-pumped / bootstrapped overstress) and forward junction bias limit.
MOS_RATING_V = 2.0
JUNCTION_FORWARD_MAX_V = 0.7

PDK = {
    "sg13_lv_nmos": {"kind": "mos", "pins": ("d", "g", "s", "b"), "pol": "n", "lmin": 0.13e-6, "lmax": 10e-6},
    "sg13_lv_pmos": {"kind": "mos", "pins": ("d", "g", "s", "b"), "pol": "p", "lmin": 0.13e-6, "lmax": 10e-6},
    "rsil": {"kind": "res", "pins": ("p", "n", "bn"), "wmin": 0.5e-6, "lmin": 0.5e-6},
    "rppd": {"kind": "res", "pins": ("p", "n", "bn"), "wmin": 0.5e-6, "lmin": 0.5e-6},
    "rhigh": {"kind": "res", "pins": ("p", "n", "bn"), "wmin": 0.5e-6, "lmin": 0.5e-6},
    "cap_cmim": {"kind": "cap", "pins": ("p", "n")},
}
PARAMS = {
    "mos": {"w", "l", "ng", "m"},
    "res": {"w", "l", "m"},
    "cap": {"w", "l", "m"},
}
REQUIRED = {
    "mos": {"w", "l"},
    "res": {"w", "l"},
    "cap": {"w", "l"},
}
MOS_W_PER_FINGER = (0.15e-6, 10e-6)
CMIM_SIDE = (1.14e-6, 75e-6)
PDK_M_MAX = 100
PDK_INSTANCES_MAX = 120
# Whole-circuit on-die capacitance budget (every PDK element times m=):
# cap_cmim at 1.5 fF/um^2, sg13_lv MOS gates at 13 fF/um^2, poly resistors at 0.1 fF/um^2.
AREA_CAPACITANCE = {"cap": 1.5e-3, "mos": 13e-3, "res": 0.1e-3}  # F/m^2
TOTAL_CAPACITANCE_MAX = 4e-12


class NetlistError(Exception):
    pass


def number(token):
    match = NUMBER.match(token)
    if not match:
        raise NetlistError(f"not a numeric literal: {token}")
    suffix = match.group(1)
    body = token[: len(token) - len(suffix)] if suffix else token
    value = float(body) * (SCALE[suffix.lower()] if suffix else 1.0)
    if not math.isfinite(value):
        raise NetlistError(f"non-finite numeric literal: {token}")
    return value


def whole(value, what):
    if value != int(value) or value < 1:
        raise NetlistError(f"{what} must be a whole number >= 1")
    return int(value)


def logical_lines(text):
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("*#") or "ng_script" in line.lower():
            raise NetlistError("'*#' and 'ng_script' lines are not allowed (ngspice runs them as commands)")
        if not line or line.startswith("*"):
            continue
        if line.startswith("+"):
            if not lines:
                raise NetlistError("continuation line without a preceding line")
            lines[-1] += " " + line[1:].strip()
        else:
            lines.append(line)
    return lines


def parse(text):
    """Return {subckt_name: {"pins": [...], "elements": [...]}} or raise NetlistError."""
    subckts = {}
    current = None
    for line in logical_lines(text):
        for bad in ("{", "}", "'", '"', ";", "$"):
            if bad in line:
                raise NetlistError(f"character {bad!r} is not allowed (no expressions, quotes or inline comments)")
        tokens = line.split()
        head = tokens[0].lower()
        if head == ".subckt":
            if current is not None:
                raise NetlistError("nested .subckt")
            if len(tokens) < 3 or any("=" in t for t in tokens):
                raise NetlistError(f"bad .subckt line (no parameters allowed): {line}")
            name = tokens[1].lower()
            if not NAME.match(name) or name in subckts or name in PDK or name.startswith(PDK_PREFIXES):
                raise NetlistError(f"bad, duplicate or PDK-prefixed subcircuit name: {tokens[1]}")
            pins = [p.lower() for p in tokens[2:]]
            if len(set(pins)) != len(pins) or not all(NODE.match(p) for p in pins):
                raise NetlistError(f"bad pins on .subckt {tokens[1]}")
            current = {"name": name, "pins": pins, "elements": []}
            subckts[name] = current
        elif head == ".ends":
            if current is None:
                raise NetlistError(".ends without .subckt")
            current = None
        elif head == ".end":
            if current is not None:
                raise NetlistError(".end inside a subcircuit")
        elif head.startswith("."):
            raise NetlistError(f"control line not allowed: {tokens[0]}")
        else:
            if current is None:
                raise NetlistError(f"element outside a subcircuit: {line}")
            current["elements"].append(element(tokens))
    if current is not None:
        raise NetlistError(f"missing .ends for {current['name']}")
    return subckts


def element(tokens):
    name = tokens[0].lower()
    if not NAME.match(name):
        raise NetlistError(f"bad element name: {tokens[0]}")
    if name[0] != "x":
        raise NetlistError(
            f"{tokens[0]}: element type '{tokens[0][0]}' is not allowed "
            "(only X instances of allowed IHP SG13G2 PDK devices and local subcircuits; no ideal passives or sources)"
        )
    params = {}
    positional = []
    for token in tokens[1:]:
        if "=" in token:
            key, _, val = token.partition("=")
            key = key.lower()
            if not key or key in params:
                raise NetlistError(f"{tokens[0]}: bad or repeated parameter {token}")
            params[key] = number(val)
        elif params:
            raise NetlistError(f"{tokens[0]}: positional token after parameters: {token}")
        else:
            positional.append(token.lower())
    if len(positional) < 2:
        raise NetlistError(f"{tokens[0]}: missing nodes or subcircuit name")
    return {"name": name, "type": "x", "nodes": positional[:-1], "model": positional[-1], "params": params}


def check(text, top, top_pins, ground="vss"):
    """Parse and check a submission. Returns the parsed subcircuits; raises NetlistError on the first violation."""
    subckts = parse(text)
    if top not in subckts:
        raise NetlistError(f"missing .subckt {top}")
    if subckts[top]["pins"] != list(top_pins):
        raise NetlistError(f".subckt {top} pins must be exactly: {' '.join(top_pins)}")
    for sub in subckts.values():
        names = [e["name"] for e in sub["elements"]]
        if len(set(names)) != len(names):
            raise NetlistError(f"duplicate element names in {sub['name']}")
        for e in sub["elements"]:
            for node in e["nodes"]:
                if not NODE.match(node) or node in RESERVED_NODES:
                    raise NetlistError(f"{e['name']}: node name {node!r} is not allowed (use vss, not 0 or gnd)")
            check_instance(e, subckts)
    check_no_recursion(subckts, top)
    devices = flatten(subckts, top, "xdut", top_pins)
    if not devices:
        raise NetlistError(f".subckt {top} contains no PDK devices")
    if len(devices) > PDK_INSTANCES_MAX:
        raise NetlistError(f"{len(devices)} PDK device instances after flattening; at most {PDK_INSTANCES_MAX} allowed")
    for path, model, pins in devices:
        spec = PDK[model]
        if spec["kind"] == "mos" and spec["pol"] == "n" and pins["b"] != ground:
            raise NetlistError(f"{path}: {model} bulk must be {ground} (the p substrate)")
        if "bn" in pins and pins["bn"] != ground:
            raise NetlistError(f"{path}: {model} substrate terminal bn must be {ground}")
    cap = total_capacitance(subckts, top)
    if cap > TOTAL_CAPACITANCE_MAX * (1 + 1e-9):
        raise NetlistError(
            f"total estimated capacitance {cap * 1e12:.2f} pF exceeds {TOTAL_CAPACITANCE_MAX * 1e12:g} pF"
        )
    return subckts


def total_capacitance(subckts, top):
    total = 0.0

    def walk(name):
        nonlocal total
        for e in subckts[name]["elements"]:
            if e["model"] in subckts:
                walk(e["model"])
                continue
            spec, par = PDK[e["model"]], e["params"]
            m = par.get("m", 1)
            total += par["w"] * par["l"] * AREA_CAPACITANCE[spec["kind"]] * m

    walk(top)
    return total


def check_instance(e, subckts):
    model, params = e["model"], e["params"]
    if model in subckts:
        if len(e["nodes"]) != len(subckts[model]["pins"]):
            raise NetlistError(f"{e['name']}: {model} has {len(subckts[model]['pins'])} pins")
        if params:
            raise NetlistError(f"{e['name']}: local subcircuit instances take no parameters (no m=)")
        return
    if model not in PDK:
        raise NetlistError(
            f"{e['name']}: {model} is not an allowed IHP SG13G2 device "
            "(sg13_lv_nmos, sg13_lv_pmos, rsil, rppd, rhigh, cap_cmim) or a local subcircuit"
        )
    spec = PDK[model]
    kind = spec["kind"]
    if len(e["nodes"]) != len(spec["pins"]):
        raise NetlistError(f"{e['name']}: {model} has {len(spec['pins'])} terminals ({' '.join(spec['pins'])})")
    extra = set(params) - PARAMS[kind]
    if extra:
        raise NetlistError(f"{e['name']}: parameters {sorted(extra)} not allowed on {model}")
    missing = REQUIRED[kind] - set(params)
    if missing:
        raise NetlistError(f"{e['name']}: {model} needs {sorted(missing)}")
    if "m" in params and whole(params["m"], f"{e['name']} m") > PDK_M_MAX:
        raise NetlistError(f"{e['name']}: m may be at most {PDK_M_MAX}")
    if kind == "mos":
        ng = whole(params.get("ng", 1), f"{e['name']} ng")
        if not spec["lmin"] * (1 - 1e-9) <= params["l"] <= spec["lmax"] * (1 + 1e-9):
            raise NetlistError(f"{e['name']}: l must be {spec['lmin'] * 1e6:g}u to {spec['lmax'] * 1e6:g}u")
        if not MOS_W_PER_FINGER[0] * (1 - 1e-9) <= params["w"] / ng <= MOS_W_PER_FINGER[1] * (1 + 1e-9):
            raise NetlistError(f"{e['name']}: w/ng must be 0.15u to 10u")
    elif kind == "res":
        if params["w"] < spec["wmin"] * (1 - 1e-9) or params["l"] < spec["lmin"] * (1 - 1e-9):
            raise NetlistError(f"{e['name']}: {model} w and l must be at least 0.5u")
    elif kind == "cap":
        for side in ("w", "l"):
            if not CMIM_SIDE[0] * (1 - 1e-9) <= params[side] <= CMIM_SIDE[1] * (1 + 1e-9):
                raise NetlistError(f"{e['name']}: cap_cmim {side} must be 1.14u to 75u")


def check_no_recursion(subckts, top):
    def visit(name, stack):
        if name in stack:
            raise NetlistError(f"recursive subcircuit {name}")
        for e in subckts[name]["elements"]:
            if e["model"] in subckts:
                visit(e["model"], stack + [name])

    visit(top, [])


def flatten(subckts, top, instance, port_nets):
    """PDK devices of `top` instantiated as `instance` with its pins on `port_nets`, as
    [(path, model, {terminal: simulator node name})]. Node names follow ngspice: lower case, '.' between levels."""
    devices = []

    def walk(name, prefix, ports):
        sub = subckts[name]
        mapping = dict(zip(sub["pins"], ports))

        def net(node):
            return mapping.get(node, f"{prefix}{node}")

        for e in sub["elements"]:
            nets = [net(n) for n in e["nodes"]]
            path = f"{prefix}{e['name']}"
            if e["model"] in subckts:
                walk(e["model"], path + ".", nets)
            else:
                devices.append((path, e["model"], dict(zip(PDK[e["model"]]["pins"], nets))))

    walk(top, f"{instance}.".lower(), [n.lower() for n in port_nets])
    return devices
