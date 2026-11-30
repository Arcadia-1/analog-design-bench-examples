#!/usr/bin/env python3
"""Eligibility check for the PLL block netlist (the subset in spec/netlist-guide.md).

Usage: check_circuit.py pll_blocks.sim [--area]

Exit code 0 and "OK" when the file is eligible; otherwise one "ERROR:" line per
problem and exit code 1. --area also prints the planning-area breakdown per block.
The parser is shared with the signoff module.
"""
import argparse
import math
import re
import sys

UM = 1e-6
# name -> (terminals, {parameter: (minimum, maximum, integer)}, required parameters)
MOS = {"w": (0.23 * UM, 5000 * UM, False), "l": (0.28 * UM, 50 * UM, False), "nf": (1, 1000, True), "m": (1, 10000, True)}
FINGER = (0.23 * UM, 100 * UM)      # width of one finger, w / nf (0.22u computes just below the model bin's 0.22 um edge)
DEVICES = {
    "nfet33": (("d", "g", "s", "b"), MOS, ("w", "l")),
    "pfet33": (("d", "g", "s", "b"), MOS, ("w", "l")),
    "ppolyf_u": (("1", "2", "3"), {"r_width": (0.8 * UM, 50 * UM, False), "r_length": (1 * UM, 2000 * UM, False)},
                 ("r_width", "r_length")),
    "ppolyf_u_1k": (("1", "2", "3"), {"r_width": (1 * UM, 50 * UM, False), "r_length": (1 * UM, 2000 * UM, False)},
                    ("r_width", "r_length")),
    "ppolyf_u_3k": (("1", "2", "3"), {"r_width": (1 * UM, 50 * UM, False), "r_length": (1 * UM, 2000 * UM, False)},
                    ("r_width", "r_length")),
    "cap_mim_2f0_m2m3_noshield": (("1", "2"), {"c_width": (5 * UM, 100 * UM, False), "c_length": (5 * UM, 100 * UM, False)},
                                  ("c_width", "c_length")),
    "cap_nmos_03v3": (("1", "2"), {"c_width": (1 * UM, 100 * UM, False), "c_length": (1 * UM, 100 * UM, False)},
                      ("c_width", "c_length")),
    "cap_nmos_03v3_b": (("1", "2"), {"c_width": (1 * UM, 50 * UM, False), "c_length": (0.5 * UM, 50 * UM, False)},
                        ("c_width", "c_length")),
}
# Terminals that are the p-substrate and must reach a ground pin (vssa or vssd).
SUBSTRATE = {"nfet33": "b", "ppolyf_u": "3", "ppolyf_u_1k": "3", "ppolyf_u_3k": "3", "cap_nmos_03v3": "2"}
GROUNDS = ("vssa", "vssd")
# kit inductors (spec/inductors.md): m2 of planning area, the outer square plus a 30 um keep-out ring
INDUCTOR_AREA = {
    "ind_sym_1n0": 0.065e-6,
    "ind_sym_1n5": 0.124e-6,
    "ind_sym_2n0": 0.130e-6,
    "ind_sym_2n5": 0.067e-6,
    "ind_sym_3n0": 0.127e-6,
    "ind_sym_3n5": 0.186e-6,
    "ind_sym_4n0": 0.095e-6,
    "ind_sym_4n5": 0.128e-6,
    "ind_sym_5n5": 0.130e-6,
    "ind_sym_6n5": 0.194e-6,
    "ind_sym_8n0": 0.168e-6,
}
for _name in INDUCTOR_AREA:
    DEVICES[_name] = (("a", "b", "ct", "sub"), {}, ())
    SUBSTRATE[_name] = "sub"
AREA_MAX = 0.50e-6          # m2, planning area of the six blocks together (see area())

BLOCKS = {
    "bias_gen": "vdda vssa vddd vssd ibias rst_n pll_en pll_byp vb0 vb1 vb2 vb3",
    "pfd_cp": "vdda vssa vddd vssd ckref ckfb vctrl rst_n pll_en pll_byp vcforce vctest_en "
              "icp3 icp2 icp1 icp0 vb0 vb1 vb2 vb3 icp_mon",
    "loop_filter": "vdda vssa vddd vssd vctrl lfr2 lfr1 lfr0",
    "vco": "vdda vssa vddd vssd vctrl vcop vcon rst_n pll_en pll_byp band capb4 capb3 capb2 capb1 capb0 "
           "vb0 vb1 vb2 vb3 vtail_mon",
    "clock_path": "vdda vssa vddd vssd fref vcop vcon ckref ckfb pfd_ref_o pfd_fb_o foutp foutn "
                  "rst_n pll_en pll_byp out_en ndiv7 ndiv6 ndiv5 ndiv4 ndiv3 ndiv2 ndiv1 ndiv0 "
                  "refdiv1 refdiv0 postdiv1 postdiv0",
    "analog_test": "vdda vssa vddd vssd vctrl vctrl_test atest rst_n pll_en pll_byp vcforce vctest_en "
                   "atsel1 atsel0 icp_mon vtail_mon vb0 vb1 vb2 vb3",
}
BLOCKS = {k: v.split() for k, v in BLOCKS.items()}

PREFIX = {"a": 1e-18, "f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6, "G": 1e9,
          "T": 1e12}
IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
NUMBER = re.compile(r"^([0-9]+\.?[0-9]*|\.[0-9]+)(?:([eE][+-]?[0-9]+)|(meg|[afpnumkMGT]))?$")
RESERVED = {"include", "section", "endsection", "load", "model", "global", "ground", "subckt", "ends",
            "parameters", "control", "endc", "analysis", "sweep", "embed", "save"}
MAX_DEPTH = 8
# Names that the PDK libraries, the task kit, VACASK's builtins, the loaded device modules and the benches
# already define; a subckt of the design may not reuse them. pll_atop is the fixed top level; every bench
# defines the models v (vsource) and i (isource), and the mixed-level loop benches the model vcobeh of the
# module vco_div_beh.
LIBRARY_NAMES = set("""
pll_atop v i vcobeh vco_div_beh nfet33 pfet33 pll_l pll_k pll_ind_l pll_ind_k
nfet_03v3 pfet_03v3 nfet_03v3_dss pfet_03v3_dss nfet_05v0 pfet_05v0 nfet_06v0 pfet_06v0 nfet_06v0_dss pfet_06v0_dss
nfet_06v0_nvt nfet_10v0_asym pfet_10v0_asym bin_not_found
nplus_u pplus_u nplus_s pplus_s nwell npolyf_u ppolyf_u npolyf_s ppolyf_s ppolyf_u_1k ppolyf_u_2k ppolyf_u_1k_6p0
ppolyf_u_2k_6p0 ppolyf_u_3k rm1 rm2 rm3 rm4 tm6k tm9k tm11k tm30k efuse nplus_u_m1 nplus_u_m2 pplus_u_m1 pplus_u_m2
cap_mim_1f0fF cap_mim_1f5fF cap_mim_2f0fF
cap_mim_1f0_m2m3_noshield cap_mim_1f0_m3m4_noshield cap_mim_1f0_m4m5_noshield cap_mim_1f0_m5m6_noshield
cap_mim_1f5_m2m3_noshield cap_mim_1f5_m3m4_noshield cap_mim_1f5_m4m5_noshield cap_mim_1f5_m5m6_noshield
cap_mim_2f0_m2m3_noshield cap_mim_2f0_m3m4_noshield cap_mim_2f0_m4m5_noshield cap_mim_2f0_m5m6_noshield
cap_nmos_03v3 cap_pmos_03v3 cap_nmos_06v0 cap_pmos_06v0 cap_nmos_03v3_b cap_pmos_03v3_b cap_nmos_06v0_b cap_pmos_06v0_b
npn_00p54x02p00 npn_00p54x04p00 npn_00p54x08p00 npn_00p54x16p00 npn_05p00x05p00 npn_10p00x10p00
pnp_05p00x00p42 pnp_05p00x05p00 pnp_10p00x00p42 pnp_10p00x10p00
gf180_default_mod_c gf180_default_mod_r
vsource isource vcvs vccs ccvs cccs mutual inductor resistor capacitor
sp_resistor sp_capacitor sp_inductor sp_diode sp_bjt sp_bsim4v8
""".split()) | set(INDUCTOR_AREA)


# name prefixes the PDK libraries and the kit use for their own models and subcircuits (binned model cards such
# as nfet_03v3__8, internal elements such as ppolyf_u_1k_body): a helper subcircuit must not start with one
KIT_PREFIX = r"(nfet_|pfet_|cap_|ppolyf_|npolyf_|nplus_|pplus_|nwell|nwp|diode_|np_|pn_|npn_|pnp_|efuse|fox_|ind_|pll_|gf180_|sp_|rm\d|tm\d)"


def parse_value(text):
    """Return the value of a plain numeric literal with an optional SI prefix, or None."""
    match = NUMBER.match(text)
    if not match:
        return None
    value = float(match.group(1) + (match.group(2) or ""))
    prefix = match.group(3)  # an exponent and an SI prefix together are refused, as VACASK refuses them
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
    """Parse the netlist. Return (subcircuits, errors).

    subcircuits: {name: {"ports": [...], "line": n, "instances": [(name, nodes, master, params, line)]}}
    """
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
            if name in subckts or name in LIBRARY_NAMES or re.match(KIT_PREFIX, name) or re.search(r"__\d+$", name):
                errors.append(f"line {number}: subckt {name} is defined twice or reuses a name (or a name prefix) of the PDK "
                              f"libraries, the kit or the simulator")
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
                terminals, allowed, required = DEVICES[master]
                if len(nodes) != len(terminals):
                    errors.append(f"{where}: {master} needs {len(terminals)} nodes ({' '.join(terminals)})")
                for key, value in params.items():
                    if key not in allowed:
                        errors.append(f"{where}: parameter {key} is not allowed on {master} "
                                      f"(allowed: {', '.join(allowed) or 'none'})")
                        continue
                    low, high, integer = allowed[key]
                    if integer and value != int(value):
                        errors.append(f"{where}: {key} must be an integer")
                    if value < low * (1 - 1e-9) or value > high * (1 + 1e-9):
                        errors.append(f"{where}: {key}={value:g} is outside [{low:g}, {high:g}]")
                missing = [k for k in required if k not in params]
                if missing:
                    errors.append(f"{where}: {master} must set {' and '.join(missing)}")
                if master in ("nfet33", "pfet33") and "w" in params and params.get("nf", 1.0) >= 1:
                    finger = params["w"] / params.get("nf", 1.0)
                    if finger < FINGER[0] * (1 - 1e-9) or finger > FINGER[1] * (1 + 1e-9):
                        errors.append(f"{where}: finger width w/nf = {finger:g} is outside [{FINGER[0]:g}, {FINGER[1]:g}]")
            elif master in subckts:
                if len(nodes) != len(subckts[master]["ports"]):
                    errors.append(f"{where}: subckt {master} has {len(subckts[master]['ports'])} ports")
                if params:
                    errors.append(f"{where}: subckt instances take no parameters")
                if master in BLOCKS:
                    errors.append(f"{where}: block {master} may only be instantiated by the fixed top level")
            else:
                errors.append(f"{where}: {master} is not an allowed device or a subckt of this file")
    return errors


def flatten(subckts, top, prefix, portmap):
    """Return leaf devices of `top` as (path, master, {terminal: node}, params).

    `portmap` maps the ports of `top` to bench nodes; internal nodes are named the way
    VACASK names them in raw files (instance path joined with ':').
    """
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


def device_area(master, p):
    """Planning area of one device in m2 (spec/README.md, "Area")."""
    if master in ("nfet33", "pfet33"):
        return 3.0 * p["w"] * (p["l"] + 0.52 * UM) * p.get("m", 1.0)
    if master.startswith("ppolyf"):
        return 2.0 * (p["r_width"] + 0.5 * UM) * p["r_length"]
    if master == "cap_mim_2f0_m2m3_noshield":
        return 1.2 * p["c_width"] * p["c_length"]
    if master in ("cap_nmos_03v3", "cap_nmos_03v3_b"):
        return 1.5 * p["c_width"] * p["c_length"]
    return INDUCTOR_AREA[master]


def area(subckts):
    """Return ({block: m2}, total m2, number of inductors) for the six blocks."""
    per, inductors = {}, 0
    for block, ports in BLOCKS.items():
        leaves = flatten(subckts, block, block, {p: p for p in ports})
        per[block] = sum(device_area(m, p) for _, m, _, p in leaves)
        inductors += sum(1 for _, m, _, _ in leaves if m in INDUCTOR_AREA)
    return per, sum(per.values()), inductors


def check_netlist(path):
    """Parse and check the netlist without the area limit. Return (subcircuits, errors)."""
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        return None, [f"cannot read {path}: {exc}"]
    subckts, errors = parse(text)
    errors += check_devices(subckts)
    for block, ports in BLOCKS.items():
        if block not in subckts:
            errors.append(f"subckt {block} is not defined")
        elif subckts[block]["ports"] != ports:
            errors.append(f"subckt {block} must have the ports ({' '.join(ports)}) in that order, "
                          f"found ({' '.join(subckts[block]['ports'])})")
    if errors:
        return subckts, errors
    try:
        for block, ports in BLOCKS.items():
            leaves = flatten(subckts, block, block, {p: p for p in ports})
            if not leaves:
                errors.append(f"subckt {block} contains no devices")
            for leaf_path, master, terminals, _ in leaves:
                pin = SUBSTRATE.get(master)
                if pin and terminals[pin] not in GROUNDS:
                    errors.append(f"{leaf_path} ({master}): terminal {pin} is the p-substrate and must "
                                  f"connect to vssa or vssd, found {terminals[pin]}")
    except ValueError as exc:
        errors.append(str(exc))
    return subckts, errors


def check_file(path):
    """check_netlist() plus the planning-area limit."""
    subckts, errors = check_netlist(path)
    if not errors:
        total = area(subckts)[1]
        if total > AREA_MAX * (1 + 1e-9):
            errors.append(f"planning area {total * 1e6:.4f} mm2 exceeds {AREA_MAX * 1e6:.2f} mm2")
    return subckts, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("netlist")
    parser.add_argument("--area", action="store_true", help="print the planning-area breakdown")
    args = parser.parse_args()
    subckts, errors = check_file(args.netlist)
    for error in errors:
        print(f"ERROR: {error}")
    if errors:
        return 1
    if args.area:
        per, total, inductors = area(subckts)
        for block, value in per.items():
            print(f"{block:12s} {value * 1e6:8.4f} mm2")
        print(f"{'total':12s} {total * 1e6:8.4f} mm2  (limit {AREA_MAX * 1e6:.2f} mm2, {inductors} inductor(s))")
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
