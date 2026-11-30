#!/usr/bin/env python3
"""Make the passive devices of the VACASK-converted GF180MCU library usable.

In the converted library every resistor and capacitor subcircuit declares its
size as `parameters r_length=l` / `parameters c_width=w`. `l` and `w` are not
defined anywhere, and a parameter whose default is an expression is a dependent
parameter in VACASK, which an instance cannot set. This script copies
res_*.lib, mimcap_*.lib and moscap_*.lib and replaces those four declarations
by plain defaults, so that `r_width`, `r_length`, `c_width`, `c_length` become
ordinary instance parameters. A few resistor subcircuits also use the ngspice
name `temper` for the temperature inside a `parameters` expression; VACASK
calls it `$temp` (the other resistors in the same file already use it), so that
name is replaced there.

The MOS capacitors (moscap_*.lib) were converted to an ordinary capacitor whose
value contains v(1,2), which VACASK rejects ("Function 'v' not found"). ngspice
treats `C='f(v)'` as an incremental capacitance, i = f(v) * dv/dt. The script
rewrites each of them as a behavioural charge source with the integral of the
same expression: for C = K*L*W*(c1 + c2*tanh(c3*v + c4)) the charge is
Q = K*L*W*(c1*v + c2/c3*ln(cosh(c3*v + c4))), with ln(cosh(x)) written in the
overflow-safe form |x| + ln(1 + exp(-2|x|)). The poly resistors whose flicker-noise
exponent af is not an integer (ppolyf_u, npolyf_*, ppolyf_s) get kf = 0, af = 1:
VACASK evaluates their flicker noise as kf * pow(i, af), which is NaN for a negative
current. Nothing else is changed.

It also writes design_mm.lib, a copy of design.lib with sw_stat_mismatch=1
(device mismatch on), for Monte Carlo benches.

usage: patch_passives.py <pdk models dir> <output dir>
"""
import glob, os, re, sys

src, dst = sys.argv[1], sys.argv[2]
os.makedirs(dst, exist_ok=True)
pat = re.compile(r"^parameters (r_length|r_width|c_length|c_width)=(l|w)\s*$")
total = 0
for path in sorted(glob.glob(os.path.join(src, "*.lib"))):
    name = os.path.basename(path)
    if not name.startswith(("res_", "mimcap_", "moscap_")):
        continue
    out, n = [], 0
    for line in open(path):
        m = pat.match(line)
        if m:
            out.append("parameters %s=10u\n" % m.group(1))
            n += 1
        elif line.startswith("parameters ") and re.search(r"\btemper\b", line):
            out.append(re.sub(r"\btemper\b", "$temp", line))
            n += 1
        else:
            out.append(line)
    text = "".join(out)
    if name.startswith("res_"):
        # VACASK's resistor evaluates the flicker noise as kf * pow(i, af): for a non-integer af (1.684, 1.79: the
        # unsalicided poly resistors) a negative current gives NaN and the transient aborts. Their flicker noise is
        # switched off (kf = 0, af = 1); thermal noise is kept.
        text, k = re.subn(r"\baf=(\d+\.\d*[1-9]\d*) kf=([0-9.eE+-]+)", "af=1 kf=0", text)
        n += k
    if name.startswith("moscap_"):
        cap = re.compile(r"c_moscap \(1 2\) gf180_default_mod_c \(\s*"
                         r"c=(\w+)\*c_length\*c_width\*\(cvar1\+cvar2\*tanh\(cvar3\*v\(1,2\)\+cvar4\)\)\s*"
                         r"dtemp=dtemp\s*\)")
        x = "(cvar3*v(1,2)+cvar4)"
        rep = ("c_moscap (1 2) (\n"
               "  expr=\\1*c_length*c_width*(cvar1*v(1,2)+cvar2/cvar3*(abs%s+ln(1+exp(-2*abs%s))))\n"
               "  declarations=\"real q;\"\n"
               "  evaluation=\"q = #expr#; I(br) <+ ddt(q);\"\n"
               ")") % (x, x)
        text, k = cap.subn(rep, text)
        n += k
    open(os.path.join(dst, name), "w").write(text)
    total += n
    print("%-16s %d declarations patched" % (name, n))
# design_mm.lib: the PDK's design.lib with the device-mismatch switch on, for Monte Carlo benches
text = open(os.path.join(src, "design.lib")).read()
assert "parameters sw_stat_mismatch=0" in text
open(os.path.join(dst, "design_mm.lib"), "w").write(text.replace("parameters sw_stat_mismatch=0", "parameters sw_stat_mismatch=1"))
print("total", total, "+ design_mm.lib")
