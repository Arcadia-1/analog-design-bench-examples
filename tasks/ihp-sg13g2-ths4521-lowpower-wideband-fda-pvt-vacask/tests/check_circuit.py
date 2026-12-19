#!/usr/bin/env python3
"""Eligibility check for an IHP SG13G2 VACASK netlist (the subset in spec/README.md).

Usage: check_circuit.py circuit.sim --require-subcircuit NAME PORT...

Exit code 0 and "OK" when the file is eligible; otherwise one "ERROR:" line per
problem and exit code 1. The parser is shared with the signoff module, which
flattens the design to map every PDK device terminal to a simulator node.
"""
import argparse
import math
import re
import sys

# name -> (terminals, {parameter: (minimum, maximum, integer)})
HV = {"w": (0.3e-6, 100e-3, False), "ng": (1, 100000, True), "m": (1, 100000, True)}
LV = {"w": (0.15e-6, 100e-3, False), "l": (0.13e-6, 100e-6, False), "ng": (1, 100000, True), "m": (1, 100000, True)}
RES = {"w": (0.5e-6, 1e-3, False), "l": (0.5e-6, 20e-3, False), "b": (0, 1000, True), "m": (1, 100000, True)}
DEVICES = {
    "sg13_hv_nmos": (("d", "g", "s", "b"), {**HV, "l": (0.45e-6, 100e-6, False)}),
    "sg13_hv_pmos": (("d", "g", "s", "b"), {**HV, "l": (0.4e-6, 100e-6, False)}),
    "sg13_lv_nmos": (("d", "g", "s", "b"), LV),
    "sg13_lv_pmos": (("d", "g", "s", "b"), LV),
    "npn13G2": (("c", "b", "e", "bn"), {"nx": (1, 10, True)}),
    "npn13G2l": (("c", "b", "e", "bn"), {"nx": (1, 4, True), "le": (1e-6, 2.5e-6, False)}),
    "npn13G2v": (("c", "b", "e", "bn"), {"nx": (1, 4, True), "le": (1e-6, 5e-6, False)}),
    "rppd": (("1", "2", "bn"), RES),
    "rsil": (("1", "2", "bn"), {k: v for k, v in RES.items() if k != "b"}),
    "rhigh": (("1", "2", "bn"), RES),
    "cap_cmim": (("plus", "minus"), {"w": (1.14e-6, 1000e-6, False), "l": (1.14e-6, 1000e-6, False),
                                     "m": (1, 100000, True)}),
}
# Terminals that must reach the ground/vss pin: the p-substrate under every device.
SUBSTRATE = {"npn13G2": "bn", "npn13G2l": "bn", "npn13G2v": "bn", "rppd": "bn", "rsil": "bn",
             "rhigh": "bn", "sg13_hv_nmos": "b", "sg13_lv_nmos": "b"}
# Passive devices whose two active signal terminals must not be shorted together.
NON_SHORTED = {"rppd": ("1", "2"), "rsil": ("1", "2"), "rhigh": ("1", "2"), "cap_cmim": ("plus", "minus")}
PREFIX = {"a": 1e-18, "f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6, "G": 1e9,
          "T": 1e12}
IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
NUMBER = re.compile(r"^([0-9]+\.?[0-9]*|\.[0-9]+)(?:([eE][+-]?[0-9]+)|(meg|[afpnumkMGT]))?$")
RESERVED = {"include", "section", "endsection", "load", "model", "global", "ground", "subckt", "ends",
            "parameters", "control", "endc", "analysis", "sweep", "embed", "save"}
MAX_DEPTH = 32
# Names the IHP SG13G2 VACASK libraries, VACASK's builtins and the loaded device modules already define;
# a subckt of the design may not reuse them.
LIBRARY_NAMES = set("""
Rparasitic bondpad cap_cmim cap_cmomf cap_cmomf_mod cap_cmomi cap_cmomi_mod cap_rfcmim cmim_core cparasitic
dantenna darea dcorner ddnwpsub dincaparea_mod dinner_mod dinneredge_mod dinrevh_mod dinrevl_mod dinrevlside_mod
diodevdd_2kv diodevdd_4kv diodevdd_mod diodevss_2kv diodevss_4kv diodevss_mod dmain_mod doutcaparea_mod
doutcapcorner_mod dpantenna dparea dpcorner dperim dpperim dpwdnw drev_mod dsub_2kv_mod dsub_4kv_mod dsub_mod
dsubedge0_mod dsubedgexds_mod dsubw isolbox mod1_pnp nmoscl_2 nmoscl_4 nmoscl_psp nmoscl_psp_rf npn13G2 npn13G2_5t
npn13G2_NX_vbic npn13G2l npn13G2l_5t npn13G2l_NX_vbic npn13G2v npn13G2v_5t npn13G2v_NX_vbic ntap1 pnpMPA
pnpMPA_mod ptap1 res_rppd rhigh rmod_rhigh rmod_rsil rppd rsil schottky_nbl1 sg13_hv_nmos sg13_hv_pmos
sg13_hv_svaricap sg13_lv_nmos sg13_lv_pmos sg13g2_default_mod_c sg13g2_default_mod_l sg13g2_default_mod_r
sg13g2_hv_nmos_psp sg13g2_hv_nmos_psp_rf sg13g2_hv_pmos_psp sg13g2_hv_pmos_psp_rf sg13g2_lv_nmos_psp
sg13g2_lv_nmos_psp_rf sg13g2_lv_pmos_psp sg13g2_lv_pmos_psp_rf
vsource isource vcvs vccs ccvs cccs mutual
sp_resistor sp_capacitor sp_inductor sp_diode sp_bjt vbic13_5t r3_cmc psp103va psp103 psp103_nqs pspnqs103va mosvar
""".split())
# Flattened die-area and device-count budgets (counting hierarchy).
LEAF_COUNT_MAX = 100_000  # Simulation safety guard against netlist expansion exhaustion (not a design sub-budget)


def parse_value(text):
    """Return the value of a plain numeric literal with an optional SI prefix, or None."""
    match = NUMBER.match(text)
    if not match:
        return None
    value = float(match.group(1) + (match.group(2) or ""))
    prefix = match.group(3)
    if prefix == "meg":
        value *= 1e6
    elif prefix:
        value *= PREFIX[prefix]
    return value


def logical_lines(text):
    """Strip comments and join continued lines; yield (line number, statement)."""
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    pending, start = "", 0
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split("//", 1)[0].rstrip()
        if not pending:
            start = number
        if line.endswith("\\"):
            pending += line[:-1] + " "
            continue
        pending += line
        if pending.count("(") > pending.count(")"):
            pending += " "
            continue
        if pending.strip():
            yield start, pending.strip()
        pending = ""
    if pending.strip():
        yield start, pending.strip()


def parse(text):
    """Parse the netlist. Return (subcircuits, errors)."""
    subckts, errors, current = {}, [], None
    for number, statement in logical_lines(text):
        if "$" in statement or "@" in statement or '"' in statement or "'" in statement:
            errors.append(f"line {number}: '$', '@' and quotes are not allowed: {statement}")
            continue
        head = statement.split()[0]
        if head == "subckt":
            if current is not None:
                errors.append(f"line {number}: nested subckt definitions are not allowed")
                continue
            match = re.match(rf"^subckt\s+({IDENT})\s*(?:\(([^()]*)\)|((?:\s+{IDENT})*))\s*$", statement)
            if not match:
                errors.append(f"line {number}: malformed subckt line: {statement}")
                continue
            name = match.group(1)
            ports = (match.group(2) if match.group(2) is not None else match.group(3) or "").split()
            if name in subckts or name in LIBRARY_NAMES:
                errors.append(f"line {number}: subckt {name} is defined twice or reuses a name of the PDK "
                              f"libraries or the simulator")
            bad = [p for p in ports if not re.fullmatch(IDENT, p) or p in RESERVED]
            if bad or len(set(ports)) != len(ports):
                errors.append(f"line {number}: invalid or repeated port names in subckt {name}")
            current = {"ports": ports, "line": number, "instances": []}
            subckts[name] = current
            continue
        if head == "ends":
            if current is None or not re.fullmatch(rf"ends(\s+{IDENT})?", statement):
                errors.append(f"line {number}: unexpected ends")
            current = None
            continue
        if head in RESERVED:
            errors.append(f"line {number}: '{head}' statements are not allowed")
            continue
        if current is None:
            errors.append(f"line {number}: only subckt definitions may appear at the top level: {statement}")
            continue
        match = re.match(rf"^({IDENT})\s*\(([^()]*)\)\s*({IDENT})((?:\s+{IDENT}\s*=\s*\S+)*)\s*$", statement)
        if not match:
            errors.append(f"line {number}: malformed instance: {statement}")
            continue
        name, nodes, master = match.group(1), match.group(2).split(), match.group(3)
        params, seen = {}, set()
        for key, value in re.findall(rf"({IDENT})\s*=\s*(\S+)", match.group(4)):
            if key in seen:
                errors.append(f"line {number}: parameter {key} given twice on {name}")
            seen.add(key)
            parsed = parse_value(value)
            if parsed is None or not math.isfinite(parsed):
                errors.append(f"line {number}: {name}: {key}={value} is not a plain number with an optional SI prefix")
                continue
            params[key] = parsed
        bad = [n for n in nodes if not re.fullmatch(IDENT, n) or n in RESERVED]
        if bad:
            errors.append(f"line {number}: {name}: invalid node names {bad} (node 0 and quoted names are not allowed)")
        if any(name == inst[0] for inst in current["instances"]):
            errors.append(f"line {number}: instance name {name} is used twice in one subckt")
        current["instances"].append((name, nodes, master, params, number))
    if current is not None:
        errors.append("a subckt is missing its ends")
    return subckts, errors


def check_devices(subckts):
    errors = []
    for sname, sub in subckts.items():
        for name, nodes, master, params, number in sub["instances"]:
            where = f"line {number}: {sname}.{name}"
            if master in DEVICES:
                terminals, allowed = DEVICES[master]
                if len(nodes) != len(terminals):
                    errors.append(f"{where}: {master} needs {len(terminals)} nodes ({' '.join(terminals)})")
                for key, value in params.items():
                    if key not in allowed:
                        errors.append(f"{where}: parameter {key} is not allowed on {master} (allowed: {', '.join(allowed)})")
                        continue
                    low, high, integer = allowed[key]
                    if integer and value != int(value):
                        errors.append(f"{where}: {key} must be an integer")
                    if value < low * (1 - 1e-9) or value > high * (1 + 1e-9):
                        errors.append(f"{where}: {key}={value:g} is outside [{low:g}, {high:g}]")
                if master.startswith("sg13_"):
                    if "w" not in params or "l" not in params:
                        errors.append(f"{where}: MOS devices must set w and l")
                    elif "w" in params:
                        ng_val = params.get("ng", 1.0)
                        if ng_val >= 1.0 and ng_val == int(ng_val):
                            wf_min = 0.3e-6 if "_hv_" in master else 0.15e-6
                            wf = params["w"] / ng_val
                            if wf < wf_min * (1 - 1e-9):
                                errors.append(
                                    f"{where}: per-finger width w/ng={wf:g} is below PDK minimum {wf_min:g}"
                                )
                if master in ("rppd", "rsil", "rhigh", "cap_cmim") and ("w" not in params or "l" not in params):
                    errors.append(f"{where}: {master} must set w and l")
            elif master in subckts:
                if len(nodes) != len(subckts[master]["ports"]):
                    errors.append(f"{where}: subckt {master} has {len(subckts[master]['ports'])} ports")
                if params:
                    errors.append(f"{where}: subckt instances take no parameters")
            else:
                errors.append(f"{where}: {master} is not an allowed PDK cell or a subckt of this file")
    return errors


def _validate_hierarchy(subckts, top):
    """3-color memoized cycle detection, depth check (<= MAX_DEPTH), and O(N) leaf-count safety check."""
    color = {}
    memo_depth = {}
    memo_leaves = {}

    def dfs(name):
        state = color.get(name, 0)
        if state == 1:
            raise ValueError(f"subckt {name} is instantiated recursively")
        if state == 2:
            return memo_depth[name], memo_leaves[name]
        color[name] = 1
        max_child_depth = 0
        total_leaves = 0
        for _, _, master, _, _ in subckts[name]["instances"]:
            if master in DEVICES:
                total_leaves += 1
            else:
                d, cnt = dfs(master)
                if d + 1 > max_child_depth:
                    max_child_depth = d + 1
                total_leaves += cnt
            if total_leaves > LEAF_COUNT_MAX:
                raise ValueError(
                    f"total flattened leaf devices exceeds {LEAF_COUNT_MAX} (simulation resource-exhaustion guard)"
                )
        if max_child_depth > MAX_DEPTH:
            raise ValueError(f"subckt {name} exceeds maximum hierarchy depth {MAX_DEPTH}")
        color[name] = 2
        memo_depth[name] = max_child_depth
        memo_leaves[name] = total_leaves
        return max_child_depth, total_leaves

    dfs(top)


def flatten(subckts, top, prefix, portmap):
    """Return leaf PDK devices of `top` as (path, master, {terminal: node}, params)."""
    _validate_hierarchy(subckts, top)
    leaves = []

    def walk(name, path, mapping, stack):
        if len(stack) > MAX_DEPTH or name in stack:
            raise ValueError(f"subckt {name} is instantiated recursively or deeper than {MAX_DEPTH} levels")
        for inst, nodes, master, params, _ in subckts[name]["instances"]:
            resolved = [mapping.get(n, f"{path}:{n}") for n in nodes]
            if master in DEVICES:
                leaves.append((f"{path}:{inst}", master, dict(zip(DEVICES[master][0], resolved)), params))
            else:
                walk(master, f"{path}:{inst}", dict(zip(subckts[master]["ports"], resolved)), stack | {name})

    walk(top, prefix, portmap, frozenset())
    return leaves


def check_file(path, required=None):
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        return None, [f"cannot read {path}: {exc}"]
    subckts, errors = parse(text)
    errors += check_devices(subckts)
    if required:
        name, ports = required[0], required[1:]
        if name not in subckts:
            errors.append(f"subckt {name} is not defined")
        elif subckts[name]["ports"] != ports:
            errors.append(f"subckt {name} must have the ports ({' '.join(ports)}) in that order, "
                          f"found ({' '.join(subckts[name]['ports'])})")
        elif not errors:
            try:
                leaves = flatten(subckts, name, "top", {p: p for p in ports})
            except ValueError as exc:
                errors.append(str(exc))
                leaves = []
            if not leaves and not errors:
                errors.append(f"subckt {name} contains no PDK devices")
            if len(leaves) > LEAF_COUNT_MAX:
                errors.append(f"total flattened leaf devices {len(leaves)} exceeds {LEAF_COUNT_MAX}")
            area_um2 = compute_layout_area_um2(text, [(name, 1.0)])
            _la_allow, _la_ok, _la_err = evaluate_layout_area_policy(area_um2)
            if not _la_allow:
                errors.append(_la_err)
            for leaf_path, master, terminals, _ in leaves:
                pair = NON_SHORTED.get(master)
                if pair and terminals[pair[0]] == terminals[pair[1]]:
                    errors.append(f"{leaf_path} ({master}): terminals {pair[0]} and {pair[1]} are shorted "
                                  f"to the same node {terminals[pair[0]]}")
            gnd_pin = "gnd" if "gnd" in ports else ("vss" if "vss" in ports else None)
            if gnd_pin:
                for leaf_path, master, terminals, _ in leaves:
                    pin = SUBSTRATE.get(master)
                    if pin and terminals[pin] != gnd_pin:
                        errors.append(f"{leaf_path} ({master}): terminal {pin} is the p-substrate and must "
                                      f"connect to {gnd_pin}, found {terminals[pin]}")
    return subckts, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("netlist")
    parser.add_argument("--require-subcircuit", nargs="+", metavar="NAME_AND_PORTS")
    args = parser.parse_args()
    _, errors = check_file(args.netlist, args.require_subcircuit)
    for error in errors:
        print(f"ERROR: {error}")
    if errors:
        return 1
    print("OK")
    return 0


# --- Unified layout-planning area model (canonical 50T formula) ---
import sys as _la_sys
from pathlib import Path as _LaPath

AREA_MAX_UM2 = 60000.0
_LAYOUT_PDK = 'ihp'
_LAYOUT_TOPS = [('fda', 1.0)]
_LAYOUT_IS_VACASK = True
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
