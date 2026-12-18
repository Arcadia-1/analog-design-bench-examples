#!/usr/bin/env python3
"""Eligibility check for an IHP SG13G2 VACASK netlist (the subset in spec/netlist-guide.md).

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
MIM_AREA_MAX = 60000e-12       # 60,000 um^2 (~90 pF MIM capacitance)
MOS_AREA_MAX = 50000e-12       # 50,000 um^2 total MOS gate area (prevents MOSCAP exploits)
RES_AREA_MAX = 50000e-12       # 50,000 um^2 total resistor body area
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
import math
from pathlib import Path as _LaPath

AREA_MAX_UM2 = 60000.0
_LAYOUT_PDK = 'ihp'
_LAYOUT_TOPS = [('fda', 1.0)]
_LAYOUT_IS_VACASK = True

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
