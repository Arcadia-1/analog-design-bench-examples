#!/usr/bin/env python3
"""Pre-simulation netlist, substrate/PNP-collector, and silicon-budget checker for Sky130 CFIA.

Runs before SPICE simulation and fails closed (non-zero exit -> reward 0) on any violation.
Byte-identical between environment/starter/signoff/check_circuit.py and tests/check_circuit.py.
"""
from __future__ import annotations

import math
import re
import sys
from pathlib import Path

TOP_SUBCKT = "cfia"
TOP_PORTS = ("vdd", "vss", "vinp", "vinn", "vref", "vfb", "vout", "en")

FORBIDDEN_GLOBAL_NODES = frozenset({"0", "gnd", "gnd!", "0.0", ".0", "00"})

APPROVED_MOS = {
    "sky130_fd_pr__nfet_g5v0d10v5": {"min_l": 0.50, "is_nfet": True},
    "sky130_fd_pr__pfet_g5v0d10v5": {"min_l": 0.50, "is_nfet": False},
    "sky130_fd_pr__nfet_05v0_nvt": {"min_l": 0.90, "is_nfet": True},
    "sky130_fd_pr__nfet_03v3_nvt": {"min_l": 0.50, "is_nfet": True},
    "sky130_fd_pr__nfet_01v8": {"min_l": 0.15, "is_nfet": True},
    "sky130_fd_pr__pfet_01v8": {"min_l": 0.15, "is_nfet": False},
    "sky130_fd_pr__nfet_01v8_lvt": {"min_l": 0.15, "is_nfet": True},
    "sky130_fd_pr__pfet_01v8_lvt": {"min_l": 0.35, "is_nfet": False},
    "sky130_fd_pr__pfet_01v8_hvt": {"min_l": 0.15, "is_nfet": False},
}
APPROVED_PNP = frozenset({
    "sky130_fd_pr__pnp_05v5_w0p68l0p68",
    "sky130_fd_pr__pnp_05v5_w3p40l3p40",
})
APPROVED_RES = {
    "sky130_fd_pr__res_high_po": {"pins": 3, "head_um": 2.08},
    "sky130_fd_pr__res_xhigh_po": {"pins": 3, "head_um": 2.08},
    "sky130_fd_pr__res_generic_po": {"pins": 2, "head_um": 0.0},
}
APPROVED_MIM = frozenset({
    "sky130_fd_pr__cap_mim_m3_1",
    "sky130_fd_pr__cap_mim_m3_2",
})

ALLOWED_MOS_KEYS = frozenset({"w", "l", "nf", "m", "mult", "ad", "as", "pd", "ps"})
ALLOWED_PNP_KEYS = frozenset({"m", "mult"})
ALLOWED_RES_KEYS = frozenset({"w", "l", "m", "mult"})
ALLOWED_MIM_KEYS = frozenset({"w", "l", "m", "mult"})
ALLOWED_LOCAL_KEYS = frozenset({"m"})

MAX_MOS_AREA_UM2 = 30_000.0
MAX_RES_AREA_UM2 = 30_000.0
MAX_MIM_AREA_UM2 = 30_000.0
MAX_PNP_COUNT = 64
MAX_DEVICE_COUNT = 800
MAX_DEPTH = 32

NUM_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$", re.IGNORECASE)
INT_RE = re.compile(r"^\d+$")
FORBIDDEN_HEADER_RE = re.compile(r"[=:]|\bparams?\b", re.IGNORECASE)


def read_checked_lines(path: Path) -> list[tuple[int, str]]:
    """Split on '\\n', reject control bytes / ngspice command comments, join '+' continuations."""
    data = path.read_bytes()
    raw_lines: list[tuple[int, str]] = []
    for lineno, raw in enumerate(data.split(b"\n"), 1):
        body = raw[:-1] if raw.endswith(b"\r") else raw
        low_b = body.lstrip(b" \t").lower()
        if low_b.startswith(b"*#") or b"*ng_script" in low_b:
            raise ValueError(f"line {lineno}: ngspice control comment (*# / *ng_script) is forbidden")
        if low_b.startswith(b"*"):
            continue
        for byte in body:
            if byte != 0x09 and not (0x20 <= byte <= 0x7E):
                raise ValueError(f"line {lineno}: non-printable byte 0x{byte:02x} is forbidden")
        text = body.decode("ascii")
        text = re.split(r"(?:^|(?<=\s))\$", text.split(";", 1)[0], maxsplit=1)[0].strip()
        if not text:
            continue
        raw_lines.append((lineno, text))

    logical: list[tuple[int, str]] = []
    for lineno, text in raw_lines:
        if text.startswith("+"):
            if not logical:
                raise ValueError(f"line {lineno}: orphan '+' continuation line")
            prev_no, prev_text = logical[-1]
            logical[-1] = (prev_no, prev_text + " " + text[1:].strip())
        else:
            logical.append((lineno, text))
    return logical


def tokenize(line: str) -> list[str]:
    return re.sub(r"\s*=\s*", "=", line).split()


def parse_pos_num(tok: str, label: str, lineno: int) -> float:
    if not NUM_RE.fullmatch(tok):
        raise ValueError(f"line {lineno}: {label}={tok!r} must be a plain numeric literal in um")
    val = float(tok)
    if not math.isfinite(val) or val <= 0.0:
        raise ValueError(f"line {lineno}: {label}={tok!r} must be strictly positive")
    return val


def parse_nonneg_num(tok: str, label: str, lineno: int) -> float:
    if not NUM_RE.fullmatch(tok):
        raise ValueError(f"line {lineno}: {label}={tok!r} must be a plain numeric literal")
    val = float(tok)
    if not math.isfinite(val) or val < 0.0:
        raise ValueError(f"line {lineno}: {label}={tok!r} must be non-negative")
    return val


def parse_pos_int(tok: str, label: str, lineno: int) -> int:
    if not INT_RE.fullmatch(tok) or int(tok) < 1:
        raise ValueError(f"line {lineno}: {label}={tok!r} must be an integer >= 1")
    return int(tok)


def split_instance(words: list[str], lineno: int) -> tuple[list[str], dict[str, str]]:
    pos: list[str] = []
    kv: dict[str, str] = {}
    seen_kv = False
    for tok in words[1:]:
        low = tok.lower()
        if low in ("params:", "param:") or ":" in tok:
            raise ValueError(f"line {lineno}: forbidden token {tok!r} on instance line")
        if "=" in tok:
            seen_kv = True
            k, v = tok.split("=", 1)
            key = k.strip().lower()
            if not key or not v:
                raise ValueError(f"line {lineno}: malformed assignment {tok!r}")
            if key in kv:
                raise ValueError(f"line {lineno}: duplicate parameter {key!r}")
            kv[key] = v.strip()
        else:
            if seen_kv:
                raise ValueError(f"line {lineno}: positional token {tok!r} after key=value parameters")
            pos.append(tok)
    return pos, kv


def check_netlist(path: Path) -> dict[str, float]:
    logical = read_checked_lines(path)
    if not logical:
        raise ValueError("netlist is empty")

    subckts: dict[str, dict] = {}
    cur_name: str | None = None

    for lineno, line in logical:
        words = tokenize(line)
        head = words[0].lower()

        if head == ".subckt":
            if cur_name is not None:
                raise ValueError(f"line {lineno}: nested .subckt inside {cur_name!r} is forbidden")
            if len(words) < 3:
                raise ValueError(f"line {lineno}: malformed .subckt header: {line}")
            if FORBIDDEN_HEADER_RE.search(line):
                raise ValueError(f"line {lineno}: .subckt header parameters/tokens (=, :, param/params) are forbidden: {line}")
            name = words[1].lower()
            if name.startswith("sky130_fd_"):
                raise ValueError(f"line {lineno}: local subcircuit {name!r} may not use PDK namespace")
            if name in subckts:
                raise ValueError(f"line {lineno}: duplicate .subckt {name!r}")
            ports = [p.lower() for p in words[2:]]
            for p in ports:
                if p in FORBIDDEN_GLOBAL_NODES:
                    raise ValueError(f"line {lineno}: global ground alias {p!r} is forbidden as a port name")
            if len(set(ports)) != len(ports):
                raise ValueError(f"line {lineno}: duplicate port name in .subckt {name!r}")
            subckts[name] = {"lineno": lineno, "ports": ports, "insts": []}
            cur_name = name
        elif head == ".ends":
            if cur_name is None:
                raise ValueError(f"line {lineno}: unexpected .ends outside .subckt")
            if len(words) > 2 or (len(words) == 2 and words[1].lower() != cur_name):
                raise ValueError(f"line {lineno}: .ends name mismatch for {cur_name!r}")
            cur_name = None
        elif head.startswith("."):
            raise ValueError(f"line {lineno}: SPICE directive {words[0]!r} is forbidden")
        else:
            if cur_name is None:
                raise ValueError(f"line {lineno}: top-level element outside .subckt is forbidden: {line}")
            if not head.startswith("x"):
                raise ValueError(
                    f"line {lineno}: non-PDK primitive element {words[0]!r} is forbidden "
                    "(only approved Sky130 PDK X-instances and local subcircuits allowed)"
                )
            subckts[cur_name]["insts"].append((lineno, line, words))

    if cur_name is not None:
        raise ValueError(f"unterminated .subckt {cur_name!r}")

    if TOP_SUBCKT not in subckts:
        raise ValueError(f"required top subcircuit {TOP_SUBCKT!r} not found")
    if tuple(subckts[TOP_SUBCKT]["ports"]) != TOP_PORTS:
        raise ValueError(
            f".subckt {TOP_SUBCKT} ports must be exactly {' '.join(TOP_PORTS)}, "
            f"got {' '.join(subckts[TOP_SUBCKT]['ports'])}"
        )

    # Pass 1: 3-color cycle detection & max depth across all defined subcircuits
    color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    max_depth_memo: dict[str, int] = {}

    def dfs_graph(sc_name: str) -> int:
        c = color.get(sc_name, 0)
        if c == 1:
            raise ValueError(f"recursive subcircuit cycle involving {sc_name!r}")
        if c == 2:
            return max_depth_memo[sc_name]
        color[sc_name] = 1
        sc = subckts[sc_name]
        if not sc["insts"]:
            raise ValueError(f".subckt {sc_name!r} has no device instances")
        d = 0
        for lineno, line, words in sc["insts"]:
            pos, _ = split_instance(words, lineno)
            if len(pos) < 2:
                raise ValueError(f"line {lineno}: malformed X instance: {line}")
            for p_raw in pos[:-1]:
                if p_raw.lower() in FORBIDDEN_GLOBAL_NODES:
                    raise ValueError(
                        f"line {lineno}: global ground node {p_raw!r} is forbidden inside .subckt "
                        "(connect to top-level vss port instead)"
                    )
            target = pos[-1].lower()
            if target in subckts:
                cd = 1 + dfs_graph(target)
                if cd > d:
                    d = cd
        if d > MAX_DEPTH:
            raise ValueError(f"subcircuit nesting depth {d} exceeds limit {MAX_DEPTH} at {sc_name!r}")
        color[sc_name] = 2
        max_depth_memo[sc_name] = d
        return d

    dfs_graph(TOP_SUBCKT)

    def parse_mult(kv: dict[str, str], lineno: int) -> int:
        m = parse_pos_int(kv["m"], "m", lineno) if "m" in kv else 1
        if "mult" in kv:
            mult = parse_pos_int(kv["mult"], "mult", lineno)
            if mult != m:
                raise ValueError(f"line {lineno}: Sky130 mult={mult} must equal m={m}")
            return max(m, mult)
        return m

    # Pass 2: Memoized budget & static substrate/geometry validation (keyed by (sc_name, is_vss_port_mask))
    memo_totals: dict[tuple[str, tuple[bool, ...]], dict[str, float]] = {}

    def eval_subckt(sc_name: str, vss_flags: tuple[bool, ...]) -> dict[str, float]:
        key = (sc_name, vss_flags)
        if key in memo_totals:
            return memo_totals[key]
        sc = subckts[sc_name]
        port_is_vss = dict(zip(sc["ports"], vss_flags))
        tot = {
            "mos_um2": 0.0,
            "res_um2": 0.0,
            "mim_um2": 0.0,
            "pnp_count": 0,
            "device_count": 0,
        }

        for lineno, line, words in sc["insts"]:
            pos, kv = split_instance(words, lineno)
            pins_raw = [p.lower() for p in pos[:-1]]
            target = pos[-1].lower()
            pins_vss = [port_is_vss.get(p, False) for p in pins_raw]

            if target in APPROVED_MOS:
                spec = APPROVED_MOS[target]
                if len(pins_raw) != 4:
                    raise ValueError(f"line {lineno}: MOSFET {target} requires 4 terminals (d g s b), got {len(pins_raw)}")
                extra = set(kv) - ALLOWED_MOS_KEYS
                if extra:
                    raise ValueError(f"line {lineno}: disallowed MOSFET parameter(s) {sorted(extra)}")
                if "w" not in kv or "l" not in kv:
                    raise ValueError(f"line {lineno}: MOSFET {target} must specify explicit w and l")
                w = parse_pos_num(kv["w"], "w", lineno)
                l = parse_pos_num(kv["l"], "l", lineno)
                if w < 0.42 or w > 1200.0:
                    raise ValueError(f"line {lineno}: MOSFET w={w} out of bounds [0.42, 1200] um")
                if l < spec["min_l"] or l > 20.0:
                    raise ValueError(f"line {lineno}: MOSFET {target} l={l} out of bounds [{spec['min_l']}, 20.0] um")
                nf = parse_pos_int(kv["nf"], "nf", lineno) if "nf" in kv else 1
                if w / nf < 0.42 - 1e-9:
                    raise ValueError(f"line {lineno}: MOSFET finger width w/nf={w/nf:.3f} < 0.42 um")
                leaf_m = parse_mult(kv, lineno)
                for gk in ("ad", "as", "pd", "ps"):
                    if gk in kv:
                        parse_nonneg_num(kv[gk], gk, lineno)
                if spec["is_nfet"] and not pins_vss[3]:
                    raise ValueError(
                        f"line {lineno}: NMOS {words[0]} ({target}) bulk must flatten to top-level vss (got {pins_raw[3]!r})"
                    )
                tot["mos_um2"] += w * l * leaf_m
                tot["device_count"] += leaf_m

            elif target in APPROVED_PNP:
                if len(pins_raw) != 3:
                    raise ValueError(f"line {lineno}: vertical PNP {target} requires 3 terminals (c b e), got {len(pins_raw)}")
                if not pins_vss[0]:
                    raise ValueError(
                        f"line {lineno}: vertical PNP {words[0]} ({target}) collector (c) is the p-substrate "
                        f"and must flatten to top-level vss (got {pins_raw[0]!r})"
                    )
                extra = set(kv) - ALLOWED_PNP_KEYS
                if extra:
                    raise ValueError(f"line {lineno}: disallowed PNP parameter(s) {sorted(extra)}")
                leaf_m = parse_mult(kv, lineno)
                tot["pnp_count"] += leaf_m
                tot["device_count"] += leaf_m

            elif target in APPROVED_RES:
                spec = APPROVED_RES[target]
                if len(pins_raw) != spec["pins"]:
                    raise ValueError(f"line {lineno}: resistor {target} requires {spec['pins']} terminals, got {len(pins_raw)}")
                if pins_raw[0] == pins_raw[1]:
                    raise ValueError(f"line {lineno}: resistor {words[0]} has shorted terminals ({pins_raw[0]!r})")
                if spec["pins"] == 3 and not pins_vss[2]:
                    raise ValueError(
                        f"line {lineno}: poly resistor {words[0]} substrate terminal must flatten to vss (got {pins_raw[2]!r})"
                    )
                extra = set(kv) - ALLOWED_RES_KEYS
                if extra:
                    raise ValueError(f"line {lineno}: disallowed resistor parameter(s) {sorted(extra)}")
                if "w" not in kv or "l" not in kv:
                    raise ValueError(f"line {lineno}: resistor {target} must specify explicit w and l")
                w = parse_pos_num(kv["w"], "w", lineno)
                l = parse_pos_num(kv["l"], "l", lineno)
                if w < 0.35 or w > 100.0:
                    raise ValueError(f"line {lineno}: resistor w={w} out of bounds [0.35, 100] um")
                if l < 0.50 or l > 2000.0:
                    raise ValueError(f"line {lineno}: resistor l={l} out of bounds [0.50, 2000] um")
                leaf_m = parse_mult(kv, lineno)
                tot["res_um2"] += w * (l + spec["head_um"]) * leaf_m
                tot["device_count"] += leaf_m

            elif target in APPROVED_MIM:
                if len(pins_raw) != 2:
                    raise ValueError(f"line {lineno}: MIM capacitor {target} requires 2 terminals, got {len(pins_raw)}")
                if pins_raw[0] == pins_raw[1]:
                    raise ValueError(f"line {lineno}: MIM capacitor {words[0]} has shorted terminals ({pins_raw[0]!r})")
                extra = set(kv) - ALLOWED_MIM_KEYS
                if extra:
                    raise ValueError(f"line {lineno}: disallowed MIM parameter(s) {sorted(extra)}")
                if "w" not in kv or "l" not in kv:
                    raise ValueError(f"line {lineno}: MIM capacitor {target} must specify explicit w and l")
                w = parse_pos_num(kv["w"], "w", lineno)
                l = parse_pos_num(kv["l"], "l", lineno)
                if w < 2.0 or w > 30.0 or l < 2.0 or l > 30.0:
                    raise ValueError(f"line {lineno}: MIM geometry w={w}, l={l} out of bounds [2.0, 30.0] um")
                leaf_m = parse_mult(kv, lineno)
                tot["mim_um2"] += w * l * leaf_m
                tot["device_count"] += leaf_m

            elif target in subckts:
                child = subckts[target]
                if len(pins_raw) != len(child["ports"]):
                    raise ValueError(
                        f"line {lineno}: instance {words[0]} of {target!r} has {len(pins_raw)} pins, expected {len(child['ports'])}"
                    )
                extra = set(kv) - ALLOWED_LOCAL_KEYS
                if extra:
                    raise ValueError(f"line {lineno}: local subcircuit {target!r} allows only integer m=, got {sorted(extra)}")
                inst_m = parse_pos_int(kv["m"], "m", lineno) if "m" in kv else 1
                child_tot = eval_subckt(target, tuple(pins_vss))
                for k in tot:
                    tot[k] += child_tot[k] * inst_m

            else:
                raise ValueError(
                    f"line {lineno}: unapproved or undefined device/subcircuit {target!r} "
                    "(only approved Sky130 PDK devices and local subcircuits are allowed)"
                )

        memo_totals[key] = tot
        return tot

    top_vss_flags = tuple(p == "vss" for p in TOP_PORTS)
    return eval_subckt(TOP_SUBCKT, top_vss_flags)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(f"Usage: {argv[0]} <circuit.spi>", file=sys.stderr)
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"FAIL check_circuit: file not found: {path}", file=sys.stderr)
        return 1
    try:
        totals = check_netlist(path)
    except Exception as exc:
        print(f"FAIL check_circuit: {exc}", file=sys.stderr)
        return 1

    violations: list[str] = []
    if totals["mos_um2"] > MAX_MOS_AREA_UM2:
        violations.append(f"MOS={totals['mos_um2']:,.1f} > {MAX_MOS_AREA_UM2:,.0f} um^2")
    if totals["res_um2"] > MAX_RES_AREA_UM2:
        violations.append(f"RES={totals['res_um2']:,.1f} > {MAX_RES_AREA_UM2:,.0f} um^2")
    if totals["mim_um2"] > MAX_MIM_AREA_UM2:
        violations.append(f"MIM={totals['mim_um2']:,.1f} > {MAX_MIM_AREA_UM2:,.0f} um^2")
    if totals["pnp_count"] > MAX_PNP_COUNT:
        violations.append(f"PNP={totals['pnp_count']} > {MAX_PNP_COUNT}")
    if totals["device_count"] > MAX_DEVICE_COUNT:
        violations.append(f"DEVICES={totals['device_count']} > {MAX_DEVICE_COUNT}")

    summary = (
        f"MOS={totals['mos_um2']:,.1f}/{MAX_MOS_AREA_UM2:,.0f} um^2, "
        f"RES={totals['res_um2']:,.1f}/{MAX_RES_AREA_UM2:,.0f} um^2, "
        f"MIM={totals['mim_um2']:,.1f}/{MAX_MIM_AREA_UM2:,.0f} um^2, "
        f"PNP={totals['pnp_count']}/{MAX_PNP_COUNT}, "
        f"DEVICES={totals['device_count']}/{MAX_DEVICE_COUNT}"
    )
    if violations:
        print(f"FAIL check_circuit: {'; '.join(violations)} ({summary})", file=sys.stderr)
        return 1
    print(f"PASS check_circuit: {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
