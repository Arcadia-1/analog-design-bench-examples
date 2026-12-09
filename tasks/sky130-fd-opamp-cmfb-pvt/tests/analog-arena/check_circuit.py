#!/usr/bin/env python3
"""Check that a circuit uses approved PDK and ideal elements."""

import argparse
from fnmatch import fnmatchcase
import json
import math
import os
import re
from pathlib import Path


IDEAL_ELEMENTS = {"R", "C", "L", "K"}
ALLOWED_DIRECTIVES = {".subckt", ".ends"}
SOURCE_PDK_LIST = Path(__file__).with_name("sky130_pdk_subcircuits.txt")
SOURCE_MOS_GEOMETRY = Path(__file__).with_name("sky130_mos_geometry.json")
NUMBER_RE = re.compile(
    r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?[a-z]*$",
    re.IGNORECASE,
)
SCALE_FACTORS = {
    "t": 1e12,
    "g": 1e9,
    "meg": 1e6,
    "k": 1e3,
    "m": 1e-3,
    "u": 1e-6,
    "n": 1e-9,
    "p": 1e-12,
    "f": 1e-15,
    "mil": 25.4e-6,
}
POSITIVE_PARAMETERS = {"l", "w", "nf", "m", "mult", "mf"}
NONNEGATIVE_PARAMETERS = {"ad", "as", "pd", "ps"}
INTEGER_PARAMETERS = {"nf", "m", "mult", "mf"}
# Published minimum lengths in SKY130_NETLIST_GUIDE.md are eligibility limits,
# independent of ngspice's tolerance when searching model bins.
# A local subcircuit may not take a name in the PDK's namespace: a task rule (or a reader) that
# recognises PDK devices by name would take it for a transistor and never look inside it.
PDK_NAMESPACE_PREFIX = "sky130_fd_"
MOS_TARGET_RE = re.compile(r"^sky130_fd_pr__(?:esd_|rf_|special_)?[np]fet_", re.IGNORECASE)
# The only instance parameters a PDK MOS line may carry. Anything else (delvto, mulu0, nrd, nrs, sa,
# sb, mc_mm_switch, ...) either changes the device outside its model or is silently ignored.
MOS_INSTANCE_PARAMETERS = {"w", "l", "nf", "m", "mult", "ad", "as", "pd", "ps"}
# Explicit junction geometry is allowed up to what one diffusion of the device's width occupies
# (about 2x the wrappers' default 0.29 um diffusion length), so it can describe a real layout but
# cannot add junction capacitance outside a task's capacitor budget. Units are the wrappers' um / um^2.
MOS_MAX_DIFFUSION_LENGTH_UM = 0.6
PUBLIC_MOS_MIN_LENGTH_UM = {
    "sky130_fd_pr__nfet_01v8": 0.15,
    "sky130_fd_pr__pfet_01v8": 0.15,
    "sky130_fd_pr__nfet_01v8_lvt": 0.15,
    "sky130_fd_pr__pfet_01v8_lvt": 0.35,
    "sky130_fd_pr__nfet_g5v0d10v5": 0.5,
    "sky130_fd_pr__pfet_g5v0d10v5": 0.5,
}
# Opt-in Sky130 PDK passive geometry bounds (--enforce-sky130-passive-geometry).
SKY130_MIM_MIN_UM = 2.0
SKY130_MIM_MAX_UM = 30.0
SKY130_POLY_RES_MIN_W_UM = 0.35
SKY130_POLY_RES_MAX_W_UM = 100.0
SKY130_POLY_RES_MIN_L_UM = 0.5
SKY130_POLY_RES_MAX_L_UM = 2000.0


def circuit_lines(path: Path) -> list[str]:
    """Split the file only at `\\n`, as ngspice does, after refusing any other control byte.

    Python's str.splitlines() also breaks at `\\r`, `\\x0b`, `\\x0c`, `\\x1c`-`\\x1e`, `\\x85` and
    U+2028/U+2029, where ngspice does not, so a parameter after such a character would be seen
    by ngspice but not by this checker. Outside whole-line `*` comments (which ngspice skips to
    the next `\\n`), only printable ASCII, tab and a `\\r` directly before `\\n` are accepted.
    """
    data = path.read_bytes()
    for number, raw in enumerate(data.split(b"\n"), 1):
        body = raw[:-1] if raw.endswith(b"\r") else raw
        stripped = body.lstrip(b" 	").lower()
        if stripped.startswith(b"*#") or stripped.startswith(b"*ng_script"):
            # ngspice does not skip these as comments: it runs a `*#` line as a control
            # command (e.g. `*# alter`) and treats `*ng_script` as a control script.
            print(f"{path}:{number}: `*#` and `*ng_script` lines are control commands to ngspice, not comments")
            raise SystemExit(1)
        if stripped.startswith(b"*"):
            continue
        for byte in body:
            if byte != 0x09 and not 0x20 <= byte <= 0x7E:
                print(
                    f"{path}:{number}: byte 0x{byte:02x} is not allowed "
                    "(use printable ASCII, tabs and plain line ends)"
                )
                raise SystemExit(1)
    text = data.decode("utf-8", errors="replace")
    return [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]


def logical_lines(path: Path):
    lines = []
    last = None  # index of the last line a continuation can extend
    for number, raw in enumerate(circuit_lines(path), 1):
        # ngspice ends a line at `;`, but `$` starts a comment only at the start
        # of a line or after whitespace; a `$` glued to a word stays part of it
        # (and then fails the numeric checks), so it cannot hide parameters.
        text = re.split(r"(?:^|(?<=\s))\$", raw.split(";", 1)[0], maxsplit=1)[0].strip()
        if text.startswith("+") and last is not None:
            # ngspice skips comment and blank lines between a line and its
            # continuation, so the continuation extends the last real line.
            lines[last] = (lines[last][0], f"{lines[last][1]} {text[1:].strip()}")
        else:
            lines.append((number, text))
            if text and not text.startswith("*"):
                last = len(lines) - 1
    return lines


def spice_words(text: str) -> list[str]:
    """Tokenize numeric assignments with SPICE's optional surrounding space."""
    return re.sub(r"\s*=\s*", "=", text).split()


def positional_words(words: list[str]) -> list[str]:
    result = []
    for word in words:
        if word.lower() == "params:" or "=" in word:
            break
        result.append(word)
    return result


def x_target(text: str) -> str:
    positional = positional_words(spice_words(text)[1:])
    return positional[-1].lower() if positional else ""


def pdk_interfaces(path: Path) -> dict[str, list[str] | None]:
    """Read approved names and optional formal pins from the pinned PDK list."""
    interfaces = {}
    for raw in path.read_text().splitlines():
        words = raw.split("#", 1)[0].lower().split()
        if words:
            interfaces[words[0]] = words[1:] or None
    return interfaces


def expand_pdk_policy(patterns: list[str], approved: set[str]) -> set[str]:
    """Expand task policy patterns only against the pinned approved names."""
    selected = set()
    for pattern in patterns:
        matches = {name for name in approved if fnmatchcase(name, pattern)}
        if not matches:
            raise ValueError(f"no approved PDK subcircuit matches policy pattern {pattern!r}")
        selected.update(matches)
    return selected


def spice_number(token: str) -> float | None:
    """Parse a finite SPICE numeric literal without evaluating expressions."""
    value = token.strip().lower()
    if not NUMBER_RE.fullmatch(value):
        return None
    match = re.match(
        r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)([a-z]*)$",
        value,
    )
    if match is None:
        return None
    number_text, suffix = match.groups()
    scale = 1.0
    matched_suffix = not suffix
    for prefix in ("meg", "mil", "t", "g", "k", "m", "u", "n", "p", "f"):
        if suffix.startswith(prefix):
            scale = SCALE_FACTORS[prefix]
            matched_suffix = True
            break
    if not matched_suffix:
        return None
    try:
        number = float(number_text) * scale
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def assignment_violations(words: list[str]) -> list[str]:
    violations = []
    for word in words:
        if "=" not in word:
            continue
        name, value_text = word.split("=", 1)
        name = name.lower()
        value = spice_number(value_text)
        if not name or value is None:
            violations.append(f"parameter {word} is not a finite numeric literal")
        elif name in POSITIVE_PARAMETERS and value <= 0:
            violations.append(f"parameter {name} must be positive")
        elif name in NONNEGATIVE_PARAMETERS and value < 0:
            violations.append(f"parameter {name} must be non-negative")
    return violations


def ideal_instance_violations(kind: str, words: list[str]) -> list[str]:
    """An ideal R, C or L is its literal value, optionally times an integer m >= 1.

    ngspice also takes instance parameters that make the element differ between analyses or conditions (`ac=` is
    a value used only in AC and noise analysis; `tc1`, `tc2`, `dtemp`, `scale`, `noisy`, `ic` and the rest change
    it with temperature, noise or initial state), so any other word after the value is refused.
    """
    violations = []
    for word in words:
        name, _, value = word.partition("=")
        if name.strip().lower() == "m" and re.fullmatch(r"[1-9]\d*", value.strip()):
            continue
        violations.append(f"ideal {kind} takes only a literal value and an integer m=<n>; {word} is not allowed")
    return violations


def assignments(words: list[str]) -> dict[str, float]:
    result = {}
    for word in words:
        if "=" not in word:
            continue
        name, value_text = word.split("=", 1)
        value = spice_number(value_text)
        if name and value is not None:
            result[name.lower()] = value
    return result


def multiplicity_violations(words: list[str]) -> list[str]:
    """m, mult, nf and mf on any X line must be whole numbers >= 1 (ngspice multiplies by the value)."""
    parameters = assignments(words)
    return [
        f"parameter {name} must be an integer >= 1"
        for name in sorted(INTEGER_PARAMETERS & parameters.keys())
        if not (parameters[name].is_integer() and parameters[name] >= 1)
    ]


def mos_instance_violations(target: str, words: list[str]) -> list[str]:
    """A PDK MOS line takes only w, l, nf, m, mult and junction geometry bounded by its width."""
    if not MOS_TARGET_RE.match(target):
        return []
    violations = []
    for word in words:
        if "=" not in word:
            continue
        name = word.split("=", 1)[0].lower()
        if name not in MOS_INSTANCE_PARAMETERS:
            violations.append(f"parameter {name} is not allowed on a PDK MOS device (only w, l, nf, m, mult, ad, as, pd, ps)")
    parameters = assignments(words)
    width = parameters.get("w")
    junction = {name: parameters[name] for name in ("ad", "as", "pd", "ps") if name in parameters}
    if junction and width is None:
        violations.append("explicit ad/as/pd/ps on a PDK MOS device need an explicit w")
    elif junction:
        area_limit = width * MOS_MAX_DIFFUSION_LENGTH_UM
        perimeter_limit = 2 * (width + MOS_MAX_DIFFUSION_LENGTH_UM)
        for name, value in junction.items():
            limit = area_limit if name in ("ad", "as") else perimeter_limit
            if value > limit * (1 + 1e-9):
                violations.append(
                    f"{name}={value:g} exceeds {limit:g} for w={width:g} "
                    f"(junction geometry is limited to a {MOS_MAX_DIFFUSION_LENGTH_UM:g} um diffusion)"
                )
    return violations


def ngspice_in_range(value: float, lower: float, upper: float) -> bool:
    """ngspice-46 INPgetModBin's metre-based comparison, including its tolerance."""
    return abs(value - lower) < 1e-9 or abs(value - upper) < 1e-9 or lower < value < upper


def matches_mos_bin(length_m: float, width_m: float, bins: list[dict]) -> bool:
    return any(
        ngspice_in_range(length_m, float(bounds["lmin"]), float(bounds["lmax"]))
        and ngspice_in_range(width_m, float(bounds["wmin"]), float(bounds["wmax"]))
        for bounds in bins
    )


def sky130_passive_geometry_violations(text: str) -> list[str]:
    """Check opt-in Sky130 PDK MIM capacitor and poly resistor geometry bounds (um)."""
    target = x_target(text)
    parameters = assignments(spice_words(text)[1:])
    violations = []
    if target.startswith("sky130_fd_pr__cap_mim_"):
        w = parameters.get("w", 2.0)
        l = parameters.get("l", 2.0)
        if not (SKY130_MIM_MIN_UM <= w <= SKY130_MIM_MAX_UM):
            violations.append(
                f"{target} w={w:g}um is outside modeled MIM range "
                f"[{SKY130_MIM_MIN_UM:g}, {SKY130_MIM_MAX_UM:g}]um"
            )
        if not (SKY130_MIM_MIN_UM <= l <= SKY130_MIM_MAX_UM):
            violations.append(
                f"{target} l={l:g}um is outside modeled MIM range "
                f"[{SKY130_MIM_MIN_UM:g}, {SKY130_MIM_MAX_UM:g}]um"
            )
    elif target.startswith("sky130_fd_pr__res_") and "_po" in target:
        w = parameters.get("w", 1.0)
        l = parameters.get("l", 1.0)
        if not (SKY130_POLY_RES_MIN_W_UM <= w <= SKY130_POLY_RES_MAX_W_UM):
            violations.append(
                f"{target} w={w:g}um is outside modeled poly-resistor width range "
                f"[{SKY130_POLY_RES_MIN_W_UM:g}, {SKY130_POLY_RES_MAX_W_UM:g}]um"
            )
        if not (SKY130_POLY_RES_MIN_L_UM <= l <= SKY130_POLY_RES_MAX_L_UM):
            violations.append(
                f"{target} l={l:g}um is outside modeled poly-resistor length range "
                f"[{SKY130_POLY_RES_MIN_L_UM:g}, {SKY130_POLY_RES_MAX_L_UM:g}]um"
            )
    return violations


def sky130_geometry_violations(
    text: str,
    geometry: dict,
    *,
    per_finger_width: bool = False,
) -> list[str]:
    target = x_target(text)
    parameters = assignments(spice_words(text)[1:])
    violations = []  # integral multiplicities are checked on every X line by multiplicity_violations
    if wrapper := geometry["wrappers"].get(target):
        dimensions = {**wrapper["defaults"], **parameters}
        length, width, fingers = (dimensions[name] for name in ("l", "w", "nf"))
        minimum_length = PUBLIC_MOS_MIN_LENGTH_UM.get(target)
        if minimum_length is not None and length < minimum_length:
            violations.append(
                f"{target} l={length:g}um is below published minimum l={minimum_length:g}um"
            )
        if length > 0 and width > 0 and fingers > 0:
            # Under ngbehavior=hsa (opt-in --sky130-per-finger-width), BSIM4
            # INPgetModBin selects the model bin by per-finger width w/nf.
            # Without compatibility mode or wnflag, it uses total W.
            bin_width = width / fingers if per_finger_width else width
            bins = geometry["model_bins"][wrapper["model"]]
            if not matches_mos_bin(length * 1e-6, bin_width * 1e-6, bins):
                if per_finger_width:
                    violations.append(
                        f"{target} l={length:g}um w={width:g}um nf={fingers:g} "
                        f"(w/nf={bin_width:g}um) is outside modeled range; "
                        f"no matching {wrapper['model']} bin"
                    )
                else:
                    violations.append(
                        f"{target} l={length:g}um w={width:g}um is outside modeled range; "
                        f"no matching {wrapper['model']} bin"
                    )
    if target.startswith("sky130_fd_pr__cap_mim_") and "mf" in parameters:
        violations.append(
            f"{target} continuous wrapper does not declare mf; "
            "mult affects mismatch, not nominal capacitance"
        )
    return violations


def required_interface_violation(
    lines: list[tuple[int, str]],
    required: list[str] | None,
) -> tuple[int, str, str] | None:
    if not required:
        return None
    expected_name, *expected_pins = (word.lower() for word in required)
    for number, text in lines:
        words = spice_words(text)
        if len(words) < 2 or words[0].lower() != ".subckt":
            continue
        if words[1].lower() != expected_name:
            continue
        pins = [word.lower() for word in positional_words(words[2:])]
        if pins == expected_pins:
            return None
        return (
            number,
            f"required subcircuit {expected_name} has pins {' '.join(pins) or '?'}; "
            f"expected {' '.join(expected_pins)}",
            text,
        )
    return (0, f"required subcircuit {expected_name} not found", expected_name)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("circuit", type=Path)
    parser.add_argument('--passive-expressions', action='store_true',
                        help='opt-in RLC-only constant expressions and local parameters; no PDK or sources')
    parser.add_argument(
        "--allow-ideal",
        nargs="*",
        choices=sorted(IDEAL_ELEMENTS),
        default=(),
        metavar="ELEMENT",
    )
    parser.add_argument(
        "--require-subcircuit",
        nargs="+",
        metavar=("NAME", "PIN"),
        help="require an exact public top-level subcircuit name and pin order",
    )
    parser.add_argument(
        "--enforce-sky130-geometry",
        action="store_true",
        help="enforce known modeled MOS ranges and integral multiplicities",
    )
    parser.add_argument(
        "--sky130-per-finger-width",
        action="store_true",
        help="check SKY130 MOS model bins against per-finger width w/nf (ngbehavior=hsa)",
    )
    parser.add_argument(
        "--enforce-sky130-passive-geometry",
        action="store_true",
        help="enforce Sky130 PDK MIM cap (2..30um) and poly resistor (w<=100um, l<=2000um) geometry bounds",
    )
    pdk_policy = parser.add_mutually_exclusive_group()
    pdk_policy.add_argument(
        "--allow-pdk",
        nargs="+",
        type=str.lower,
        metavar="PATTERN",
        help="allow only approved PDK names matching these fnmatch patterns",
    )
    pdk_policy.add_argument(
        "--disallow-pdk",
        nargs="+",
        type=str.lower,
        default=(),
        metavar="PATTERN",
        help="exclude approved PDK names matching these published fnmatch patterns",
    )
    args = parser.parse_args()

    if args.passive_expressions:
        from passive_expressions import validate_passive
        if set(args.allow_ideal) != {'R','L','C'} or args.allow_pdk or args.disallow_pdk:
            parser.error('passive expressions require exactly --allow-ideal R L C and no PDK policy')
        try:
            validate_passive(logical_lines(args.circuit), args.require_subcircuit, spice_number)
        except (ValueError, SyntaxError, OverflowError, ZeroDivisionError, TypeError, RecursionError) as error:
            print(f'{args.circuit}: passive eligibility failed: {error}')
            return 1
        print(f'{args.circuit}: netlist check passed (constant RLC expressions)')
        return 0

    pdk_list = Path(os.environ.get("SKY130_PDK_SUBCIRCUITS", SOURCE_PDK_LIST))
    pdk_pins = pdk_interfaces(pdk_list)
    pdk_subcircuits = set(pdk_pins)
    try:
        allowed_pdk = (
            expand_pdk_policy(args.allow_pdk, pdk_subcircuits)
            if args.allow_pdk is not None
            else pdk_subcircuits - expand_pdk_policy(args.disallow_pdk, pdk_subcircuits)
        )
    except ValueError as error:
        parser.error(str(error))
    geometry = None
    if args.enforce_sky130_geometry:
        geometry_path = Path(os.environ.get("SKY130_MOS_GEOMETRY", SOURCE_MOS_GEOMETRY))
        try:
            geometry = json.loads(geometry_path.read_text())
        except (OSError, ValueError) as error:
            parser.error(f"cannot load pinned MOS geometry: {error}")
    lines = logical_lines(args.circuit)
    local_pins = {
        words[1].lower(): positional_words(words[2:])
        for _, text in lines
        if len(words := spice_words(text)) > 1 and words[0].lower() == ".subckt"
    }
    local_subcircuits = set(local_pins)
    allowed_elements = {"X", *args.allow_ideal}
    local_references = {name: set() for name in local_subcircuits}
    has_leaf = {name: False for name in local_subcircuits}
    inductors = {name: set() for name in local_subcircuits}
    couplings = []
    violations = []
    current_subcircuit = None
    seen_subcircuits = set()

    for name in sorted(local_subcircuits & pdk_subcircuits):
        violations.append((0, f"local subcircuit shadows PDK name {name}", name))
    for name in sorted(local_subcircuits - pdk_subcircuits):
        if name.startswith(PDK_NAMESPACE_PREFIX):
            violations.append((0, f"local subcircuit name {name} is in the PDK namespace {PDK_NAMESPACE_PREFIX}*", name))

    for number, text in lines:
        if not text or text[0] in "*;":
            continue
        if text.startswith("."):
            words = spice_words(text)
            directive = words[0].lower()
            if directive not in ALLOWED_DIRECTIVES:
                violations.append((number, f"disallowed directive {directive}", text))
            elif directive == ".subckt":
                if len(words) < 2:
                    violations.append((number, "malformed .subckt", text))
                elif current_subcircuit is not None:
                    violations.append((number, "nested .subckt", text))
                elif words[1].lower() in seen_subcircuits:
                    violations.append((number, "duplicate .subckt", text))
                else:
                    current_subcircuit = words[1].lower()
                    seen_subcircuits.add(current_subcircuit)
                    for reason in assignment_violations(words[2:]):
                        violations.append((number, reason, text))
            elif current_subcircuit is None:
                violations.append((number, ".ends outside subcircuit", text))
            else:
                if len(words) > 1 and words[1].lower() != current_subcircuit:
                    violations.append((number, ".ends name does not match .subckt", text))
                current_subcircuit = None
            continue
        kind = text[0].upper()
        if current_subcircuit is None:
            violations.append((number, "element outside subcircuit", text))
        if kind not in allowed_elements:
            violations.append((number, f"disallowed {kind}", text))
        elif kind == "X":
            words = spice_words(text)
            positional = positional_words(words[1:])
            target = positional[-1].lower() if positional else ""
            for reason in assignment_violations(words[1:]):
                violations.append((number, reason, text))
            for reason in multiplicity_violations(words[1:]):
                violations.append((number, reason, text))
            if target in pdk_subcircuits:
                for reason in mos_instance_violations(target, words[1:]):
                    violations.append((number, reason, text))
            if args.enforce_sky130_geometry:
                for reason in sky130_geometry_violations(
                    text,
                    geometry,
                    per_finger_width=args.sky130_per_finger_width,
                ):
                    violations.append((number, reason, text))
            if args.enforce_sky130_passive_geometry:
                for reason in sky130_passive_geometry_violations(text):
                    violations.append((number, reason, text))
            pins = local_pins.get(target, pdk_pins.get(target))
            if pins is not None:
                expected = len(pins)
                actual = len(positional) - 1
                if actual != expected:
                    violations.append((
                        number,
                        f"subcircuit {target} expects {expected} pins, got {actual}",
                        text,
                    ))
            if target in local_subcircuits:
                if current_subcircuit:
                    local_references[current_subcircuit].add(target)
            elif target in pdk_subcircuits:
                if target not in allowed_pdk:
                    violations.append((number, f"disallowed PDK subcircuit {target}", text))
                values = assignments(words[1:])
                if "mult" in values and values["mult"] != values.get("m", 1.0):
                    # The Sky130 wrappers divide the mismatch spread by sqrt(mult) without multiplying the device,
                    # so a mult other than the instance's m would hide mismatch for free.
                    violations.append((number, "mult on a PDK device must equal its m (default 1)", text))
                if current_subcircuit:
                    has_leaf[current_subcircuit] = True
            else:
                violations.append((number, f"unknown subcircuit {target or '?'}", text))
        else:
            words = spice_words(text)
            if len(words) < 4:
                violations.append((number, f"malformed {kind}", text))
            else:
                value = spice_number(words[3])
                if value is None:
                    violations.append((number, f"{kind} value is not a finite numeric literal", text))
                elif kind == "K" and not -1.0 <= value <= 1.0:
                    violations.append((number, "K value must be between -1 and 1", text))
                elif kind != "K" and value <= 0:
                    violations.append((number, f"{kind} value must be positive", text))
                for reason in assignment_violations(words[4:]):
                    violations.append((number, reason, text))
                if kind in "RCL":
                    for reason in ideal_instance_violations(kind, words[4:]):
                        violations.append((number, reason, text))
            if current_subcircuit and kind == "L":
                inductors[current_subcircuit].add(words[0].lower())
            elif current_subcircuit and kind == "K" and len(words) >= 4:
                couplings.append((number, text, current_subcircuit, words[1].lower(), words[2].lower()))
            if current_subcircuit and kind != "K":
                has_leaf[current_subcircuit] = True

    if current_subcircuit is not None:
        violations.append((0, f"subcircuit {current_subcircuit} is missing .ends", current_subcircuit))

    if interface_violation := required_interface_violation(lines, args.require_subcircuit):
        violations.append(interface_violation)

    for number, text, subcircuit, first, second in couplings:
        missing = [name for name in (first, second) if name not in inductors[subcircuit]]
        if missing:
            violations.append((number, f"K references unknown inductor {missing[0]}", text))

    resolved = {}

    def resolves(name: str, visiting=frozenset()) -> bool:
        if name in resolved:
            return resolved[name]
        if name in visiting:
            return False
        children_resolve = all(
            resolves(child, visiting | {name})
            for child in local_references[name]
        )
        resolved[name] = children_resolve and (
            has_leaf[name] or bool(local_references[name])
        )
        return resolved[name]

    for name in sorted(local_subcircuits):
        if not resolves(name):
            violations.append((0, f"subcircuit {name} has no approved leaf", name))

    for number, reason, text in violations:
        location = f"{args.circuit}:{number}" if number else str(args.circuit)
        print(f"{location}: {reason}: {text}")
    if violations:
        return 1
    print(f"{args.circuit}: netlist check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
