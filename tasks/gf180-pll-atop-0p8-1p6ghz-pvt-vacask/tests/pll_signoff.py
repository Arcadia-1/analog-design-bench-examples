"""Measurements for the GF180MCU PLL task (numpy only): VACASK runner, benches, loop model.

Every function that simulates takes the path of the design file (pll_blocks.sim) and a work
folder, and returns a dict of plain numbers. Results are cached in the work folder by the hash
of the bench and of the design, so a second call with unchanged inputs costs nothing.
"""
import glob, hashlib, json, math, os, re, shutil, signal, subprocess, sys, tempfile, threading, time
import numpy as np

sys.path.insert(0, "/usr/lib/vacask/python")
try:
    from rawfile import rawread
except ImportError:                     # outside the tool image only the model functions work
    rawread = None

HERE = os.path.dirname(os.path.abspath(__file__))
_SPAWN = threading.Lock()         # one thread starts a process at a time (concurrent forks hang under CPU emulation)


def _run(cmd, cwd, timeout=None, env=None):
    """subprocess.run(capture_output=True, text=True) with the process started under _SPAWN."""
    with _SPAWN:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                             start_new_session=True)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.communicate()
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def _compile(va, osdi, cwd):
    p = _run(["openvaf-r", "-o", osdi, va], cwd)
    if p.returncode != 0:
        raise RuntimeError("openvaf-r failed on %s:\n%s" % (va, (p.stdout + p.stderr)[-1500:]))
KIT_RC = [p for p in ("/opt/pllkit/.vacaskrc.toml", "/work/kit/.vacaskrc.toml") if os.path.exists(p)]
if not hasattr(np, "trapezoid"):
    np.trapezoid = np.trapz

CORNERS = {              # name: (MOS corner, temperature C, supply V)
    "TT": ("tt", 27, 3.3),
    "SLOW-HOT": ("ss", 125, 3.0),
    "SLOW-COLD": ("ss", -40, 3.0),
    "FAST-COLD": ("ff", -40, 3.6),
    "FAST-HOT": ("ff", 125, 3.6),
}
PASSIVE = {"tt": "tt", "ff": "ff", "ss": "ss", "fs": "tt", "sf": "tt"}
VLO, VMID, VHI = 0.8, 1.65, 2.5          # vctrl window and its centre
FPOINTS = {              # name: (FREF Hz, R, N, P)
    "F01": (40e6, 1, 32, 1), "F02": (80e6, 1, 10, 1), "F03": (40e6, 1, 25, 1), "F04": (80e6, 1, 15, 1),
    "F05": (40e6, 1, 35, 1), "F06": (80e6, 1, 20, 1), "F07": (40e6, 1, 32, 2), "F08": (40e6, 1, 32, 4),
    "F09": (80e6, 1, 10, 4), "F10": (80e6, 1, 20, 8), "F11": (20e6, 1, 64, 1), "F12": (20e6, 1, 80, 1),
    "F13": (160e6, 1, 10, 1), "F14": (160e6, 2, 16, 1), "F15": (120e6, 3, 32, 1), "F16": (160e6, 4, 20, 1),
}
TOP_PINS = ("vdda 0 vddd 0 fref ibias foutp foutn atest vctrl_test rst_n pll_en pll_byp out_en "
            "ndiv7 ndiv6 ndiv5 ndiv4 ndiv3 ndiv2 ndiv1 ndiv0 refdiv1 refdiv0 postdiv1 postdiv0 "
            "icp3 icp2 icp1 icp0 lfr2 lfr1 lfr0 band capb4 capb3 capb2 capb1 capb0 "
            "vcforce vctest_en atsel1 atsel0 pfd_ref_o pfd_fb_o")
BIAS = "xbias (vdda 0 vddd 0 ibias rst_n pll_en pll_byp vb0 vb1 vb2 vb3) bias_gen\n"
KB = 1.380649e-23


def fvco(point):
    fref, r, n, p = FPOINTS[point]
    return fref * n / r


# ----------------------------------------------------------------------------- simulator
def _compiler_running(d):
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as f:
                cmd = f.read()
            if b"openvaf-r" in cmd and os.path.realpath("/proc/%s/cwd" % pid) == os.path.realpath(d):
                return True
        except OSError:
            pass
    return False


def _compile_pending(d):
    for _ in range(240):
        if not _compiler_running(d):
            break
        time.sleep(0.5)
    for va in glob.glob(os.path.join(d, "*.va")):
        osdi = va[:-3] + ".osdi"
        if not os.path.exists(osdi) or os.path.getmtime(osdi) < os.path.getmtime(va):
            _compile(os.path.basename(va), osdi, d)


# VACASK turns the behavioural devices of the included libraries into one Verilog-A file per bench and
# compiles it before every run. That file depends only on the libraries, so its compiled form is kept here
# and put next to the bench before VACASK starts (first folder: filled when the image is built).
OSDI_DIRS = ["/opt/pllkit/osdi", os.path.join(tempfile.gettempdir(), "pll_osdi_%d" % os.getuid())]
GENERATED = ("bench.sim__behavioral.va", "bench.sim__behavioral.va.origin", "bench.sim__behavioral.osdi")


def _lib_key(text):
    inc = re.findall(r'^\s*include\s+"([^"]+)"', text, re.M)
    return hashlib.sha1("\n".join(i for i in inc if i != "dut.sim").encode()).hexdigest()[:16]


def _seed_models(d, key):
    for base in OSDI_DIRS:
        src = os.path.join(base, key)
        if all(os.path.exists(os.path.join(src, f)) for f in GENERATED):
            for f in GENERATED:                                   # the compiled file last: it must be the newest
                shutil.copy(os.path.join(src, f), os.path.join(d, f))
            return


def _store_models(d, key):
    dst = os.path.join(OSDI_DIRS[-1], key)
    if any(os.path.exists(os.path.join(base, key)) for base in OSDI_DIRS) or not all(os.path.exists(os.path.join(d, f)) for f in GENERATED):
        return
    try:
        tmp = tempfile.mkdtemp(dir=_cache_dir())
        for f in GENERATED:
            shutil.copy(os.path.join(d, f), os.path.join(tmp, f))
        os.rename(tmp, dst)
    except OSError:                                               # another process stored it first
        pass


def _cache_dir():
    os.makedirs(OSDI_DIRS[-1], exist_ok=True)
    return OSDI_DIRS[-1]


def compiled(va_text):
    """Path of the compiled (OSDI) form of a Verilog-A source, compiling it once."""
    key = hashlib.sha1(va_text.encode()).hexdigest()[:16]
    for base in OSDI_DIRS:
        if os.path.exists(os.path.join(base, key + ".osdi")):
            return os.path.join(base, key + ".osdi")
    tmp = tempfile.mkdtemp(dir=_cache_dir())
    with open(os.path.join(tmp, "m.va"), "w") as handle:
        handle.write(va_text)
    _compile("m.va", "m.osdi", tmp)
    out = os.path.join(_cache_dir(), key + ".osdi")
    os.replace(os.path.join(tmp, "m.osdi"), out)
    shutil.rmtree(tmp, ignore_errors=True)
    return out


OP_RETRY = "  options op_itl=500 op_itlcont=200\n"   # second attempt when an operating point does not converge


NOISE_ADVANCE = "Attempt to advance noise generator"
_TRAN_STOP = re.compile(r"(analysis \S+ tran stop=)([0-9.eE+-]+)( step=)([0-9.eE+-]+)([^\n]*noisefmax)")


def _shift_stop(text):
    """The deck with the stop time of every transient-noise analysis that ends on a whole number of fixed
    steps moved to half a step later, or None when there is none."""
    def shift(m):
        stop, step = float(m.group(2)), float(m.group(4))
        n = stop / step
        if abs(n - round(n)) > 1e-3:
            return m.group(0)
        return m.group(1) + "%.12g" % ((round(n) + 0.5) * step) + m.group(3) + m.group(4) + m.group(5)
    new = _TRAN_STOP.sub(shift, text)
    return None if new == text else new


def run_vacask(deck, timeout=3000):
    """Run VACASK (one thread) on a deck in its own folder and return the log. Raises RuntimeError
    when VACASK fails or an analysis aborts. When an operating point does not converge, the deck is run
    once more with more Newton iterations (OP_RETRY after the control line). When a transient-noise run that
    ends on a whole number of fixed steps stops with "Attempt to advance noise generator by more than one
    sample" (VACASK stretches the last step), it is run once more ending half a step later. On hosts where
    VACASK cannot wait for its Verilog-A compiler (no pidfd_open: kernels before 5.3, some emulators) the
    generated .va files are compiled here and VACASK is started again."""
    try:
        return _run_vacask(deck, timeout)
    except RuntimeError as exc:
        if NOISE_ADVANCE in str(exc):
            with open(deck) as handle:
                new = _shift_stop(handle.read())
            if new is None:
                raise
            with open(deck, "w") as handle:
                handle.write(new)
            return _run_vacask(deck, timeout)
        if "Operating point analysis failed" not in str(exc) and "Homotopy failed" not in str(exc):
            raise
        with open(deck) as handle:
            text = handle.read()
        if "\ncontrol\n" not in text or OP_RETRY in text:
            raise
        with open(deck, "w") as handle:
            handle.write(text.replace("\ncontrol\n", "\ncontrol\n" + OP_RETRY, 1))
        return _run_vacask(deck, timeout)


def _run_vacask(deck, timeout=3000):
    d = os.path.dirname(os.path.abspath(deck))
    if KIT_RC:
        shutil.copy(KIT_RC[0], os.path.join(d, ".vacaskrc.toml"))
    env = dict(os.environ, OMP_NUM_THREADS="1")
    out = ""
    key = None
    if os.path.basename(deck) == "bench.sim":
        with open(deck) as handle:
            key = _lib_key(handle.read())
        _seed_models(d, key)
    for _ in range(10):
        p = _run(["bash", "-c", "ulimit -c 0; exec vacask -n 1 -qp %s" % os.path.basename(deck)], d, timeout=timeout, env=env)
        out = p.stdout + p.stderr
        if p.returncode == 0:
            if key:
                _store_models(d, key)
            if "aborted" in out or "Analysis failed" in out:
                raise RuntimeError("analysis aborted in %s:\n%s" % (deck, out[-1500:]))
            return out
        if "Bad file descriptor" in out:
            time.sleep(0.3)
            _compile_pending(d)
            continue
        if ("assertion failed" in out and "ThreadContext" in out) or "Failed to create temporary file" in out:
            time.sleep(1.0)                                           # emulator hiccup: start again
            continue
        break
    raise RuntimeError("vacask failed on %s:\n%s" % (deck, out[-2500:]))


def header(title, corner):
    pas = PASSIVE[corner]
    return "\n".join([title, 'include "gf180_vacask_common.lib"', 'include "design.lib"',
                      'include "mos_%s.lib"' % corner, 'include "res_%s.lib"' % pas,
                      'include "mimcap_%s.lib"' % pas, 'include "moscap_%s.lib"' % pas,
                      'include "pll_kit.lib"', 'include "pll_inductors.lib"', 'include "dut.sim"',
                      "model v vsource", "model i isource"]) + "\n"


def bits(name, n, value, vhi):
    """Sources (through 1 kohm) for the pins name0 .. name<n-1> set to the binary code `value`."""
    return "".join(pin("%s%d" % (name, k), "dc=%s" % (vhi if (value >> k) & 1 else 0)) for k in range(n))


BLOCK_NAMES = ("bias_gen", "pfd_cp", "loop_filter", "vco", "clock_path", "analog_test")


def design_part(dut, bench):
    """The part of the design a bench uses: the definitions of the blocks it instantiates and of every
    subcircuit below them, as canonical text. A change in another block then leaves the cache valid."""
    try:
        import check_circuit as cc
        subckts, errors = cc.parse(dut)
        if errors:
            return dut
        todo = [b for b in BLOCK_NAMES if re.search(r"\)\s*%s\s*$" % b, bench, re.M)]
        used = []
        while todo:
            name = todo.pop()
            if name in used or name not in subckts:
                continue
            used.append(name)
            todo += [inst[2] for inst in subckts[name]["instances"] if inst[2] in subckts]
        return json.dumps([(n, subckts[n]["ports"], [(i[0], i[1], i[2], sorted(i[3].items())) for i in subckts[n]["instances"]])
                           for n in sorted(used)])
    except Exception:
        return dut


_LOCAL = threading.local()       # per thread: the list a dry run collects bench texts in


class _Dry(Exception):
    pass


def bench_text(func, **kw):
    """The VACASK input (bench.sim) a bench function writes for these arguments; nothing is simulated."""
    _LOCAL.dry = []
    try:
        globals()[func](None, None, **kw)
    except _Dry:
        pass
    finally:
        got, _LOCAL.dry = _LOCAL.dry, None
    return got[0] if got else None


# The form of the stored result of a bench, for the benches whose result has changed while their VACASK input
# stayed the same: a cached result from another version of this file is not reused.
RESULT_VERSION = {"clk_gate": 4, "vco_tune": 2, "vco_point": 3, "loop_twin": 2, "atest_force": 2, "clk_cin": 2, "cp_cin": 2,
                  "top_off": 2}


def simulate(design, work, name, text, extra=None):
    """Write the bench into work/name and run it unless an identical run is cached.
    Returns (folder, fresh). `extra` maps file names to text copied into the folder."""
    if getattr(_LOCAL, "dry", None) is not None:
        _LOCAL.dry.append(text)
        raise _Dry()
    d = os.path.join(work, name)
    os.makedirs(d, exist_ok=True)
    dut = open(design).read()
    caller = sys._getframe(1).f_code.co_name
    if caller.startswith("_"):                                    # a shared helper (_loop_run): the bench function above it
        caller = sys._getframe(2).f_code.co_name
    version = "\0v%d" % RESULT_VERSION[caller] if caller in RESULT_VERSION else ""
    key = hashlib.sha1((design_part(dut, text) + "\0" + text + "\0" + json.dumps(extra or {}, sort_keys=True) + version).encode()).hexdigest()
    stamp = os.path.join(d, "key.txt")
    if os.path.exists(stamp) and open(stamp).read() == key and os.path.exists(os.path.join(d, "result.json")):
        return d, False
    for f in glob.glob(os.path.join(d, "*.raw")) + [stamp, os.path.join(d, "result.json")]:
        if os.path.exists(f):
            os.remove(f)
    open(os.path.join(d, "dut.sim"), "w").write(dut)
    for fn, tx in (extra or {}).items():
        open(os.path.join(d, fn), "w").write(tx)
        if fn.endswith(".va"):                                    # the bench loads the compiled file
            shutil.copy(compiled(tx), os.path.join(d, fn[:-3] + ".osdi"))
    open(os.path.join(d, "bench.sim"), "w").write(text)
    run_vacask(os.path.join(d, "bench.sim"))
    open(stamp, "w").write(key)
    return d, True


KEEP_RAW = False


def finish(d, result):
    """Store the result, drop the raw files (unless KEEP_RAW), return the result."""
    json.dump(result, open(os.path.join(d, "result.json"), "w"))
    if not KEEP_RAW:
        for f in glob.glob(os.path.join(d, "*.raw")):
            os.remove(f)
    return result


def cached(d):
    return json.load(open(os.path.join(d, "result.json")))


def raw(d, analysis, sweeps=0):
    r = rawread(os.path.join(d, analysis + ".raw"))
    return r.get(sweeps=sweeps) if sweeps else r.get()


def vec(r, name, k=None):
    return np.real(np.asarray(r[name] if k is None else r[k, name]))


def crossings(t, v, th=0.0, rising=True):
    if rising:
        i = np.nonzero((v[:-1] < th) & (v[1:] >= th))[0]
    else:
        i = np.nonzero((v[:-1] > th) & (v[1:] <= th))[0]
    return t[i] + (th - v[i]) * (t[i + 1] - t[i]) / (v[i + 1] - v[i])


def mean_over(t, x, a, b):
    w = (t >= a) & (t <= b)
    return float(np.trapezoid(x[w], t[w]) / (t[w][-1] - t[w][0]))


_SI = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "meg": 1e6, "g": 1e9}


def _num(x):
    m = re.match(r"^([-+0-9.e]+)(meg|[fpnumkg])?$", x.strip().lower())
    return float(m.group(1)) * (_SI[m.group(2)] if m.group(2) else 1.0)


def sources(text):
    """The independent sources of a bench: [(name, "v" or "i", node +, node -, DC value of a current source)]."""
    out = []
    for m in re.finditer(r"^(\w+) \((\S+) (\S+)\) (v|i)\b(.*)$", text, re.M):
        dc = re.search(r"\bdc=(\S+)", m.group(5)) if m.group(4) == "i" else None
        out.append((m.group(1), m.group(4), m.group(2), m.group(3), _num(dc.group(1)) if dc else 0.0))
    return out


def meter_saves(text):
    """Save list for power_all(): the current of every voltage source and the voltage of every source node."""
    src = sources(text)
    nodes = sorted({n for s_ in src for n in s_[2:4] if n != "0"})
    return " ".join(["i(%s)" % s_[0] for s_ in src if s_[1] == "v"] + ["v(%s)" % n for n in nodes])


def power_all(r, text, a, b, k=None):
    """Mean power (W) that all sources of a bench deliver between a and b (a voltage source: -V I; a current
    source: I (V- - V+)). The phase-domain VCO model's feedback output, metered by vfbm, counts as a source."""
    t = vec(r, "time", k)
    w = (t >= a) & (t <= b); tw = t[w]
    volt = lambda n: 0.0 if n == "0" else vec(r, n, k)[w]
    prod = np.zeros(int(w.sum()))
    for name, kind, np_, nn, dc in sources(text):
        if kind == "v":
            prod = prod - (volt(np_) - volt(nn)) * vec(r, name + ":flow(br)", k)[w]
        else:
            prod = prod + dc * (volt(nn) - volt(np_))
    if re.search(r"^vfbm \(", text, re.M):
        prod = prod + volt("ckfb") * vec(r, "vfbm:flow(br)", k)[w]
    return float(np.trapezoid(prod, tw) / (tw[-1] - tw[0]))


def pin(name, spec, r="1k"):
    """A source for an input pin with a series resistance: source v<name>, resistor r<name>."""
    return "v%s (%s_s 0) v %s\nr%s (%s_s %s) gf180_default_mod_r r=%s\n" % (name, name, spec, name, name, name, r)


def modes(vdd, rst_n=1, pll_en=1, pll_byp=0):
    return (pin("rst_n", "dc=%s" % (vdd if rst_n else 0)) + pin("pll_en", "dc=%s" % (vdd if pll_en else 0))
            + pin("pll_byp", "dc=%s" % (vdd if pll_byp else 0)))


# The 10 uA bias input: an ideal source with 1 Gohm across it (a finite source impedance) and a compliance limit,
# a PMOS from ibias to VDDA (gate and n-well at VDDA) that conducts once ibias rises about 0.7 V above VDDA, so
# that the pin cannot be held far above the supplies.
IB_SOURCE = ("ib (0 ibias) i dc=10u\nrib (ibias 0) gf180_default_mod_r r=1G\n"
             "xibc (vdda vdda ibias vdda) pfet33 w=10u l=0.5u\n")


def supplies(vdd):
    return "vdda (vdda 0) v dc=%s\nvddd (vddd 0) v dc=%s\n" % (vdd, vdd) + IB_SOURCE


# ----------------------------------------------------------------------------- VCO
VCO_NODES = "vdda_v 0 vddd_v 0 vctrl vcop vcon rst_n pll_en pll_byp band capb4 capb3 capb2 capb1 capb0 vb0 vb1 vb2 vb3 vtail_mon".split()
# the VCO takes its two supplies through 0 V sources, so that its own supply current is metered apart from bias_gen
VCO_METERS = "vamv (vdda vdda_v) v dc=0\nvdmv (vddd vddd_v) v dc=0\n"
VCO_INST = VCO_METERS + "xdut (%s) vco\n" % " ".join(VCO_NODES)
START_LEVEL = 0.36                       # V, differential: 90 % of the smallest allowed amplitude (2 x 0.20 V)
STRESS_PAIRS = {"nfet33": (("g", "s"), ("g", "d"), ("d", "s"), ("g", "b")), "pfet33": (("g", "s"), ("g", "d"), ("d", "s"), ("g", "b")),
                "cap_nmos_03v3": (("1", "2"),), "cap_nmos_03v3_b": (("1", "2"),)}


def _vco_bench(title, corner, vdd, band, capb, vctrl, control, vdda=None, vddd=None):
    t = header(title, corner)
    t += "vdda (vdda 0) v %s\nvddd (vddd 0) v %s\n" % (vdda or "dc=%s" % vdd, vddd or "dc=%s" % vdd) + IB_SOURCE
    t += modes(vdd) + pin("band", "dc=%s" % (vdd if band else 0)) + bits("capb", 5, capb, vdd)
    t += "vct (vctrl 0) v dc=%s mag=1\ncla (vcop 0) gf180_default_mod_c c=40f\nclb (vcon 0) gf180_default_mod_c c=40f\n" % vctrl
    return t + BIAS + VCO_INST + "control\n" + control + "endc\n"


BIAS_NODES = "vdda 0 vddd 0 ibias rst_n pll_en pll_byp vb0 vb1 vb2 vb3".split()
VCO_PINS = ("rst_n", "pll_en", "pll_byp", "band", "capb0", "capb1", "capb2", "capb3", "capb4")


def _vco_metered(r, a, b):
    """For a VCO bench saved with meter_saves(): the power the control pins deliver (W) and the supply current of
    bias_gen (A: what VDDA and VDDD deliver minus what the VCO's own 0 V sources pass), averaged from a to b."""
    t = vec(r, "time"); w = (t >= a) & (t <= b); tw = t[w]
    avg = lambda x: float(np.trapezoid(x[w], tw) / (tw[-1] - tw[0]))
    p_pins = sum(avg(-vec(r, q + "_s") * vec(r, "v%s:flow(br)" % q)) for q in VCO_PINS)
    i_bias = avg(-vec(r, "vdda:flow(br)") - vec(r, "vamv:flow(br)") - vec(r, "vddd:flow(br)") - vec(r, "vdmv:flow(br)"))
    return dict(p_pins=p_pins, i_bias=i_bias)


def stress_scan(design, r, blocks, k=None):
    """Largest |Vgs|, |Vgd|, |Vds|, |Vgb| of a MOS and |V(1,2)| of a MOS capacitor over a transient that saved
    every node: (volts, "instance path v(terminal,terminal)"). blocks: [(block, instance name in the bench,
    bench nodes of its ports)]."""
    import check_circuit as cc
    subckts, _ = cc.parse(open(design).read())
    seen = {}

    def v(node):
        if node == "0":
            return 0.0
        if node not in seen:
            seen[node] = vec(r, node, k)
        return seen[node]

    worst, where = 0.0, ""
    for block, inst, nodes in blocks:
        for path, master, term, _ in cc.flatten(subckts, block, inst, dict(zip(cc.BLOCKS[block], nodes))):
            for a, b in STRESS_PAIRS.get(master, ()):
                x = float(np.max(np.abs(v(term[a]) - v(term[b]))))
                if x > worst:
                    worst, where = x, "%s v(%s,%s)" % (path, a, b)
    return worst, where


def vco_stress(design, r):
    return stress_scan(design, r, [("vco", "xdut", VCO_NODES), ("bias_gen", "xbias", BIAS_NODES)])


def vco_point(design, work, corner, band, capb, vctrl, stop=150e-9, step=15e-12, stress=False, seed=1, meter=False):
    """Frequency (Hz), single-ended output amplitude of the smaller side and differential amplitude (V peak),
    start-up time (s: the first time vcop - vcon exceeds its mean over the last 30 ns by 0.36 V), current of the VDDA source (A) and supply current of the VCO alone
    (A, VDDA + VDDD pins), all over the last 30 ns; with stress=True every node is saved and the largest device
    voltage is added. A run longer than 300 ns also gives f_early, the frequency from 120 to 150 ns. With
    meter=True every source is saved and the power of the control pins and the supply current of bias_gen
    (_vco_metered) are added, over the same last 30 ns."""
    mos, temp, vdd = CORNERS[corner]
    saves = "default" if stress else "v(vcop) v(vcon) i(vdda) i(vamv) i(vdmv)"
    if meter:
        saves += " " + meter_saves(_vco_bench("vco point", mos, vdd, band, capb, vctrl, ""))
    ctl = ("  options temp=%s abstol=1e-9 tran_lteratio=1e6\n  save %s\n"
           "  analysis tr tran stop=%g step=%g maxstep=%g noisefmax=6e9 noisefmin=1e6 noisescale=1 noiseseed=%d\n"
           % (temp, saves, stop, step, step, seed))
    name = ("vco_%s_b%dc%d_v%g" % (corner, band, capb, vctrl) + ("" if stop == 150e-9 and step == 15e-12 else "_%gns_%gps" % (stop * 1e9, step * 1e12))
            + ("_m" if meter else ""))
    d, fresh = simulate(design, work, name, _vco_bench("vco point", mos, vdd, band, capb, vctrl, ctl))
    if not fresh:
        return cached(d)
    r = raw(d, "tr"); t = vec(r, "time"); p = vec(r, "vcop"); n = vec(r, "vcon"); dv = p - n
    w = t > stop - 30e-9
    tc = crossings(t[w], dv[w])
    f = (len(tc) - 1) / (tc[-1] - tc[0]) if len(tc) > 5 else 0.0
    amp_d = 0.5 * (dv[w].max() - dv[w].min())
    amp_se = 0.5 * min(p[w].max() - p[w].min(), n[w].max() - n[w].min())       # the smaller side
    up = crossings(t, dv - mean_over(t, dv, stop - 30e-9, stop), START_LEVEL)      # about the outputs' own DC difference
    out = dict(f=float(f), amp_se=float(amp_se), amp_diff=float(amp_d),
               tstart=float(up[0]) if len(up) else float("inf"),
               idd=-mean_over(t, vec(r, "vdda:flow(br)"), stop - 30e-9, stop),
               i_vco=mean_over(t, vec(r, "vamv:flow(br)"), stop - 30e-9, stop) + mean_over(t, vec(r, "vdmv:flow(br)"), stop - 30e-9, stop))
    if stress:
        out["stress"], out["stress_at"] = vco_stress(design, r)
    if meter:
        out.update(_vco_metered(r, stop - 30e-9, stop))
    if stop > 300e-9:
        e = crossings(t, dv); e = e[(e > 120e-9) & (e < 150e-9)]
        out["f_early"] = float((len(e) - 1) / (e[-1] - e[0])) if len(e) > 5 else 0.0
    return finish(d, out)


def period_phase(t, x, t_from):
    """Phase of the fundamental of the oscillation x(t) once per period (rad), the mean frequency (Hz) and the
    spacing of the phase samples (s). The waveform after t_from is mixed with exp(-j 2 pi f0 t), low-pass
    filtered with a Hann window two periods long and sampled once per period; unlike zero crossings this
    keeps the wide-band noise added at the output out of the low offset frequencies."""
    m = t > t_from
    t, x = t[m], x[m]
    h = float(np.median(np.diff(t)))
    tc = crossings(t, x)
    if len(tc) < 400:
        return None, 0.0, 0.0
    f0 = (len(tc) - 1) / (tc[-1] - tc[0])
    per = int(round(1 / (f0 * h)))                                 # time points per period
    z = (x - x.mean()) * np.exp(-2j * np.pi * f0 * (t - t[0]))
    w = np.hanning(2 * per + 1)
    zf = np.convolve(z, w / w.sum(), mode="valid")[::per]
    return np.unwrap(np.angle(zf)), float(f0), per * h


def sy_white(phi, f0, td, lo=2e6, hi=40e6, tapers=6):
    """Mean one-sided PSD of the fractional frequency y between lo and hi (1/Hz) from phase samples spaced
    td, and the number of spectral lines averaged. y is the phase increment / (2 pi f0 td) with a cubic trend
    removed; the spectrum is the average of `tapers` sine-taper periodograms."""
    y = np.diff(phi) / (2 * np.pi * f0 * td)
    n = len(y); k = np.arange(n)
    y = y - np.polyval(np.polyfit(k / n, y, 3), k / n)
    S = np.zeros(n // 2 + 1)
    for j in range(1, tapers + 1):
        w = np.sqrt(2.0 / (n + 1)) * np.sin(np.pi * j * (k + 1) / (n + 1))
        S += 2 * np.abs(np.fft.rfft(y * w)) ** 2 * td
    f = np.fft.rfftfreq(n, td)
    m = (f >= lo) & (f <= hi)
    return float(np.mean(S[m]) / tapers), int(m.sum())


def vco_noise(design, work, corner, band, capb, vctrl, f_guess, ncyc=2000, pts=64, scale=20.0, seed=1, fmin=5e4, meter=False):
    """White-FM phase noise referred to 1 MHz (dBc/Hz) from a transient-noise run: 10 log10 of the mean PSD of
    the fractional frequency over 2 to 40 MHz (period_phase, sy_white) x f0^2 / (2 x (1 MHz)^2), divided by
    the square of the noise scale. Also the mean frequency f0, the relative change of the frequency from the
    first 200 to the last 200 periods of the run and the mean supply current of the VCO alone (A) over the
    analysed periods; with meter=True also _vco_metered() over the analysed periods."""
    mos, temp, vdd = CORNERS[corner]
    T0 = 1 / f_guess; h = T0 / pts; tset = 250e-9
    stop = (round((tset + ncyc * T0) / h) + 0.5) * h              # ends on a half step: see vco_push
    saves = "v(vcop) v(vcon) i(vamv) i(vdmv)" + (" " + meter_saves(_vco_bench("vco noise", mos, vdd, band, capb, vctrl, "")) if meter else "")
    ctl = ("  options temp=%s abstol=1e-9 tran_lteratio=1e6\n  save %s\n"
           "  analysis tr tran stop=%.12g step=%.12g maxstep=%.12g noisefmax=%g noisefmin=%g noisescale=%g noiseseed=%d\n"
           % (temp, saves, stop, h, h, 4 * f_guess, fmin, scale, seed))
    name = "vcopn_%s_b%dc%d" % (corner, band, capb) + ("_m" if meter else "")
    d, fresh = simulate(design, work, name, _vco_bench("vco noise", mos, vdd, band, capb, vctrl, ctl))
    if not fresh:
        return cached(d)
    r = raw(d, "tr"); t = vec(r, "time"); dv = vec(r, "vcop") - vec(r, "vcon")
    out, tc = _pn_measure(r, t, dv, tset, ncyc, scale)
    if out is not None and meter:
        out.update(_vco_metered(r, tc[0], tc[-1]))
    return finish(d, out if out is not None else dict(f0=0.0, L1M=0.0, ncyc=int(len(tc))))


def _pn_measure(r, t, dv, tset, ncyc, scale):
    """White-FM phase noise of a transient-noise run (see vco_noise), the mean frequency, the drift from the first
    to the last 200 periods, the mean supply current of the VCO alone and the mean single-period differential
    amplitude (V) over the analysed periods. Returns (dict or None, crossings)."""
    tc = crossings(t, dv); tc = tc[tc > tset]
    phi, f0, td = period_phase(t, dv, tset)
    if len(tc) < 0.8 * ncyc or phi is None:
        return None, tc
    S, nb = sy_white(phi, f0, td)
    f_first = 200 / (tc[200] - tc[0]); f_last = 200 / (tc[-1] - tc[-201])       # mean frequency of the first and last 200 periods
    i_vco = mean_over(t, vec(r, "vamv:flow(br)"), tc[0], tc[-1]) + mean_over(t, vec(r, "vdmv:flow(br)"), tc[0], tc[-1])
    k = np.searchsorted(t, tc)                                     # peak-to-peak of each period
    amp = float(np.mean([0.5 * (dv[a:b].max() - dv[a:b].min()) for a, b in zip(k[:-1], k[1:]) if b > a + 2]))
    return dict(f0=f0, L1M=float(10 * np.log10(S / scale ** 2 * f0 ** 2 / (2 * 1e12))), ncyc=int(len(tc)), nbins=nb,
                drift=float(f_last / f_first - 1), i_vco=float(i_vco), amp_diff=amp), tc


def vco_push(design, work, corner, band, capb, vctrl, fa=1e6, fd=1.5e6, vrip=0.1, fc=2e6, vtune=5e-3, tspan=2e-6, step=25e-12, seed=1):
    """Supply pushing and tuning response in one run: sine ripples of vrip volts at fa on VDDA and at fd on
    VDDD (and on every control pin that is high: the controls come from VDDD logic) and of vtune volts at fc
    on VCTRL, all from t = 0. Peak frequency deviation (Hz) at each of the three frequencies, fitted from
    0.3 us to the end; df_c / vtune is the tuning gain at fc (Hz/V)."""
    mos, temp, vdd = CORNERS[corner]
    tset = 0.3e-6
    # with a fixed step and transient noise the run must not end on a whole number of steps: VACASK then
    # stretches the last step and stops with "Attempt to advance noise generator by more than one sample"
    stop = (round((tset + tspan) / step) + 0.5) * step
    ctl = ("  options temp=%s abstol=1e-9 tran_lteratio=1e6\n  save v(vcop) v(vcon)\n"
           "  analysis tr tran stop=%.12g step=%g maxstep=%g noisefmax=6e9 noisefmin=1e6 noisescale=1 noiseseed=%d\n"
           % (temp, stop, step, step, seed))
    src = 'type="sine" sinedc=%s ampl=%s freq=%s'                 # from t = 0 (a sine source with a delay stops VACASK
                                                                  # in long transient-noise runs)
    name = "vcopush_%s_b%dc%d" % (corner, band, capb)
    text = _vco_bench("vco pushing", mos, vdd, band, capb, vctrl, ctl, vdda=src % (vdd, vrip, fa), vddd=src % (vdd, vrip, fd))
    dc = "vct (vctrl 0) v dc=%s mag=1\n" % vctrl
    assert dc in text
    text = text.replace(dc, "vct (vctrl 0) v %s\n" % (src % (vctrl, vtune, fc)))
    text = re.sub(r"^(v\w+ \(\w+_s 0\) v) dc=%s$" % re.escape(str(vdd)), lambda m: m.group(1) + " " + src % (vdd, vrip, fd), text, flags=re.M)
    d, fresh = simulate(design, work, name, text)
    if not fresh:
        return cached(d)
    r = raw(d, "tr"); t = vec(r, "time"); dv = vec(r, "vcop") - vec(r, "vcon")
    tc = crossings(t, dv); tc = tc[tc > tset]
    if len(tc) < 100:
        return finish(d, dict(f0=0.0, df_a=float("inf"), df_d=float("inf"), df_c=0.0, ktune=0.0))
    tm = 0.5 * (tc[1:] + tc[:-1]); f = 1 / np.diff(tc)
    x = (tm - tm[0]) / (tm[-1] - tm[0]) * 2 - 1                   # baseline: polynomial of degree 4 (slow settling)
    wa, wd, wc = 2 * np.pi * fa, 2 * np.pi * fd, 2 * np.pi * fc
    A = np.vstack([x ** k for k in range(5)] + [np.sin(wa * tm), np.cos(wa * tm), np.sin(wd * tm), np.cos(wd * tm),
                                                np.sin(wc * tm), np.cos(wc * tm)]).T
    c, *_ = np.linalg.lstsq(A, f, rcond=None)
    df_c = float(np.hypot(c[9], c[10]))
    return finish(d, dict(f0=float(np.mean(f)), df_a=float(np.hypot(c[5], c[6])), df_d=float(np.hypot(c[7], c[8])),
                          df_c=df_c, ktune=df_c / vtune))


def vco_tune(design, work, corner, band, capb, vctrl, fc=2e6, vtune=5e-3, tspan=1.0e-6, tsettle=1.0e-6, step=30e-12, seed=1):
    """Tuning response of the VCO at fc: VCTRL = vctrl + vtune sin(2 pi fc t) from t = 0, clean supplies. From
    0.3 us on, over tspan (whole periods of fc), the period-by-period frequency is fitted with a sine and a cosine
    at fc and a polynomial of degree 2: ktune = amplitude / vtune (Hz/V), lag = how far the frequency lags VCTRL
    (degrees); the current from the vctrl source into the VCO over the same span is fitted the same way, which
    gives the small-signal admittance at vctrl while the VCO oscillates: c_osc (F) and g_osc (S) at fc. The run
    goes on for tsettle more; i_vct = the mean current into the VCO over its last period of fc (A), once the
    VCO's own bias has settled."""
    mos, temp, vdd = CORNERS[corner]
    tset = 0.3e-6
    tend = tset + tspan + tsettle
    stop = (round(tend / step) + 0.5) * step                        # half step: see vco_push
    ctl = ("  options temp=%s abstol=1e-9 tran_lteratio=1e6\n  save v(vcop) v(vcon) i(vct)\n"
           "  analysis tr tran stop=%.12g step=%g maxstep=%g noisefmax=6e9 noisefmin=1e6 noisescale=1 noiseseed=%d\n"
           % (temp, stop, step, step, seed))
    text = _vco_bench("vco tuning response", mos, vdd, band, capb, vctrl, ctl)
    dc = "vct (vctrl 0) v dc=%s mag=1\n" % vctrl
    assert dc in text
    text = text.replace(dc, 'vct (vctrl 0) v type="sine" sinedc=%s ampl=%s freq=%s\n' % (vctrl, vtune, fc))
    d, fresh = simulate(design, work, "vcotune_%s_b%dc%d_v%g" % (corner, band, capb, vctrl), text)
    if not fresh:
        return cached(d)
    r = raw(d, "tr"); t = vec(r, "time"); dv = vec(r, "vcop") - vec(r, "vcon")
    tc = crossings(t, dv); tc = tc[(tc > tset) & (tc < tset + tspan)]
    if len(tc) < 100:
        return finish(d, dict(f0=0.0, ktune=0.0, lag=float("nan"), i_vct=float("nan")))
    tm = 0.5 * (tc[1:] + tc[:-1]); f = 1 / np.diff(tc)
    x = (tm - tm[0]) / (tm[-1] - tm[0]) * 2 - 1
    w = 2 * np.pi * fc
    A = np.vstack([np.ones_like(x), x, x ** 2, np.sin(w * tm), np.cos(w * tm)]).T
    c, *_ = np.linalg.lstsq(A, f, rcond=None)
    iv = -vec(r, "vct:flow(br)"); m = (t > tset) & (t < tset + tspan); tt = t[m]
    xx = (tt - tt[0]) / (tt[-1] - tt[0]) * 2 - 1
    B = np.vstack([np.ones_like(xx), xx, xx ** 2, np.sin(w * tt), np.cos(w * tt)]).T
    ci, *_ = np.linalg.lstsq(B, iv[m], rcond=None)                  # i = a sin + b cos for v = vtune sin
    return finish(d, dict(f0=float(np.mean(f)), ktune=float(np.hypot(c[3], c[4]) / vtune),
                          lag=float(-np.degrees(np.arctan2(c[4], c[3]))), i_vct=-mean_over(t, vec(r, "vct:flow(br)"), tend - 1 / fc, tend),
                          c_osc=float(ci[4] / (vtune * w)), g_osc=float(ci[3] / vtune)))


def vco_cctrl(design, work, cases=((1, 16, VMID),)):
    """Small-signal capacitance (F, at 1 MHz) the enabled VCO presents at vctrl and the DC current (A) into
    its vctrl pin, at the DC operating point (TT), for each case [band, capb, VCTRL]:
    {"c": [F per case], "i_dc": [A per case], "cases": [...]}."""
    mos, temp, vdd = CORNERS["TT"]
    cases = [(int(b), int(c), float(v)) for b, c, v in cases]
    ctl = "  options temp=%s\n  save i(vct)\n" % temp
    for k, (band, capb, v) in enumerate(cases):
        ctl += '  alter instance("vband") dc=%s\n' % (vdd if band else 0)
        for j in range(5):
            ctl += '  alter instance("vcapb%d") dc=%s\n' % (j, vdd if (capb >> j) & 1 else 0)
        ctl += '  alter instance("vct") dc=%r\n  analysis op%d op\n  analysis ac%d ac values=[1e6]\n' % (v, k, k)
    name = "vcocc_" + hashlib.sha1(json.dumps(cases).encode()).hexdigest()[:10]
    d, fresh = simulate(design, work, name, _vco_bench("vco cctrl", mos, vdd, cases[0][0], cases[0][1], cases[0][2], ctl))
    if not fresh:
        return cached(d)
    out = dict(c=[], i_dc=[], cases=[list(c) for c in cases])
    for k in range(len(cases)):
        y = np.asarray(raw(d, "ac%d" % k)["vct:flow(br)"])[0]
        out["c"].append(float(abs(y.imag) / (2 * np.pi * 1e6)))
        out["i_dc"].append(-float(np.real(np.asarray(raw(d, "op%d" % k)["vct:flow(br)"])[0])))
    return finish(d, out)


# ----------------------------------------------------------------------------- PFD / charge pump
CP_INST = ("xdut (vdda 0 vddd 0 ckref ckfb vctrl rst_n pll_en pll_byp vcforce vctest_en icp3 icp2 icp1 icp0 "
           "vb0 vb1 vb2 vb3 icp_mon) pfd_cp\n")
CP_RELEASE = 'type="pulse" val0=%s val1=0 delay=1.5n rise=100p'       # vcforce: mid-point mode, then closed loop


def _cp_bench(title, corner, vdd, icp, body, control, stat=False):
    t = header(title, corner)
    if stat:                                    # device mismatch on
        t = t.replace('include "design.lib"', 'include "design_mm.lib"')
    t += supplies(vdd) + modes(vdd) + pin("vctest_en", "dc=0") + pin("vcforce", CP_RELEASE % vdd) + bits("icp", 4, icp, vdd)
    # icp_mon is left as in closed-loop operation, where the test multiplexer is off (1 Gohm keeps the node defined)
    t += "rmon (icp_mon 0) gf180_default_mod_r r=1e9\n" + body
    return t + BIAS + CP_INST + "control\n" + control + "endc\n"


CP_NODES = "vdda 0 vddd 0 ckref ckfb vctrl rst_n pll_en pll_byp vcforce vctest_en icp3 icp2 icp1 icp0 vb0 vb1 vb2 vb3 icp_mon".split()


def cp_static(design, work, corner, icp, vcs=(VLO, VMID, VHI), stress=False):
    """Held-pulse currents: {"up": [A per vctrl], "dn": [...], "leak": [A per vctrl in mid-point mode]};
    with stress=True every node is saved and the largest device voltage of the runs is added."""
    mos, temp, vdd = CORNERS[corner]
    body = ('vct (vctrl 0) v dc=vc\n'
            'vref (ckref 0) v type="pulse" val0=0 val1=%s delay=4n+sel rise=100p\n'
            'vfb (ckfb 0) v type="pulse" val0=0 val1=%s delay=4n+1-sel rise=100p\n' % (vdd, vdd))
    ctl = ("  var vc=1.65\n  var sel=0\n  options temp=%s\n  save %s\n"
           "  sweep sel variable=\"sel\" values=[0, 1]\n  sweep vc variable=\"vc\" values=[%s]\n"
           "    analysis tr tran stop=10n step=10p maxstep=100p\n" % (temp, "default" if stress else "i(vct)", ", ".join(str(v) for v in vcs)))
    d, fresh = simulate(design, work, "cps_%s_i%d" % (corner, icp), _cp_bench("cp static", mos, vdd, icp, body, ctl))
    if not fresh:
        return cached(d)
    r = raw(d, "tr", sweeps=2)
    out = dict(up=[0.0] * len(vcs), dn=[0.0] * len(vcs), leak=[0.0] * len(vcs), vcs=list(vcs))
    if stress:
        out["stress"], out["stress_at"] = 0.0, ""
    for k in range(r.sweepGroups):
        sd = r.sweepData(k); t = vec(r, "time", k); i = vec(r, "vct:flow(br)", k)
        if stress:
            x, at = stress_scan(design, r, [("pfd_cp", "xdut", CP_NODES), ("bias_gen", "xbias", BIAS_NODES)], k)
            if x > out["stress"]:
                out["stress"], out["stress_at"] = x, at
        j = int(np.argmin([abs(float(sd["vc"]) - v) for v in vcs]))
        cur = mean_over(t, i, 5.5e-9, 9.5e-9)
        if int(round(float(sd["sel"]))) == 0:
            out["up"][j] = cur
            out["leak"][j] = abs(mean_over(t, i, 0.4e-9, 1.2e-9))      # vcforce still high: charge pump high-Z
        else:
            out["dn"][j] = -cur
    return finish(d, out)


def _cp_clocks(vdd, vc, fpfd, t0, dt="0", width=None):
    T = 1 / fpfd
    wd = 0.4 * T if width is None else width
    return ('vct (vctrl 0) v dc=%s\n'
            'vref (ckref 0) v type="pulse" val0=0 val1=%s delay=%g+max(-(%s),0) rise=100p fall=100p width=%g period=%g\n'
            'vfb (ckfb 0) v type="pulse" val0=0 val1=%s delay=%g+max(%s,0) rise=100p fall=100p width=%g period=%g\n'
            % (vc, vdd, t0, dt, wd, T, vdd, t0, dt, wd, T))


CP_DTS = (-4e-9, -2e-9, -100e-12, -20e-12, 0.0, 20e-12, 100e-12, 2e-9, 4e-9)


def cp_phase(design, work, corner="TT", icp=7, vc=VMID, fpfd=40e6, dts=CP_DTS, tag="", width=None):
    """Charge per reference period (C) into the vctrl source for each ckfb delay dt (s): {"q": {"dt": C}}.
    width: high time of both clocks (s; default 40 % of the period)."""
    mos, temp, vdd = CORNERS[corner]
    T = 1 / fpfd; t0 = 6e-9; ncyc = 5
    ctl = ("  var dt=0\n  options temp=%s\n  save i(vct)\n  sweep dt variable=\"dt\" values=[%s]\n"
           "    analysis tr tran stop=%g step=10p maxstep=100p\n" % (temp, ", ".join("%g" % x for x in dts), t0 + (ncyc - 0.5) * T))
    d, fresh = simulate(design, work, "cpp_%s_i%d_v%g_f%g%s" % (corner, icp, vc, fpfd / 1e6, tag),
                        _cp_bench("cp phase", mos, vdd, icp, _cp_clocks(vdd, vc, fpfd, t0, "dt", width), ctl))
    if not fresh:
        return cached(d)
    r = raw(d, "tr", sweeps=1); q = {}
    n = ncyc - 2
    for k in range(r.sweepGroups):
        dt = float(r.sweepData(k)["dt"]); t = vec(r, "time", k); i = vec(r, "vct:flow(br)", k)
        a, b = t0 + (n - 0.5) * T, t0 + (n + 0.5) * T
        tt = np.concatenate(([a], t[(t > a) & (t < b)], [b]))
        q["%g" % dt] = float(np.trapezoid(np.interp(tt, t, i), tt))
    return finish(d, dict(q=q))


def cp_noise(design, work, corner="TT", icp=7, vc=VMID, fpfd=40e6, ncyc=60, scale=10.0, seed=3):
    """Standard deviation of the charge per reference period (C) with aligned edges, and the power all sources
    deliver over the periods it uses ("p_cl")."""
    mos, temp, vdd = CORNERS[corner]
    T = 1 / fpfd; t0 = 6e-9
    body = _cp_clocks(vdd, vc, fpfd, t0)
    ctl = ("  options temp=%s abstol=1e-10 tran_lteratio=1e6\n  save %s\n"
           "  analysis tr tran stop=%g step=16p maxstep=16p noisefmax=5e9 noisefmin=1e5 noisescale=%g noiseseed=%d noisemode=\"sde\"\n"
           % (temp, meter_saves(_cp_bench("cp noise", mos, vdd, icp, body, "")), t0 + (ncyc + 0.5) * T, scale, seed))
    d, fresh = simulate(design, work, "cpn_%s_i%d_v%g" % (corner, icp, vc), _cp_bench("cp noise", mos, vdd, icp, body, ctl))
    if not fresh:
        return cached(d)
    r = raw(d, "tr"); t = vec(r, "time"); i = vec(r, "vct:flow(br)")
    q = np.concatenate(([0.0], np.cumsum(0.5 * (i[1:] + i[:-1]) * np.diff(t))))
    edges = t0 + (np.arange(12, ncyc + 1) - 0.5) * T
    dq = np.diff(np.interp(edges, t, q)); k = np.arange(len(dq))
    dq = dq - np.polyval(np.polyfit(k, dq, 2), k)
    return finish(d, dict(sigma_q=float(np.std(dq) / scale), n=int(len(dq)),
                          p_cl=power_all(r, open(os.path.join(d, "bench.sim")).read(), edges[0], edges[-1])))


def cp_cin(design, work, f=100e6):
    """Small-signal input admittance of pfd_cp at ckref and at ckfb (TT, closed-loop mode, VCTRL 1.65 V), with
    both inputs at 0 V and with both at VDDD: {"c": [F at ckref, F at ckfb], "g": [S, S]} at the frequency f,
    the one of larger magnitude of the two levels. Each level starts in external-tuning mode (PFD in reset), switches to
    closed-loop mode and runs 60 ns; the operating point of the AC analyses is found from where that ends."""
    mos, temp, vdd = CORNERS["TT"]
    t = header("pfd_cp input admittance", mos) + supplies(vdd) + modes(vdd) + pin("vctest_en", "dc=%s" % vdd) + pin("vcforce", "dc=0")
    t += bits("icp", 4, 7, vdd) + "rmon (icp_mon 0) gf180_default_mod_r r=1e9\nvct (vctrl 0) v dc=%s\n" % VMID
    t += "vref (ckref 0) v dc=0 mag=1\nvfb (ckfb 0) v dc=0\n"
    ctl = "  options temp=%s op_nsiter=5\n  save i(vref) i(vfb)\n" % temp
    for k, level in enumerate((0, vdd)):
        ctl += ('  alter instance("vref") dc=%s\n  alter instance("vfb") dc=%s\n  alter instance("vvctest_en") dc=%s\n'
                '  analysis xt%d op store="xt%d"\n  alter instance("vvctest_en") dc=0\n'
                '  analysis st%d tran stop=60n step=50p maxstep=200p icmode="uic" ic="xt%d" store="idle%d"\n'
                '  alter instance("vref") mag=1\n  alter instance("vfb") mag=0\n  analysis ar%d ac values=[%g] nodeset="idle%d"\n'
                '  alter instance("vref") mag=0\n  alter instance("vfb") mag=1\n  analysis af%d ac values=[%g] nodeset="idle%d"\n'
                % (level, level, vdd, k, k, k, k, k, k, f, k, k, f, k))
    d, fresh = simulate(design, work, "cpcin", t + BIAS + CP_INST + "control\n" + ctl + "endc\n")
    if not fresh:
        return cached(d)
    y = [[-np.asarray(raw(d, "%s%d" % (an, k))["%s:flow(br)" % src])[0] for k in (0, 1)] for an, src in (("ar", "vref"), ("af", "vfb"))]
    for fn in glob.glob(os.path.join(d, "st*.raw")) + glob.glob(os.path.join(d, "xt*.raw")):
        os.remove(fn)
    return finish(d, dict(c=[max((float(x.imag / (2 * np.pi * f)) for x in ys), key=abs) for ys in y],
                          g=[max((float(x.real) for x in ys), key=abs) for ys in y]))


def cp_mc(design, work, icp=7, vc=VMID, samples=24, seed=11):
    """Mismatch of I_UP and I_DN with device mismatch on: list of |Iup-Idn|/mean per sample (TT)."""
    mos, temp, vdd = CORNERS["TT"]
    body = ('vct (vctrl 0) v dc=%s\n'
            'vref (ckref 0) v type="pulse" val0=0 val1=%s delay=4n+sel rise=100p\n'
            'vfb (ckfb 0) v type="pulse" val0=0 val1=%s delay=4n+1-sel rise=100p\n' % (vc, vdd, vdd))
    ctl = ("  var sel=0\n  options temp=%s\n  save i(vct)\n  mc mc1 samples=%d seed=%d\n"
           "    sweep sel variable=\"sel\" values=[0, 1]\n      analysis tr tran stop=10n step=10p maxstep=100p\n  endmc\n"
           % (temp, samples, seed))
    d, fresh = simulate(design, work, "cpmc_i%d" % icp, _cp_bench("cp mismatch", mos, vdd, icp, body, ctl, stat=True))
    if not fresh:
        return cached(d)
    mm = []
    for f in sorted(glob.glob(os.path.join(d, "*tr*.raw"))):
        r = rawread(f).get(sweeps=1); cur = {}
        for k in range(r.sweepGroups):
            t = vec(r, "time", k); i = vec(r, "vct:flow(br)", k)
            cur[int(round(float(r.sweepData(k)["sel"])))] = mean_over(t, i, 5.5e-9, 9.5e-9)
        if 0 in cur and 1 in cur:
            iu, idn = cur[0], -cur[1]
            mm.append(abs(iu - idn) / (0.5 * (iu + idn)) if iu + idn > 0 else 9.9)
    return finish(d, dict(mism=mm))


# ----------------------------------------------------------------------------- loop filter
LF_INST = "xlf (vdda 0 vddd 0 vctrl lfr2 lfr1 lfr0) loop_filter\n"


# ----------------------------------------------------------------------------- low-frequency part: force paths
LOWF = (BIAS +
        "xpfd (vdda 0 vddd 0 ckref ckfb vctrl rst_n pll_en pll_byp vcforce vctest_en icp3 icp2 icp1 icp0 "
        "vb0 vb1 vb2 vb3 icp_mon) pfd_cp\n" + LF_INST +
        "xtst (vdda 0 vddd 0 vctrl vctrl_test atest rst_n pll_en pll_byp vcforce vctest_en atsel1 atsel0 "
        "icp_mon vtail_mon vb0 vb1 vb2 vb3) analog_test\n")


def fit_rcc(f, z):
    """R (ohm), C1, C2 (F) of the series-RC1 in parallel with C2 that fits an impedance: C1 + C2 from the
    impedance below 3 kHz, C2 from the impedance above 300 MHz, R from a fit between 200 kHz and 2 MHz."""
    w = 2 * np.pi * f
    ctot = float(np.median((-1 / (w * z.imag))[f < 3e3])); c2 = float(np.median((-1 / (w * z.imag))[f > 3e8]))
    c1 = ctot - c2
    m = (f > 2e5) & (f < 2e6); s = 1j * w[m]
    if not (c1 > 0 and c2 > 0):
        return float("nan"), c1, c2

    def err(R):
        return float(np.sum(np.abs(np.log(np.abs((1 + s * R * c1) / (s * (c1 + c2) * (1 + s * R * c1 * c2 / (c1 + c2)))) / np.abs(z[m])))))
    grid = np.logspace(3, 6, 601)
    rbest = grid[int(np.argmin([err(R) for R in grid]))]
    grid = rbest * np.linspace(0.985, 1.015, 601)                 # second pass: 0.005 % steps
    return float(grid[int(np.argmin([err(R) for R in grid]))]), c1, c2


def loop_z(design, work, cases=((4, 7, VMID),), corner="TT"):
    """Small-signal impedance of the loop node with everything on it except the VCO: bias_gen, pfd_cp,
    loop_filter and analog_test in closed-loop mode with ckref and ckfb held low, so that the PFD sees no edge
    and the charge pump is high-Z. An ideal 1e6 H inductor from a DC source holds vctrl at the bias voltage.
    Each case starts in external-tuning mode (PFD in reset, vctrl_test at the bias voltage), switches to
    closed-loop mode and runs 60 ns with vctrl also held by 1 ohm from the bias source; the 1 ohm is then
    removed and the operating point found starting from the state the transient ends in (op_nsiter = 5). An AC current is injected at vctrl, 1 kHz to 1 GHz. For each case [lfr, icp, bias
    voltage]: {"f": [Hz], "z": [[re, im] per frequency, per case], "vdc": [V at vctrl], "i_dc": [A from the
    bias source into vctrl at that operating point], "r", "c1", "c2": [...] (fit_rcc), "p_lf": [W that
    loop_filter takes from its two supply pins (through 0 V sources) and its three lfr pins at that operating
    point], "cases": [...]}."""
    mos, temp, vdd = CORNERS[corner]
    cases = [(int(a), int(b), float(c)) for a, b, c in cases]
    v0 = cases[0][2]
    t = header("loop node impedance", mos) + supplies(vdd) + modes(vdd) + bits("icp", 4, cases[0][1], vdd)
    t += bits("lfr", 3, cases[0][0], vdd) + bits("atsel", 2, 0, vdd) + pin("vcforce", "dc=0") + pin("vctest_en", "dc=%s" % vdd)
    t += pin("vctrl_test", "dc=%r" % v0, r="50") + "vbz (vbz 0) v dc=%r\nlbz (vbz vctrl) pll_l l=1e6\n" % v0
    t += "rbz (vbz vctrl) gf180_default_mod_r r=1\n"
    t += "vr (ckref 0) v dc=0\nvf (ckfb 0) v dc=0\nrat (atest 0) gf180_default_mod_r r=10M\nii (0 vctrl) i dc=0 mag=1\n"
    ctl = ("  options temp=%s op_nsiter=5\n  save v(vctrl) i(vbz) i(vmaf) i(vmdf) %s %s\n"
           % (temp, " ".join("i(vlfr%d)" % j for j in range(3)), " ".join("v(lfr%d)" % j for j in range(3))))
    for k, (lfr, icp, v) in enumerate(cases):
        for j in range(3):
            ctl += '  alter instance("vlfr%d") dc=%s\n' % (j, vdd if (lfr >> j) & 1 else 0)
        for j in range(4):
            ctl += '  alter instance("vicp%d") dc=%s\n' % (j, vdd if (icp >> j) & 1 else 0)
        ctl += ('  alter instance("vbz") dc=%r\n  alter instance("vvctrl_test") dc=%r\n  alter instance("vvctest_en") dc=%s\n'
                '  alter instance("rbz") r=1\n  analysis xt%d op store="xt%d"\n  alter instance("vvctest_en") dc=0\n'
                '  analysis st%d tran stop=60n step=50p maxstep=200p icmode="uic" ic="xt%d" store="idle%d"\n'
                '  alter instance("rbz") r=1e15\n'
                '  analysis op%d op nodeset="idle%d"\n  analysis ac%d ac nodeset="idle%d" from=1e3 to=1e9 mode="dec" points=40\n'
                % (v, v, vdd, k, k, k, k, k, k, k, k, k))
    name = "lz_%s_" % corner + hashlib.sha1(json.dumps(cases).encode()).hexdigest()[:10]
    assert LOWF.count(LF_INST) == 1
    lowf = LOWF.replace(LF_INST, "vmaf (vdda vdda_f) v dc=0\nvmdf (vddd vddd_f) v dc=0\n"
                        "xlf (vdda_f 0 vddd_f 0 vctrl lfr2 lfr1 lfr0) loop_filter\n")          # loop_filter's supplies metered
    d, fresh = simulate(design, work, name, t + lowf + "control\n" + ctl + "endc\n")
    if not fresh:
        return cached(d)
    out = dict(f=[], z=[], vdc=[], i_dc=[], r=[], c1=[], c2=[], p_lf=[], cases=[list(c) for c in cases])
    for k in range(len(cases)):
        r = raw(d, "ac%d" % k); f = np.real(np.asarray(r["frequency"])); z = np.asarray(r["vctrl"])
        out["f"] = [float("%.6g" % x) for x in f]
        out["z"].append([[float("%.6g" % x.real), float("%.6g" % x.imag)] for x in z])
        op = raw(d, "op%d" % k)
        out["vdc"].append(float(np.real(np.asarray(op["vctrl"])[0])))
        out["i_dc"].append(-float(np.real(np.asarray(op["vbz:flow(br)"])[0])))
        g = lambda name: float(np.real(np.asarray(op[name])[0]))
        out["p_lf"].append(vdd * (g("vmaf:flow(br)") + g("vmdf:flow(br)"))             # flow into the block's supply pins
                           + sum(g("lfr%d" % j) * -g("vlfr%d:flow(br)" % j) for j in range(3)))   # into its lfr pins
        R, c1, c2 = fit_rcc(f, z)
        out["r"].append(R); out["c1"].append(c1); out["c2"].append(c2)
    for f in glob.glob(os.path.join(d, "st*.raw")) + glob.glob(os.path.join(d, "xt*.raw")):
        os.remove(f)
    return finish(d, out)


def atest_force(design, work, corner, v0):
    """External tuning at v0 for 2 us, then mid-point force for 5 us, at icp = 15 with ckref at 20 MHz and ckfb at
    18 MHz running all the time (the PFD must be held in reset and the charge pump off in both modes): vctrl and
    the atest reading at the end of each phase, the mean of vctrl and its peak-to-peak variation over 1.5 to
    1.98 us (external tuning) and over 6.5 to 7 us (mid-point), and the power all sources deliver over the last
    100 ns of each phase ("p_xt", "p_force")."""
    mos, temp, vdd = CORNERS[corner]
    t = header("force paths", mos) + supplies(vdd) + modes(vdd) + bits("icp", 4, 15, vdd) + bits("lfr", 3, 4, vdd)
    t += bits("atsel", 2, 1, vdd)
    t += pin("vcforce", 'type="pulse" val0=0 val1=%s delay=2u rise=1n' % vdd)
    t += pin("vctest_en", 'type="pulse" val0=%s val1=0 delay=2u rise=1n' % vdd)
    t += pin("vctrl_test", "dc=%s" % v0, r="50")
    t += ('vr (ckref 0) v type="pulse" val0=0 val1=%s delay=3n rise=100p fall=100p width=%g period=%g\n'
          'vf (ckfb 0) v type="pulse" val0=0 val1=%s delay=7n rise=100p fall=100p width=%g period=%g\n'
          % (vdd, 0.5 / 20e6 - 100e-12, 1 / 20e6, vdd, 0.5 / 18e6 - 100e-12, 1 / 18e6))
    t += "rat (atest 0) gf180_default_mod_r r=10M\ncat (atest 0) gf180_default_mod_c c=10p\n"
    ctl = "  options temp=%s\n  save v(vctrl) v(atest) %s\n  analysis tr tran stop=7u step=100p maxstep=2n\n" % (temp, meter_saves(t))
    d, fresh = simulate(design, work, "force_%s_%g" % (corner, v0), t + LOWF + "control\n" + ctl + "endc\n")
    if not fresh:
        return cached(d)
    r = raw(d, "tr"); tt = vec(r, "time"); v = vec(r, "vctrl"); a = vec(r, "atest")
    g = lambda x, at: float(np.interp(at, tt, x))
    text = open(os.path.join(d, "bench.sim")).read()
    we, wf = (tt >= 1.5e-6) & (tt <= 1.98e-6), tt >= 6.5e-6
    return finish(d, dict(v_ext=g(v, 1.98e-6), atest_ext=g(a, 1.98e-6), v_force=g(v, 7e-6), vdd=vdd,
                          v_ext_mean=mean_over(tt, v, 1.5e-6, 1.98e-6), v_ext_pp=float(np.ptp(v[we])),
                          v_force_mean=mean_over(tt, v, 6.5e-6, 7e-6), v_force_pp=float(np.ptp(v[wf])),
                          p_xt=power_all(r, text, 1.88e-6, 1.98e-6), p_force=power_all(r, text, 6.9e-6, 7e-6)))


def atest_current(design, work):
    """Current out of atest into a 1.0 V source with atsel = 10 ("i") and with atsel = 00 ("i_off"), at the
    operating point (TT, external tuning mode); with atsel = 10 also the current pfd_cp sends on icp_mon into
    analog_test ("i_mon", metered between the two blocks)."""
    mos, temp, vdd = CORNERS["TT"]
    t = header("atest current", mos) + supplies(vdd) + modes(vdd) + bits("icp", 4, 7, vdd) + bits("lfr", 3, 4, vdd)
    t += bits("atsel", 2, 2, vdd) + pin("vcforce", "dc=0") + pin("vctest_en", "dc=%s" % vdd)
    t += pin("vctrl_test", "dc=%s" % VMID, r="50")
    t += "vr (ckref 0) v dc=0\nvf (ckfb 0) v dc=0\nvat (atest 0) v dc=1.0\nvqm (icp_mon icp_mon_t) v dc=0\n"
    lowf = LOWF.replace(" icp_mon vtail_mon ", " icp_mon_t vtail_mon ")          # analog_test's icp_mon pin through vqm
    ctl = ("  options temp=%s\n  save i(vat) i(vqm)\n  analysis op1 op\n  alter instance(\"vatsel1\") dc=0\n  analysis op2 op\n" % temp)
    d, fresh = simulate(design, work, "atest_i", t + lowf + "control\n" + ctl + "endc\n")
    if not fresh:
        return cached(d)
    cur = lambda a, s_="vat": float(np.real(np.asarray(raw(d, a)[s_ + ":flow(br)"])[0]))
    return finish(d, dict(i=cur("op1"), i_off=cur("op2"), i_mon=cur("op1", "vqm")))


# ----------------------------------------------------------------------------- clock path
CLK_INST = ("xdut (vdda 0 vddd 0 fref vcop vcon ckref ckfb pfd_ref_o pfd_fb_o foutp foutn rst_n pll_en pll_byp out_en "
            "ndiv7 ndiv6 ndiv5 ndiv4 ndiv3 ndiv2 ndiv1 ndiv0 refdiv1 refdiv0 postdiv1 postdiv0) clock_path\n")
CLK_LOADS = ("clp (foutp 0) gf180_default_mod_c c=50f\ncln (foutn 0) gf180_default_mod_c c=50f\n"
             "cmr (pfd_ref_o 0) gf180_default_mod_c c=50f\ncmf (pfd_fb_o 0) gf180_default_mod_c c=50f\n"
             "ckr (ckref 0) gf180_default_mod_c c=20f\nckf (ckfb 0) gf180_default_mod_c c=20f\n")


def _clk_bench(title, mos, vdd, fv, n, r, p, fref, duty, out_en, byp, control, amp=0.2, cm=1.1, sine=True, en=True, vco_dc=False):
    """clock_path alone. vcop / vcon: ideal complementary sines (vco_dc: both held at cm, as with the VCO off;
    sine=False: DC + AC for the admittance); fref through 50 ohm; every control pin through 1 kohm; rst_n
    rises at 1 ns."""
    T = 1 / fref
    t = header(title, mos) + "vdda (vdda 0) v dc=%s\nvddd (vddd 0) v dc=%s\n" % (vdd, vdd)
    t += pin("rst_n", 'type="pulse" val0=0 val1=%s delay=1n rise=100p' % vdd if sine else "dc=%s" % vdd)
    t += pin("pll_en", "dc=%s" % (vdd if en else 0)) + pin("pll_byp", "dc=%s" % (vdd if byp else 0))
    t += pin("out_en", out_en if isinstance(out_en, str) else "dc=%s" % (vdd if out_en else 0))
    if sine and vco_dc:
        t += "vsp (vcop 0) v dc=%s\nvsn (vcon 0) v dc=%s\n" % (cm, cm)
    elif sine:
        t += ('vsp (vcop 0) v type="sine" sinedc=%s ampl=%s freq=%s\nvsn (vcon 0) v type="sine" sinedc=%s ampl=%s freq=%s\n'
              % (cm, amp, fv, cm, -amp, fv))
    else:
        t += "vsp (vcop 0) v dc=%s mag=1\nvsn (vcon 0) v dc=%s\n" % (cm, cm)
    t += pin("fref", 'type="pulse" val0=0 val1=%s delay=0.3n rise=100p fall=100p width=%g period=%g' % (vdd, duty * T - 100e-12, T), r="50")
    t += bits("ndiv", 8, n, vdd) + bits("refdiv", 2, r - 1, vdd) + bits("postdiv", 2, int(round(math.log2(p))), vdd)
    return t + CLK_LOADS + CLK_INST + "control\n" + control + "endc\n"


def _periods(t, v, th, t_from):
    e = crossings(t, v, th)
    e = e[e > t_from]
    return e, np.diff(e)


def _widths(t, v, th, t_from):
    """Shortest high and low time after t_from (full pulses only)."""
    up = crossings(t, v, th, True); dn = crossings(t, v, th, False)
    up = up[up > t_from]; dn = dn[dn > t_from]
    hi = [dn[dn > u][0] - u for u in up if len(dn[dn > u])]
    lo = [up[up > x][0] - x for x in dn if len(up[up > x])]
    return (float(min(hi)) if hi else float("nan")), (float(min(lo)) if lo else float("nan"))


def _edges(t, v, vdd, t_from):
    """Longest 20-80 % rise time and fall time after t_from."""
    lo, hi = 0.2 * vdd, 0.8 * vdd
    m = t > t_from; tt, vv = t[m], v[m]
    out = []
    for rising in (True, False):
        a = crossings(tt, vv, lo if rising else hi, rising); b = crossings(tt, vv, hi if rising else lo, rising)
        d = [b[b > x][0] - x for x in a if len(b[b > x])]
        out.append(float(np.max(d)) if d else float("nan"))
    return out


CLK_NODES = ("vdda 0 vddd 0 fref vcop vcon ckref ckfb pfd_ref_o pfd_fb_o foutp foutn rst_n pll_en pll_byp out_en "
             "ndiv7 ndiv6 ndiv5 ndiv4 ndiv3 ndiv2 ndiv1 ndiv0 refdiv1 refdiv0 postdiv1 postdiv0").split()


def clk_run(design, work, corner, fv, n, r=1, p=1, fref=40e6, duty=0.5, nper=2, cm=1.1, tag="", stress=False, pts=40):
    """Dividers and outputs with 0.2 V sines at fv: periods of ckfb, ckref, the monitors and FOUTP counted in
    input periods, pulse widths of ckref / ckfb, output duty cycle and edges; with stress=True every node is
    saved and the largest device voltage of the run is added. pts: largest time step, in steps per input period."""
    mos, temp, vdd = CORNERS[corner]
    stop = max((nper * n + n + 60) / fv, (nper + 1.5) * r / fref if r > 1 else 0, (4 * p + 30) / fv)
    ctl = ("  options temp=%s\n  save %s\n"
           "  analysis tr tran stop=%g step=1p maxstep=%g\n"
           % (temp, "default" if stress else "v(ckfb) v(ckref) v(foutp) v(foutn) v(pfd_fb_o) v(pfd_ref_o)", stop, 1 / fv / pts))
    name = "clk_%s_f%g_n%d_r%d_p%d_d%g_cm%g%s" % (corner, fv / 1e9, n, r, p, duty, cm, tag)
    d, fresh = simulate(design, work, name, _clk_bench("clock path", mos, vdd, fv, n, r, p, fref, duty, 1, 0, ctl, cm=cm))
    if not fresh:
        return cached(d)
    rr = raw(d, "tr"); t = vec(rr, "time"); th = vdd / 2; t0 = 2e-9
    out = {}
    e, per = _periods(t, vec(rr, "ckfb"), th, t0)
    out["n_counts"] = [float(x * fv) for x in per]
    out["fb_hi"], out["fb_lo"] = _widths(t, vec(rr, "ckfb"), th, t0)
    e2, per2 = _periods(t, vec(rr, "pfd_fb_o"), th, t0)
    out["mon_fb_counts"] = [float(x * fv) for x in per2]
    e, per = _periods(t, vec(rr, "ckref"), th, t0)
    out["r_counts"] = [float(x * fref) for x in per]
    out["ref_hi"], out["ref_lo"] = _widths(t, vec(rr, "ckref"), th, t0)
    e3, per3 = _periods(t, vec(rr, "pfd_ref_o"), th, t0)
    out["mon_ref_counts"] = [float(x * fref) for x in per3]
    fp = vec(rr, "foutp"); fn = vec(rr, "foutn"); ts = stop - min(stop * 0.5, 12 * p / fv)
    e, per = _periods(t, fp, th, ts)
    out["p_counts"] = [float(x * fv) for x in per]
    m = (t >= e[0]) & (t <= e[-1]) if len(e) > 1 else np.zeros(len(t), bool)
    if m.sum() > 10:
        span = t[m][-1] - t[m][0]
        out["duty_p"] = float(np.trapezoid((fp[m] > th).astype(float), t[m]) / span)
        out["duty_n"] = float(np.trapezoid((fn[m] > th).astype(float), t[m]) / span)
        out["same_level"] = float(np.trapezoid(((fp[m] > th) == (fn[m] > th)).astype(float), t[m]) / span)
    out["tr_p"], out["tf_p"] = _edges(t, fp, vdd, ts)
    out["tr_n"], out["tf_n"] = _edges(t, fn, vdd, ts)
    if stress:
        out["stress"], out["stress_at"] = stress_scan(design, rr, [("clock_path", "xdut", CLK_NODES)])
    return finish(d, out)


def clk_gate(design, work, corner, fv, p, byp=False, fref=160e6, slots=8, shift=0.0, cm=1.1, en=True):
    """out_en switched on at `slots` different phases of the output clock (k/slots + shift of a period) and
    off 6.3 to 7.3 periods later: shortest high / low pulse on FOUTP and FOUTN relative to the nominal half
    period, the number of complete high pulses over the run, the highest output level from 5 to 8 periods
    after out_en falls, the largest fraction of the time the two outputs are at the same level between the
    first and the last rising edge of FOUTP of an on-interval, and the number of rising edges of the
    monitors and of ckfb and ckref after the first out_en edge next to the number a free-running divider gives
    (N = 10, R = 1, or R = 2 in bypass), with each of their periods in input periods ("<name>_counts": VCO
    periods for ckfb and pfd_fb_o, FREF periods for ckref and pfd_ref_o), and the largest
    relative deviation of the time between two rising edges of an output within an on-interval from the
    nominal output period. In bypass (byp=True) the VCO inputs are held at DC (the VCO is off in bypass),
    the output is FREF itself and the reference divider is set to 2; en=False holds pll_en low."""
    mos, temp, vdd = CORNERS[corner]
    fo = fref if byp else fv / p
    To = 1 / fo; slot = 16 * To; tstart = (4 * p + 40) / fv + 2e-9
    on = [tstart + k * slot + (k / float(slots) + shift) * To for k in range(slots)]
    off = [a + (6.3 + k / float(slots)) * To for k, a in enumerate(on)]
    wave = [0.0, 0.0]
    for a, b in zip(on, off):
        wave += [a, 0.0, a + 50e-12, vdd, b, vdd, b + 50e-12, 0.0]
    stop = tstart + slots * slot + 2 * To
    oe = 'type="pwl" wave=[%s]' % ", ".join("%.6g" % x for x in wave)
    ctl = ("  options temp=%s\n  save v(foutp) v(foutn) v(pfd_fb_o) v(pfd_ref_o) v(ckfb) v(ckref)\n"
           "  analysis tr tran stop=%g step=1p maxstep=%g\n" % (temp, stop, 1 / fv / 40))
    name = "clkg_%s_p%d_b%d_f%g_s%g%s" % (corner, p, int(byp), fref / 1e6, shift, "" if en else "_e0")
    r = 2 if byp else 1                                           # in bypass the output must not follow /R
    d, fresh = simulate(design, work, name, _clk_bench("clock gating", mos, vdd, fv, 10, r, p, fref, 0.5, oe, byp, ctl, cm=cm, en=en,
                                                       vco_dc=byp))
    if not fresh:
        return cached(d)
    rr = raw(d, "tr"); t = vec(rr, "time"); th = vdd / 2
    out = {}
    for nm in ("foutp", "foutn"):
        v = vec(rr, nm)
        up = crossings(t, v, th, True); dn = crossings(t, v, th, False)
        his = [dn[dn > u][0] - u for u in up if len(dn[dn > u])]
        los = [up[up > x][0] - x for x in dn if len(up[up > x])]
        out[nm + "_min_hi"] = float(min(his) / (To / 2)) if his else float("nan")
        out[nm + "_min_lo"] = float(min(los) / (To / 2)) if los else float("nan")
        out[nm + "_pulses"] = int(len(his))
        out[nm + "_pulses_min"] = int(min(sum(1 for u in up[(up > a) & (up < b + 2 * To)] if len(dn[(dn > u) & (dn < b + 3 * To)]))
                                          for a, b in zip(on, off)))
        per = [x for a, b in zip(on, off) for x in np.diff(up[(up > a) & (up < b + 2 * To)]) / To]
        out[nm + "_period_err"] = float(max(abs(x - 1) for x in per)) if per else float("nan")
        # level from 5 to 8 output periods after out_en falls (the outputs must have stopped by then)
        out[nm + "_off_max"] = max(float(np.max(v[(t > b + 5 * To) & (t < b + 8 * To)])) for b in off)
    fp = vec(rr, "foutp"); fn = vec(rr, "foutn"); up = crossings(t, fp, th, True)
    same = []
    for a, b in zip(on, off):                                     # complementary while the outputs run
        e = up[(up > a) & (up < b)]
        if len(e) >= 2:
            m = (t >= e[0]) & (t <= e[-1])
            same.append(float(np.trapezoid(((fp[m] > th) == (fn[m] > th)).astype(float), t[m]) / (t[m][-1] - t[m][0])))
    out["same_on"] = max(same) if len(same) == slots else float("nan")
    for nm, f, fin in (("pfd_fb_o", fv / 10, fv), ("pfd_ref_o", fref / r, fref), ("ckfb", fv / 10, fv), ("ckref", fref / r, fref)):
        e = crossings(t, vec(rr, nm), th)                         # rising edges after the first out_en edge
        e = e[e > tstart]
        out[nm + "_edges"] = int(len(e))
        out[nm + "_expected"] = float((stop - tstart) * f)
        out[nm + "_counts"] = [float(x * fin) for x in np.diff(e)]   # each period in input periods (N = 10, R)
    out["slots"] = slots
    return finish(d, out)


def clk_cin(design, work, f=1.28e9, cm=1.1, cms=(0.6, 1.1, 2.4)):
    """Small-signal input admittance at vcop and at vcon with the block enabled (TT), at each common-mode level
    of cms: capacitance (F) and conductance (S), each the value of largest magnitude over inputs and levels."""
    mos, temp, vdd = CORNERS["TT"]
    ctl = "  options temp=%s\n  save i(vsp) i(vsn)\n" % temp
    for k, c_ in enumerate(cms):
        ctl += ('  alter instance("vsp") dc=%s mag=1\n  alter instance("vsn") dc=%s mag=0\n  analysis ap%d ac values=[%g]\n'
                '  alter instance("vsp") mag=0\n  alter instance("vsn") mag=1\n  analysis an%d ac values=[%g]\n' % (c_, c_, k, f, k, f))
    text = _clk_bench("clock path input admittance", mos, vdd, f, 32, 1, 1, 40e6, 0.5, 1, 0, ctl, cm=cm, sine=False)
    d, fresh = simulate(design, work, "clkcin", text)
    if not fresh:
        return cached(d)
    y = [-np.asarray(raw(d, "%s%d" % (a, k))["%s:flow(br)" % src])[0] for k in range(len(cms))
         for a, src in (("ap", "vsp"), ("an", "vsn"))]                                  # current into the block for 1 V
    return finish(d, dict(c=max((float(x.imag / (2 * np.pi * f)) for x in y), key=abs), g=max((float(x.real) for x in y), key=abs)))


# ----------------------------------------------------------------------------- loop model
def zlf(f, R, C1, C2):
    """Impedance of R in series with C1, in parallel with C2."""
    s = 2j * np.pi * np.asarray(f, float)
    return (1 + s * R * C1) / (s * (C1 + C2) * (1 + s * R * C1 * C2 / (C1 + C2)))


def open_loop(f, icp, kvco, n, z):
    """T = Icp Z Kvco / (s N) for the loop-node impedance z at the frequencies f; Kvco in Hz/V."""
    s = 2j * np.pi * np.asarray(f, float)
    return icp * np.asarray(z) * kvco / (s * n)


def crossover_of(f, T):
    """Loop bandwidth (Hz): the highest frequency at which |T| falls through 1, interpolated on the logarithmic
    frequency axis; phase margin (degrees, -180 to 180): the angle of -T there. (nan, nan) without a crossing."""
    f = np.asarray(f, float); T = np.asarray(T); mag = np.abs(T)
    k = np.nonzero((mag[:-1] >= 1) & (mag[1:] < 1))[0]
    if len(k) == 0:
        return float("nan"), float("nan")
    k = int(k[-1])
    x = math.log(mag[k]) / (math.log(mag[k]) - math.log(mag[k + 1]))
    p0, p1 = (math.degrees(float(np.angle(-T[j]))) for j in (k, k + 1))
    p1 += 360 * round((p0 - p1) / 360)                           # the same branch as p0
    pm = (p0 + x * (p1 - p0) + 180) % 360 - 180
    return float(f[k] * (f[k + 1] / f[k]) ** x), float(pm)


def crossover(icp, kvco, n, R, C1, C2):
    """crossover_of() for a loop filter given as R, C1, C2."""
    f = np.logspace(3, 8.3, 5301)
    return crossover_of(f, open_loop(f, icp, kvco, n, zlf(f, R, C1, C2)))


def interp_c(fq, f, x):
    """Complex values x(f) interpolated at fq: magnitude and phase linear in log f."""
    lf = np.log(np.asarray(f, float)); lq = np.log(np.asarray(fq, float))
    return np.exp(np.interp(lq, lf, np.log(np.abs(x))) + 1j * np.interp(lq, lf, np.unwrap(np.angle(x))))


def closed_loop_noise(f, T, icp, kvco, n, R, C1, C2, l_vco_1m, s_icp, temp=300.15):
    """Phase noise L(f) in dBc/Hz at the VCO output for the open-loop gain T at the frequencies f: VCO
    (white FM, l_vco_1m at 1 MHz) + charge pump (current noise density s_icp) + thermal noise of the filter
    resistor (R in series with C1, across C2; C2 includes the VCO)."""
    f = np.asarray(f, float)
    hp = 1 / (1 + T); lp = T / (1 + T)
    s_vco = 2 * 10 ** (l_vco_1m / 10) * (1e6 / f) ** 2 * np.abs(hp) ** 2
    s_cp = s_icp * (2 * np.pi * n / icp) ** 2 * np.abs(lp) ** 2
    s = 2j * np.pi * f
    h_r = (1 / (s * C2)) / (R + 1 / (s * C1) + 1 / (s * C2))
    s_r = 4 * KB * temp * R * np.abs(h_r) ** 2 * (kvco / f) ** 2 * np.abs(hp) ** 2
    return 10 * np.log10((s_vco + s_cp + s_r) / 2)


def rms_jitter(f, L, f0, lo=1e4, hi=3e7):
    m = (f >= lo) & (f <= hi)
    return float(np.sqrt(np.trapezoid(2 * 10 ** (L[m] / 10), f[m])) / (2 * np.pi * f0))


def parabola(vs, fs):
    """Coefficients (f0, k1, k2) of f = f0 + k1 (v - 1.65) + k2 (v - 1.65)^2 through three points."""
    c = np.polyfit(np.asarray(vs) - VMID, np.asarray(fs), 2)
    return float(c[2]), float(c[1]), float(c[0])


def lock_point(par, ftarget):
    """Lock voltage in the window and KVCO (Hz/V) there, or (nan, nan)."""
    f0, k1, k2 = par
    v = np.linspace(VLO, VHI, 1701); f = f0 + k1 * (v - VMID) + k2 * (v - VMID) ** 2
    s = np.nonzero((f[:-1] - ftarget) * (f[1:] - ftarget) <= 0)[0]
    if len(s) == 0:
        return float("nan"), float("nan")
    k = s[0]
    vl = v[k] + (ftarget - f[k]) * (v[k + 1] - v[k]) / (f[k + 1] - f[k]) if f[k + 1] != f[k] else v[k]
    return float(vl), float(k1 + 2 * k2 * (vl - VMID))


def icp_of(code, measured):
    """Charge-pump current at a code from the measured currents at codes 0, 7, 15 (linear in between)."""
    return float(np.interp(code + 1, [1, 8, 16], measured))


def vkey(v):
    """A lock voltage as the benches take it (0.1 mV steps)."""
    return round(float(v), 4)


def loop_point(point, setting, f3, cvco=None, icp3=None, lz=None, i_cp=None):
    """Lock point and loop quantities of a frequency point (section 5 of the specification).

    setting: {"band", "capb", "icp", "lfr"}; f3: VCO frequency at VCTRL 0.8, 1.65, 2.5 V at that band / capb.
    With only these the result holds the parabola, the lock voltage and the KVCO there. For the loop gain add
    cvco: capacitance of the VCO at vctrl at the lock voltage (vco_cctrl); icp3: mean of I_UP and I_DN at
    icp 0, 7, 15 (VCTRL 1.65 V); lz: {"f", "z", "r", "c1", "c2"} of this point's lfr, icp and lock voltage
    from loop_z() (z: [re, im] per frequency); i_cp: the measured pump current at the point's icp, used instead of
    the interpolation of icp3. Returns None when a frequency is missing."""
    fref, r, n, p = FPOINTS[point]
    if not all(isinstance(x, float) and x > 0 for x in f3):
        return None
    par = parabola((VLO, VMID, VHI), f3)
    vl, kv = lock_point(par, fvco(point))
    out = dict(par=par, vlock=vl, kvco=kv, cctrl=cvco, fpfd=fref / r, n=n, bw=float("nan"), pm=float("nan"))
    if icp3 is not None and lz is not None and cvco is not None:
        f = np.asarray(lz["f"], float); z = np.asarray(lz["z"], float); z = z[:, 0] + 1j * z[:, 1]
        zt = 1 / (1 / z + 2j * np.pi * f * cvco)                  # the loop node with the VCO on it
        out.update(icp=icp_of(setting["icp"], icp3) if i_cp is None else i_cp, R=lz["r"], C1=lz["c1"], C2=lz["c2"] + cvco, f=f, zt=zt)
        if kv == kv and kv > 0:
            out["T"] = open_loop(f, out["icp"], kv, n, zt)
            out["bw"], out["pm"] = crossover_of(f, out["T"])
    return out


def system_noise(m, f0, l_vco_1m, sigma_q):
    """Closed-loop phase noise (dBc/Hz) at 100 kHz, 1 MHz, 10 MHz and RMS jitter (s, 10 kHz to 30 MHz) from a
    loop_point() result, the VCO white-FM level and the charge noise per period of the charge pump."""
    f = np.unique(np.concatenate((np.logspace(4, math.log10(3e7), 1401), [1e5, 1e6, 1e7])))
    L = closed_loop_noise(f, interp_c(f, m["f"], m["T"]), m["icp"], m["kvco"], m["n"], m["R"], m["C1"], m["C2"], l_vco_1m,
                          2 * sigma_q ** 2 * m["fpfd"])
    return [float(L[int(np.argmin(np.abs(f - x)))]) for x in (1e5, 1e6, 1e7)], rms_jitter(f, L, f0)


# ----------------------------------------------------------------------------- mixed-level closed loop
LEAK = 20e-9                             # A drawn from the loop node in every closed-loop bench
GAIN_TONES = (0.2e6, 0.4e6, 0.6e6, 0.8e6, 1.2e6, 1.6e6, 2.4e6)   # Hz, phase modulation of the reference in loop_gain


def _ref_wave(vdd, T, tstop, tau):
    """A reference clock as a piece-wise linear source: 100 ps edges, the rising edges (at half level) at
    2.05 ns + k T + tau(2.05 ns + k T)."""
    w = [0.0, 0.0]
    for k in range(int(math.ceil(tstop / T)) + 1):
        a = 2e-9 + k * T + tau(2.05e-9 + k * T)
        w += [a, 0.0, a + 100e-12, vdd, a + 100e-12 + 0.5 * T, vdd, a + 200e-12 + 0.5 * T, 0.0]
    return 'type="pwl" wave=[%s]' % ", ".join("%.13g" % x for x in w)


def _loop_run(design, work, name, point, icp, lfr, par, cin, v_start, tspan, t0, ph0, ref=None, leak=LEAK, meter=False):
    """Transistor-level bias_gen, pfd_cp, loop_filter and analog_test around the phase-domain VCO and divider
    model (TT), with `leak` amperes drawn from the loop node. ref: the reference source (default: a plain clock);
    meter: also save what power_all() needs (every source; the model's feedback clock through the 0 V source
    vfbm). Returns (folder, fresh, bench constants)."""
    mos, temp, vdd = CORNERS["TT"]
    fref, r, n, p = FPOINTS[point]
    fpfd = fref / r; ft = fpfd * n; T = 1 / fpfd; tstop = t0 + tspan
    f0, k1, k2 = par
    t = header("mixed-level loop", mos) + 'load "vco_div_beh.osdi"\n'
    t += ("model vcobeh vco_div_beh f0=%r v0=%r k1=%r k2=%r n=%r ftarget=%r vhi=%r cin=%r ph0=%r\n"
          % (f0, VMID, k1, k2, float(n), ft, vdd, cin, ph0))
    t += supplies(vdd) + modes(vdd) + bits("icp", 4, icp, vdd) + bits("lfr", 3, lfr, vdd) + bits("atsel", 2, 0, vdd)
    release = 'type="pulse" val0=%s val1=0 delay=%g rise=1n' % (vdd, t0)
    if v_start is None:
        t += pin("vcforce", release) + pin("vctest_en", "dc=0") + pin("vctrl_test", "dc=0", r="50")
    else:
        t += pin("vcforce", "dc=0") + pin("vctest_en", release) + pin("vctrl_test", "dc=%r" % v_start, r="50")
    t += "vref (ckref 0) v %s\n" % (ref or 'type="pulse" val0=0 val1=%s delay=2n rise=100p fall=100p width=%g period=%g' % (vdd, 0.5 * T, T))
    t += "ilk (vctrl 0) i dc=%g\n" % leak
    with open(os.path.join(HERE, "vco_div_beh.va")) as handle:
        va = handle.read()
    model = "xvco (vctrl ckfb_m fmon 0) vcobeh\nvfbm (ckfb_m ckfb) v dc=0\n" if meter else "xvco (vctrl ckfb fmon 0) vcobeh\n"
    saves = " " + meter_saves(t + model) if meter else ""         # every source, as in the full-chip power
    ctl = ("  options temp=%s abstol=1e-10\n  save v(vctrl) v(fmon)%s\n  analysis tr tran stop=%.10g step=20p maxstep=200p\n"
           % (temp, saves, tstop))
    d, fresh = simulate(design, work, name, t + LOWF + model + "control\n" + ctl + "endc\n",
                        extra={"vco_div_beh.va": va})
    return d, fresh, (fpfd, T, tstop, k1, k2)


def _loop_measure(d, fpfd, T, tstop, k1, k2, t0):
    """Frequency error per reference period, mean VCTRL and FPFD ripple over the last ten periods."""
    r_ = raw(d, "tr"); tt = vec(r_, "time"); vc = vec(r_, "vctrl"); fm = vec(r_, "fmon")
    edges = np.arange(t0, tstop, T)
    ci = np.concatenate(([0.0], np.cumsum(0.5 * (fm[1:] + fm[:-1]) * np.diff(tt))))
    ferr = np.diff(np.interp(edges, tt, ci)) / T                  # mean relative frequency error per reference period
    ws = tt > tstop - 10 * T
    vss, ts = vc[ws], tt[ws]
    vmean = float(np.trapezoid(vss, ts) / (ts[-1] - ts[0]))
    c = np.trapezoid((vss - vmean) * np.exp(-2j * np.pi * fpfd * ts), ts) * 2 / (ts[-1] - ts[0])
    kv = k1 + 2 * k2 * (vmean - VMID)
    spur = 20 * np.log10(max(abs(c) * abs(kv) / (2 * fpfd), 1e-30))
    return edges, ferr, vmean, float(spur)


def loop_lock(design, work, point, icp, lfr, par, cin, v_start=None, tspan=7.5e-6, t0=0.3e-6, tag=""):
    """Lock time (s). With v_start the loop starts in external-tuning mode at VCTRL = v_start and vctest_en
    falls at t0; without it the loop starts in mid-point mode and vcforce falls at t0. The phase of the
    model is set so that a feedback edge coincides with the first reference edge at least 5 ns after t0:
    the run measures the acquisition of the frequency step. Lock time runs from t0 to the end of the last
    reference period whose mean frequency error exceeds 100 ppm. Also the power all sources deliver over the
    last 1 us ("p_cl") and over the 100 ns before the release ("p_pre")."""
    name = "loop_%s_%s%s" % (point, "mid" if v_start is None else "%g" % v_start, tag)
    fref, r, n, p = FPOINTS[point]
    T = r / fref
    v0 = CORNERS["TT"][2] / 2 if v_start is None else v_start
    f_start = par[0] + par[1] * (v0 - VMID) + par[2] * (v0 - VMID) ** 2
    t_edge = 2.05e-9 + math.ceil((t0 + 5e-9 - 2.05e-9) / T) * T    # first reference edge at least 5 ns after the release
    ph0 = (-f_start / n * t_edge) % 1.0                            # the model's feedback edge falls on it
    d, fresh, k = _loop_run(design, work, name, point, icp, lfr, par, cin, v_start, tspan, t0, ph0, meter=True)
    if not fresh:
        return cached(d)
    edges, ferr, vmean, spur = _loop_measure(d, *k, t0)
    bad = np.nonzero(np.abs(ferr) > 100e-6)[0]
    tlock = float(edges[bad[-1] + 1] - t0) if len(bad) else 0.0
    r_ = raw(d, "tr"); text = open(os.path.join(d, "bench.sim")).read(); tend = k[2]
    return finish(d, dict(tlock=tlock, locked=bool(tlock < tspan - 1.0e-6), vctrl=vmean, ferr_end=float(np.mean(ferr[-10:])),
                          p_cl=power_all(r_, text, tend - 1.0e-6, tend), p_pre=power_all(r_, text, t0 - 100e-9, t0 - 5e-9)))


def loop_spur(design, work, point, icp, lfr, par, cin, tspan=3.0e-6, t0=0.3e-6, tag="", leak=LEAK):
    """Reference spur (dBc) of the locked loop. The run starts in external-tuning mode at the lock voltage
    with the feedback edges aligned to the reference edges, so that closing the loop at t0 causes almost
    no transient; the spur is 20 log10(KVCO V1 / (2 FPFD)), V1 being the amplitude of the FPFD component
    of vctrl over the last ten reference periods. Also the largest frequency error after t0, the mean
    frequency error over the last ten periods (the loop has to hold lock against the `leak` current), and
    the power (W) every source of the bench delivers (supplies, the bias current, the control pins, the
    reference and the model's feedback clock) over the last ten periods (p_cl) and over the 100 ns before the
    release, in external-tuning mode (p_xt)."""
    fref, r, n, p = FPOINTS[point]
    fpfd = fref / r
    vl, kv = lock_point(par, fvco(point))
    if vl != vl:
        return dict(error="the VCO does not reach the frequency of %s inside the VCTRL window" % point)
    ph0 = (-fpfd * 2.05e-9) % 1.0                                  # feedback edge on the first reference edge
    d, fresh, k = _loop_run(design, work, "spur_%s%s" % (point, tag), point, icp, lfr, par, cin, vl, tspan, t0, ph0,
                            leak=leak, meter=True)
    if not fresh:
        return cached(d)
    edges, ferr, vmean, spur = _loop_measure(d, *k, t0)
    r_ = raw(d, "tr"); T = r / fref; tend = k[2]
    text = open(os.path.join(d, "bench.sim")).read()
    return finish(d, dict(spur=spur, vctrl=vmean, vlock=vl, ferr_max=float(np.max(np.abs(ferr))),
                          ferr_end=float(np.mean(ferr[-10:])), leak=leak, p_cl=power_all(r_, text, tend - 10 * T, tend),
                          p_xt=power_all(r_, text, t0 - 100e-9, t0 - 5e-9)))


def loop_gain(design, work, point, icp, lfr, par, cin, amp=5e-12, tones=GAIN_TONES, t0=0.3e-6, tag=""):
    """Loop gain measured on the locked mixed-level loop. The run starts like loop_spur; from 1 us after the
    release the rising edges of the reference are shifted by tau(t) = amp x sum of sin(2 pi f (t - tm)) over the
    tones f (faded in over 0.5 us). y(t) = minus the time integral of the relative frequency error of the VCO
    is the time shift of the VCO; over the last 5 us its component at each tone is fitted (together with a
    constant and a slope) on a uniform grid of 16 samples per reference period. H = y / tau at each tone is
    the closed-loop transfer T / (1 + T), so T = H / (1 - H). Returns the measured bandwidth (Hz) and phase
    margin (degrees) from crossover_of() on the tones, |T| and the phase of T (degrees) per tone, |H| per
    tone, the RMS of what the fit leaves relative to amp, and the mean relative frequency error over the
    fitted span (the fitted slope), and the power all sources deliver over the fitted span ("p_cl")."""
    fref, r, n, p = FPOINTS[point]
    fpfd = fref / r; T = 1 / fpfd
    vl, kv = lock_point(par, fvco(point))
    if vl != vl:
        return dict(error="the VCO does not reach the frequency of %s inside the VCTRL window" % point)
    tm = t0 + 1.0e-6; tfit = tm + 1.5e-6; span = 5.0e-6; tstop = tfit + span
    tones = [float(f) for f in tones]

    def tau(t):
        if t <= tm:
            return 0.0
        env = 0.5 * (1 - math.cos(math.pi * min((t - tm) / 0.5e-6, 1.0)))
        return env * amp * sum(math.sin(2 * math.pi * f * (t - tm)) for f in tones)
    ph0 = (-fpfd * 2.05e-9) % 1.0                                  # feedback edge on the first reference edge
    d, fresh, k = _loop_run(design, work, "gain_%s%s" % (point, tag), point, icp, lfr, par, cin, vl, tstop - t0, t0, ph0,
                            ref=_ref_wave(CORNERS["TT"][2], T, tstop, tau), meter=True)
    if not fresh:
        return cached(d)
    r_ = raw(d, "tr"); tt = vec(r_, "time"); fm = vec(r_, "fmon"); vc = vec(r_, "vctrl")
    ci = np.concatenate(([0.0], np.cumsum(0.5 * (fm[1:] + fm[:-1]) * np.diff(tt))))
    tu = tfit + np.arange(int(round(span * fpfd * 16))) / (16 * fpfd)
    y = -np.interp(tu, tt, ci)
    cols = [np.ones(len(tu)), (tu - tfit) / span - 0.5]
    for f in tones:
        cols += [np.sin(2 * np.pi * f * (tu - tm)), np.cos(2 * np.pi * f * (tu - tm))]
    A = np.vstack(cols).T
    c, *_ = np.linalg.lstsq(A, y, rcond=None)
    H = (c[2::2] + 1j * c[3::2]) / amp
    Tm = H / (1 - H)
    bw, pm = crossover_of(tones, Tm)
    return finish(d, dict(bw=bw, pm=pm, tones=tones, t_mag=[float(abs(x)) for x in Tm],
                          t_deg=[float(np.degrees(np.angle(x))) for x in Tm], h_mag=[float(abs(x)) for x in H],
                          resid=float(np.std(y - A @ c) / amp), ferr=float(-c[1] / span), vctrl=mean_over(tt, vc, tfit, tstop), vlock=vl,
                          p_cl=power_all(r_, open(os.path.join(d, "bench.sim")).read(), tfit, tstop)))


# ----------------------------------------------------------------------------- full chip
TOP_WRAPPER = """subckt pll_atop (vdda vssa vddd vssd fref ibias foutp foutn atest vctrl_test rst_n pll_en pll_byp out_en ndiv7 ndiv6 ndiv5 ndiv4 ndiv3 ndiv2 ndiv1 ndiv0 refdiv1 refdiv0 postdiv1 postdiv0 icp3 icp2 icp1 icp0 lfr2 lfr1 lfr0 band capb4 capb3 capb2 capb1 capb0 vcforce vctest_en atsel1 atsel0 pfd_ref_o pfd_fb_o)
  xbias (vdda vssa vddd vssd ibias rst_n pll_en pll_byp vb0 vb1 vb2 vb3) bias_gen
  xpfd (vdda vssa vddd vssd ckref ckfb vctrl rst_n pll_en pll_byp vcforce vctest_en icp3 icp2 icp1 icp0 vb0 vb1 vb2 vb3 icp_mon) pfd_cp
  xlf (vdda vssa vddd vssd vctrl lfr2 lfr1 lfr0) loop_filter
  xvco (vdda vssa vddd vssd vctrl vcop vcon rst_n pll_en pll_byp band capb4 capb3 capb2 capb1 capb0 vb0 vb1 vb2 vb3 vtail_mon) vco
  xclk (vdda vssa vddd vssd fref vcop vcon ckref ckfb pfd_ref_o pfd_fb_o foutp foutn rst_n pll_en pll_byp out_en ndiv7 ndiv6 ndiv5 ndiv4 ndiv3 ndiv2 ndiv1 ndiv0 refdiv1 refdiv0 postdiv1 postdiv0) clock_path
  xtst (vdda vssa vddd vssd vctrl vctrl_test atest rst_n pll_en pll_byp vcforce vctest_en atsel1 atsel0 icp_mon vtail_mon vb0 vb1 vb2 vb3) analog_test
ends
"""
# the same wiring at the top level of a bench, with every block's two supply pins metered by 0 V sources
# (vma<x> / vmd<x> for x = b bias_gen, p pfd_cp, f loop_filter, t analog_test; vamv / vdmv the VCO; vamc / vdmc
# clock_path) and the vctrl pin of each block on vctrl metered too (vq<x>, vqv the VCO)
TOP_LOWF = {"bias_gen": "b", "pfd_cp": "p", "loop_filter": "f", "analog_test": "t"}


def _metered_lowf():
    out = ""
    for line in LOWF.strip().split("\n"):
        m = re.match(r"(x\w+) \(vdda 0 vddd 0 (.*)\) (\w+)$", line)
        x = TOP_LOWF[m.group(3)]
        pins = ["vctrl_" + x if q == "vctrl" else q for q in m.group(2).split()]
        out += "vma%s (vdda vdda_%s) v dc=0\nvmd%s (vddd vddd_%s) v dc=0\n" % (x, x, x, x)
        if "vctrl_" + x in pins:
            out += "vq%s (vctrl vctrl_%s) v dc=0\n" % (x, x)
        out += "%s (vdda_%s 0 vddd_%s 0 %s) %s\n" % (m.group(1), x, x, " ".join(pins), m.group(3))
    return out


TOP_BLOCKS = (_metered_lowf() + "vqv (vctrl vctrl_v) v dc=0\n" + VCO_INST.replace("xdut (", "xvco (").replace(" vctrl ", " vctrl_v ", 1)
              + "vamc (vdda vdda_c) v dc=0\nvdmc (vddd vddd_c) v dc=0\n"
              + CLK_INST.replace("xdut (vdda 0 vddd 0", "xclk (vdda_c 0 vddd_c 0"))
TOP_METERS = ["vma%s vmd%s" % (x, x) for x in "bpft"] + ["vamv vdmv", "vamc vdmc"]     # supply meters per block
TOP_MODES = ("rst_n", "pll_en", "pll_byp", "out_en", "vcforce", "vctest_en", "band")
TOP_CODES = (("ndiv", 8), ("refdiv", 2), ("postdiv", 2), ("icp", 4), ("lfr", 3), ("capb", 5), ("atsel", 2))


def _top_bench(title, mos, vdd, st, control, fref=40e6, override=None):
    """The six blocks wired as in pll_atop (TOP_BLOCKS) with every input driven through a resistance (controls
    1 kohm, fref and vctrl_test 50 ohm). st: pin levels (0 / 1), codes and "vtest". Returns (text, [(source,
    pin, dc volts)])."""
    T = 1 / fref
    t = header(title, mos) + supplies(vdd)
    src = [("vdda", "vdda", vdd), ("vddd", "vddd", vdd)]
    t += pin("fref", (override or {}).get("fref", 'type="pulse" val0=0 val1=%s delay=1n rise=100p fall=100p width=%g period=%g'
                                         % (vdd, 0.5 * T - 100e-12, T)), r="50")
    for name in TOP_MODES:
        level = vdd if st.get(name, 0) else 0
        t += pin(name, (override or {}).get(name, "dc=%s" % level)); src.append(("v" + name, name, level))
    for name, nb in TOP_CODES:
        t += bits(name, nb, int(st.get(name, 0)), vdd)
        src += [("v%s%d" % (name, k), "%s%d" % (name, k), vdd if (int(st.get(name, 0)) >> k) & 1 else 0) for k in range(nb)]
    t += pin("vctrl_test", "dc=%s" % st.get("vtest", VMID), r="50"); src.append(("vvctrl_test", "vctrl_test", st.get("vtest", VMID)))
    t += ("clp (foutp 0) gf180_default_mod_c c=50f\ncln (foutn 0) gf180_default_mod_c c=50f\n"
          "cmr (pfd_ref_o 0) gf180_default_mod_c c=50f\ncmf (pfd_fb_o 0) gf180_default_mod_c c=50f\n"
          "rat (atest 0) gf180_default_mod_r r=10M\n")
    return t + TOP_BLOCKS + "control\n" + control + "endc\n", src


def _top_saves(src):
    return " ".join("i(%s)" % s for s, _, _ in src) + " i(vfref) v(fref_s) v(ibias)"


def _top_power(t, r, src, a, b, k=None):
    """Mean power (W) delivered by all sources of a full-chip bench between a and b, and the sum of the
    absolute mean currents (A): supplies, control pins, vctrl_test, fref and the 10 uA bias source."""
    p, itot = 0.0, 0.0
    for name, _, volts in src:
        i = -mean_over(t, vec(r, name + ":flow(br)", k), a, b)
        p += volts * i; itot += abs(i)
    w = (t >= a) & (t <= b)
    ifr = -vec(r, "vfref:flow(br)", k)[w]; vfr = vec(r, "fref_s", k)[w]
    p += float(np.trapezoid(vfr * ifr, t[w]) / (t[w][-1] - t[w][0])); itot += abs(float(np.trapezoid(ifr, t[w]) / (t[w][-1] - t[w][0])))
    p += 10e-6 * mean_over(t, vec(r, "ibias", k), a, b)
    return float(p), float(itot + 10e-6)


def top_off(design, work, mode, fref=160e6, stop=60e-9):
    """Full chip in 'reset', 'shutdown' or 'bypass' (out_en high) with FREF running (TT): total current from all
    sources (A, without the 10 uA bias input), the same without the supply current of the clock path ("i_core"),
    highest output level, vctrl at the end, and the highest voltage of the bias input over the last 40 ns
    ("v_ibias_max")."""
    mos, temp, vdd = CORNERS["TT"]
    st = dict(rst_n=0 if mode == "reset" else 1, pll_en=1 if mode == "bypass" else 0, pll_byp=1 if mode == "bypass" else 0,
              out_en=1, vcforce=0, vctest_en=0, band=1, ndiv=32, icp=7, lfr=4, capb=16)
    text, src = _top_bench("full chip " + mode, mos, vdd, st, "", fref)
    ctl = ("  options temp=%s\n  save %s v(foutp) v(foutn) v(vctrl) i(vamc) i(vdmc)\n  analysis tr tran stop=%g step=10p maxstep=100p\n"
           % (temp, _top_saves(src), stop))
    text = text.replace("control\nendc\n", "control\n" + ctl + "endc\n")
    d, fresh = simulate(design, work, "topoff_%s" % mode, text)
    if not fresh:
        return cached(d)
    r = raw(d, "tr"); t = vec(r, "time")
    p, itot = _top_power(t, r, src, stop - 40e-9, stop)
    iclk = mean_over(t, vec(r, "vamc:flow(br)"), stop - 40e-9, stop) + mean_over(t, vec(r, "vdmc:flow(br)"), stop - 40e-9, stop)
    w = t >= stop - 40e-9
    return finish(d, dict(i=itot - 10e-6, i_core=itot - 10e-6 - abs(iclk), p=p, foutp=float(np.max(vec(r, "foutp"))),
                          foutn=float(np.max(vec(r, "foutn"))), vctrl=float(vec(r, "vctrl")[-1]), vdd=vdd,
                          v_ibias_max=float(np.max(vec(r, "ibias")[w]))))


def top_noise(design, work, corner, cfg, vtest, f_guess, ncyc=600, pts=64, scale=20.0, seed=1, fmin=5e4, tset=150e-9):
    """VCO phase noise in the full chip: the chip of top_run (TOP_BLOCKS) in external-tuning mode at the setting
    cfg (band, capb, icp, lfr; N = 32, R = P = 1, FREF 40 MHz, out_en high) with vctrl_test = vtest, at a corner,
    transient noise scaled by `scale` with a fixed step of 1 / (pts f_guess), ncyc periods after tset; analysed as
    vco_noise (_pn_measure). Every source and every block's supply is metered: the power of all sources ("power")
    and each block's supply power ("p_blk", keys as in top_run) over the analysed periods, and the supply current
    of bias_gen (A)."""
    mos, temp, vdd = CORNERS[corner]
    T0 = 1 / f_guess; h = T0 / pts
    stop = (round((tset + ncyc * T0) / h) + 0.5) * h
    st = dict(rst_n=1, pll_en=1, pll_byp=0, out_en=1, vcforce=0, vctest_en=1, band=cfg["band"], capb=cfg["capb"], icp=cfg["icp"],
              lfr=cfg["lfr"], ndiv=32, refdiv=0, postdiv=0, vtest=vtest)
    text, src = _top_bench("full chip noise", mos, vdd, st, "", 40e6)
    meters = " ".join("i(%s)" % m_ for pair in TOP_METERS for m_ in pair.split())
    ctl = ("  options temp=%s abstol=1e-9 tran_lteratio=1e6\n  save v(vcop) v(vcon) %s %s\n"
           "  analysis tr tran stop=%.12g step=%.12g maxstep=%.12g noisefmax=%g noisefmin=%g noisescale=%g noiseseed=%d\n"
           % (temp, meters, _top_saves(src), stop, h, h, 4 * f_guess, fmin, scale, seed))
    text = text.replace("control\nendc\n", "control\n" + ctl + "endc\n")
    d, fresh = simulate(design, work, "topnoise_%s" % corner, text)
    if not fresh:
        return cached(d)
    r = raw(d, "tr"); t = vec(r, "time"); dv = vec(r, "vcop") - vec(r, "vcon")
    out, tc = _pn_measure(r, t, dv, tset, ncyc, scale)
    if out is None:
        return finish(d, dict(f0=0.0, L1M=0.0, ncyc=int(len(tc))))
    out["i_bias"] = mean_over(t, vec(r, "vmab:flow(br)"), tc[0], tc[-1]) + mean_over(t, vec(r, "vmdb:flow(br)"), tc[0], tc[-1])
    out["power"], _ = _top_power(t, r, src, tc[0], tc[-1])
    out["p_blk"] = {}
    for pair in TOP_METERS:
        ma, md = pair.split()
        out["p_blk"][ma[-1]] = vdd * (mean_over(t, vec(r, ma + ":flow(br)"), tc[0], tc[-1]) + mean_over(t, vec(r, md + ":flow(br)"), tc[0], tc[-1]))
    return finish(d, out)


def top_icp(design, work, cfg, vtest):
    """The full chip (TOP_BLOCKS) at the setting cfg in external-tuning mode with vctrl_test = vtest (TT), atsel = 10
    and atest held at 1.0 V: the current out of atest (A) at the operating point, the charge pump's unit-current copy
    on icp_mon as analog_test passes it (compare atest_current, where the VCO is absent)."""
    mos, temp, vdd = CORNERS["TT"]
    fref, r, n, p = FPOINTS["F01"]
    st = dict(rst_n=1, pll_en=1, pll_byp=0, out_en=1, vcforce=0, vctest_en=1, band=cfg["band"], capb=cfg["capb"], icp=cfg["icp"],
              lfr=cfg["lfr"], ndiv=n, refdiv=r - 1, postdiv=0, atsel=2, vtest=vtest)
    text, src = _top_bench("full chip icp_mon", mos, vdd, st, "", fref)
    text = text.replace("rat (atest 0) gf180_default_mod_r r=10M\n", "vat (atest 0) v dc=1.0\n")
    ctl = "  options temp=%s\n  save i(vat)\n  analysis op1 op\n" % temp
    text = text.replace("control\nendc\n", "control\n" + ctl + "endc\n")
    d, fresh = simulate(design, work, "topicp", text)
    if not fresh:
        return cached(d)
    return finish(d, dict(i=float(np.real(np.asarray(raw(d, "op1")["vat:flow(br)"])[0]))))


def top_vco(design, work, corner, band, capb, vtest, stop=120e-9, step=25e-12, seed=1):
    """Full chip (TOP_BLOCKS) in external-tuning mode at a corner with vctrl_test = vtest, at a band / sub-band
    (N = 32, R = P = 1, FREF 40 MHz, out_en high, icp = 7, lfr = 4), transient noise, fixed step: frequency
    (Hz) and differential amplitude (V) of the VCO and its supply current (A) over the last 30 ns. The VCO
    runs here with every other block attached as in pll_atop."""
    mos, temp, vdd = CORNERS[corner]
    st = dict(rst_n=1, pll_en=1, pll_byp=0, out_en=1, vcforce=0, vctest_en=1, band=band, capb=capb, icp=7, lfr=4, ndiv=32,
              refdiv=0, postdiv=0, vtest=vtest)
    text, src = _top_bench("full chip vco", mos, vdd, st, "", 40e6)
    ctl = ("  options temp=%s abstol=1e-9 tran_lteratio=1e6\n  save v(vcop) v(vcon) i(vamv) i(vdmv)\n"
           "  analysis tr tran stop=%g step=%g maxstep=%g noisefmax=6e9 noisefmin=1e6 noisescale=1 noiseseed=%d\n"
           % (temp, stop, step, step, seed))
    text = text.replace("control\nendc\n", "control\n" + ctl + "endc\n")
    d, fresh = simulate(design, work, "topvco_%s_b%dc%d_v%g" % (corner, band, capb, vtest), text)
    if not fresh:
        return cached(d)
    r = raw(d, "tr"); t = vec(r, "time"); dv = vec(r, "vcop") - vec(r, "vcon")
    w = t > stop - 30e-9
    tc = crossings(t[w], dv[w])
    return finish(d, dict(f=float((len(tc) - 1) / (tc[-1] - tc[0])) if len(tc) > 5 else 0.0, amp_diff=float(0.5 * (dv[w].max() - dv[w].min())),
                          i_vco=mean_over(t, vec(r, "vamv:flow(br)"), stop - 30e-9, stop) + mean_over(t, vec(r, "vdmv:flow(br)"), stop - 30e-9, stop)))


def _fref_wave(vdd, fref, tstop, t_kick, kick):
    """FREF as a piece-wise linear source: the pulses of _top_bench (rising at 1 ns + k / fref, 100 ps edges),
    every pulse that starts at or after t_kick delayed by `kick`."""
    T = 1 / fref; w = [0.0, 0.0]
    for k in range(int(math.ceil(tstop / T)) + 1):
        a = 1e-9 + k * T
        a += kick if a >= t_kick else 0.0
        w += [a, 0.0, a + 100e-12, vdd, a + 0.5 * T, vdd, a + 0.5 * T + 100e-12, 0.0]
    return 'type="pwl" wave=[%s]' % ", ".join("%.13g" % x for x in w)


def _fref_edges(vdd, fref, stop, rises):
    """FREF as a piece-wise linear source: the pulses of _top_bench that end before `stop`, then pulses of half a
    reference period that rise at the times `rises` (100 ps edges)."""
    T = 1 / fref; w = [0.0, 0.0]; k = 0
    while 1e-9 + k * T + 0.5 * T + 100e-12 <= stop:
        a = 1e-9 + k * T
        w += [a, 0.0, a + 100e-12, vdd, a + 0.5 * T, vdd, a + 0.5 * T + 100e-12, 0.0]
        k += 1
    for a in rises:
        w += [a, 0.0, a + 100e-12, vdd, a + 0.5 * T, vdd, a + 0.5 * T + 100e-12, 0.0]
    return 'type="pwl" wave=[%s]' % ", ".join("%.13g" % x for x in w)


CHIP_GRID = 0.5e-9                 # s, sampling of vctrl in the closed-loop part of top_run (compared with loop_twin)


def top_step(design, work, cfg, vtest, fb_pre, ref_rise, stop=200e-9, step=10e-12, seed=1, closed=150e-9, lead=2e-9,
             t_kick=50e-9, kick=4e-9, after=2e-9):
    """top_run with the reference placed against the chip's own feedback clock. The bench of top_run (same FREF
    pulses, same noise seed) runs in external tuning until the release, which comes `after` the first rising edge
    of ckfb at or after `stop` that the pre-release rate of ckfb predicts (a line through fb_pre, the ckfb edges
    of top_run), so that the next edge of ckfb is about a reference period away. FREF pulses that would end after
    the release are left out; from the release on they come every reference period such that the first rising
    edge of ckref lies `lead` before that next edge of ckfb (the delay from FREF to ckref is taken from top_run's
    ckref crossings before its release, ref_rise), and from `t_kick` after the release on they come `kick` later.
    The phase detector then sees errors of about +lead and lead - kick: short pulses of the charge pump with
    VCTRL far from the rails, so that the loop node responds in proportion to the charge pump's current
    (compared with loop_twin in T1). Returns what top_run returns, with "stop" the release and "end" `closed`
    after it."""
    mos, temp, vdd = CORNERS["TT"]
    fref, r, n, p = FPOINTS["F01"]
    assert r == 1
    T = 1 / fref
    fb = np.asarray(fb_pre, float)
    slope, icept = np.polyfit(np.arange(len(fb)), fb, 1)
    pre = [x for x in ref_rise if x < stop]
    d_ref = float(np.median([x - (1e-9 + 50e-12 + math.floor((x - 1e-9 - 50e-12) / T) * T) for x in pre]))
    k = math.ceil((stop - icept) / slope)                          # the first predicted ckfb edge at or after stop
    rel = icept + k * slope + after                                 # the release
    a, rises = icept + (k + 1) * slope - lead - d_ref - 50e-12, []
    while a < rel + closed:
        rises.append(a + (kick if a >= rel + t_kick else 0.0))
        a += T
    return _top_run(design, work, cfg, vtest, "topstep", _fref_edges(vdd, fref, rel, rises), rel, step, seed, closed)


def top_run(design, work, cfg, vtest, stop=200e-9, step=10e-12, seed=1, closed=150e-9, t_kick=50e-9, kick=4e-9):
    """Full chip at the F01 setting in external-tuning mode with vctrl_test = vtest (TT) until `stop`. Over the
    last 40 ns before stop: frequencies of the VCO and of FOUTP, total power from all sources (W), duty cycle,
    longest 20-80 % edge and same-level fraction of FOUTP / FOUTN; over the last 30 ns: differential amplitude of
    the VCO (V) and supply current of the VCO alone (A), as in vco_point; from 0.6 x stop on: frequencies of the
    monitors and of ckref and ckfb (which drive the real pfd_cp here) and the shortest high or low time of ckref
    and ckfb. DC current into vctrl_test at the operating point (A) and its mean over whole VCO periods of the
    last 40 ns. Then vctest_en falls at `stop` and the loop runs closed for `closed`; FREF pulses from
    stop + t_kick on are `kick` later (a phase step). "power_cl": total power from all sources over the second
    half of the closed part. Supply power of each block ("p_blk_xt" over the last 40 ns before stop, "p_blk_cl"
    over the second half of the closed part; b bias_gen, p pfd_cp, f loop_filter, t analog_test, v vco,
    c clock_path); for loop_twin: the mean vctrl over the last 40 ns before stop, vctrl every CHIP_GRID from
    stop - 5 ns to the end ("v_cl"), the crossings of ckref through VDDD/2 from 3 reference periods before stop
    ("ref_rise", "ref_fall") and the rising crossings of ckfb in the 110 ns before stop ("fb_pre")."""
    mos, temp, vdd = CORNERS["TT"]
    fref, r, n, p = FPOINTS["F01"]
    return _top_run(design, work, cfg, vtest, "toprun", _fref_wave(vdd, fref, stop + closed, stop + t_kick, kick), stop, step, seed,
                    closed)


def _top_run(design, work, cfg, vtest, name, fref_wave, stop, step, seed, closed):
    """The full-chip run of top_run and top_step with the FREF source `fref_wave`."""
    mos, temp, vdd = CORNERS["TT"]
    fref, r, n, p = FPOINTS["F01"]
    st = dict(rst_n=1, pll_en=1, pll_byp=0, out_en=1, vcforce=0, vctest_en=1, band=cfg["band"], capb=cfg["capb"],
              icp=cfg["icp"], lfr=cfg["lfr"], ndiv=n, refdiv=r - 1, postdiv=0, vtest=vtest)
    end = stop + closed
    text, src = _top_bench("full chip run", mos, vdd, st, "", fref,
                           override=dict(vctest_en='type="pulse" val0=%s val1=0 delay=%g rise=1n' % (vdd, stop), fref=fref_wave))
    meters = " ".join("i(%s)" % m_ for pair in TOP_METERS for m_ in pair.split()) + " i(vqp) i(vqf) i(vqt) i(vqv)"
    ctl = ("  options temp=%s abstol=1e-9 tran_lteratio=1e6\n"
           "  save v(foutp) v(foutn) v(pfd_ref_o) v(pfd_fb_o) v(ckref) v(ckfb) v(vcop) v(vcon) v(vctrl) %s %s\n"
           "  analysis op1 op\n"
           "  analysis tr tran stop=%g step=%g maxstep=%g noisefmax=6e9 noisefmin=1e6 noisescale=1 noiseseed=%d\n"
           % (temp, meters, _top_saves(src) + " v(vctest_en_s)", end, step, step, seed))
    text = text.replace("control\nendc\n", "control\n" + ctl + "endc\n")
    d, fresh = simulate(design, work, name, text)
    if not fresh:
        return cached(d)
    rr = raw(d, "tr"); t = vec(rr, "time"); a, b = stop - 40e-9, stop
    dv = vec(rr, "vcop") - vec(rr, "vcon")

    def fr(v, th, a_):
        w = (t >= a_) & (t <= b); e = crossings(t[w], v[w], th)
        return float((len(e) - 1) / (e[-1] - e[0])) if len(e) > 2 else 0.0
    power, itot = _top_power(t, rr, src, a, b)
    src_cl = [(s_, pn_, 0.0 if s_ == "vvctest_en" else v_) for s_, pn_, v_ in src]      # vctest_en is at 0 V once released
    c0 = end - closed / 2
    power_cl, _ = _top_power(t, rr, src_cl, c0, end)

    def pblk(a_, b_):
        out = {}
        for pair in TOP_METERS:
            ma, md = pair.split()
            out[ma[-1]] = vdd * (mean_over(t, vec(rr, ma + ":flow(br)"), a_, b_)        # current into the block
                                 + mean_over(t, vec(rr, md + ":flow(br)"), a_, b_))
        return out
    i_vt = -float(np.real(np.asarray(raw(d, "op1")["vvctrl_test:flow(br)"])[0]))
    fp, fn = vec(rr, "foutp"), vec(rr, "foutn")
    q = {}
    e = crossings(t, fp, vdd / 2); e = e[(e > a) & (e < b)]
    m = (t >= e[0]) & (t <= e[-1]) if len(e) > 2 else np.zeros(len(t), bool)
    if m.sum() > 10:
        span = t[m][-1] - t[m][0]
        q = dict(duty_p=float(np.trapezoid((fp[m] > vdd / 2).astype(float), t[m]) / span),
                 duty_n=float(np.trapezoid((fn[m] > vdd / 2).astype(float), t[m]) / span),
                 same_level=float(np.trapezoid(((fp[m] > vdd / 2) == (fn[m] > vdd / 2)).astype(float), t[m]) / span),
                 edge=max(_edges(t[t <= b], fp[t <= b], vdd, a) + _edges(t[t <= b], fn[t <= b], vdd, a)))
    e = crossings(t, dv); e = e[(e > a) & (e < b)]                  # whole VCO periods of the last 40 ns
    i_tr = -mean_over(t, vec(rr, "vvctrl_test:flow(br)"), e[0], e[-1]) if len(e) > 2 else float("nan")
    w = (t > stop - 30e-9) & (t <= stop)
    vc = vec(rr, "vctrl"); ck = vec(rr, "ckref"); cf = vec(rr, "ckfb")
    t3 = stop - 3 * r / fref
    rise = crossings(t, ck, vdd / 2, True); fall = crossings(t, ck, vdd / 2, False); fb = crossings(t, cf, vdd / 2, True)
    grid = stop - 5e-9 + CHIP_GRID * np.arange(int(round((end - stop + 5e-9) / CHIP_GRID)) + 1)
    return finish(d, dict(fvco=fr(dv, 0.0, a), fout=fr(vec(rr, "foutp"), vdd / 2, a),
                          ffb=fr(vec(rr, "pfd_fb_o"), vdd / 2, stop * 0.6), fref_o=fr(vec(rr, "pfd_ref_o"), vdd / 2, stop * 0.6),
                          fckfb=fr(cf, vdd / 2, stop * 0.6), fckref=fr(ck, vdd / 2, stop * 0.6),
                          ck_hilo=min(min(_widths(t, vec(rr, nm), vdd / 2, stop * 0.6)) for nm in ("ckref", "ckfb")),
                          power=power, i_supply=-mean_over(t, vec(rr, "vdda:flow(br)"), a, b) - mean_over(t, vec(rr, "vddd:flow(br)"), a, b),
                          amp_diff=float(0.5 * (dv[w].max() - dv[w].min())),
                          i_vco=mean_over(t, vec(rr, "vamv:flow(br)"), stop - 30e-9, stop) + mean_over(t, vec(rr, "vdmv:flow(br)"), stop - 30e-9, stop),
                          i_vctrl_dc=i_vt, i_vctrl_tr=i_tr, vdd=vdd, power_cl=power_cl, p_blk_xt=pblk(a, b), p_blk_cl=pblk(c0, end),
                          stop=stop, end=end, vtest=vtest, vctrl_xt=mean_over(t, vc, a, b), grid0=float(grid[0]),
                          v_cl=[round(float(x), 6) for x in np.interp(grid, t, vc)],
                          ref_rise=[float(x) for x in rise[rise > t3]], ref_fall=[float(x) for x in fall[fall > t3]],
                          fb_pre=[float(x) for x in fb[(fb > stop - 110e-9) & (fb < stop)]], fb_post=[float(x) for x in fb[fb >= stop]],
                          i_vq_cl={x: -mean_over(t, vec(rr, "vq%s:flow(br)" % x), stop, end) for x in "pftv"}, **q))


def loop_twin(design, work, icp, lfr, par, cin, vtest, vctrl_xt, stop, end, ref_rise, ref_fall, fb_pre, grid0, point="F01", tag=""):
    """The closed-loop part of top_run again, with the phase-domain VCO and divider model instead of the VCO
    and clock_path (TT; bias_gen, pfd_cp, loop_filter and analog_test at transistor level, as in loop_spur).
    External tuning at vtest until `stop`, then closed loop until `end`. The reference is the chip's ckref
    (its measured crossings, 100 ps edges; periodic before the first one given). The model's frequency is the
    parabola `par` shifted so that at the chip's VCTRL before the release (vctrl_xt) it equals N times the
    rate of the chip's ckfb edges `fb_pre`, and its phase puts a feedback edge on them; cin as in loop_spur, no
    added leakage. Returns vctrl every CHIP_GRID from grid0 ("v_cl"), the rising ckfb crossings after stop
    ("fb_post"), the power all sources deliver over the last 40 ns before stop ("p_xt") and over the second
    half of the closed part ("p_cl"), and the supply power of the four blocks over the last 40 ns before stop
    ("p_sup_xt": they are the only ones on the supplies here). tag: added to the folder name (the replica of
    top_step)."""
    mos, temp, vdd = CORNERS["TT"]
    fref, r, n, p = FPOINTS[point]
    T = r / fref
    fb_pre = np.asarray(fb_pre, float)
    slope, icept = np.polyfit(np.arange(len(fb_pre)), fb_pre, 1)
    f_model = n / slope
    f0, k1, k2 = [float(x) for x in par]
    x = vctrl_xt - VMID
    par_c = (float(f0 + f_model - (f0 + k1 * x + k2 * x * x)), k1, k2)
    ph0 = float((-(f_model / n) * icept) % 1.0)
    rise, fall = list(ref_rise), list(ref_fall)
    while rise[0] > 2e-9 + T:                                      # periodic before the measured edges
        rise.insert(0, rise[0] - T)
    while fall and fall[0] > rise[0]:
        fall.insert(0, fall[0] - T)
    fall = [f_ for f_ in fall if f_ > rise[0]]
    ev = sorted([(x_, 1) for x_ in rise] + [(x_, 0) for x_ in fall])
    w = [0.0, 0.0]
    for tx, up in ev:
        w += [tx - 50e-12, 0.0 if up else vdd, tx + 50e-12, vdd if up else 0.0]
    ref = 'type="pwl" wave=[%s]' % ", ".join("%.13g" % v_ for v_ in w)
    d, fresh, kk = _loop_run(design, work, "twin_%s%s" % (point, tag), point, icp, lfr, par_c, cin, vtest, end - stop, stop, ph0,
                             ref=ref, leak=0.0, meter=True)
    if not fresh:
        return cached(d)
    rr = raw(d, "tr"); t = vec(rr, "time"); vc = vec(rr, "vctrl")
    text = open(os.path.join(d, "bench.sim")).read()
    grid = grid0 + CHIP_GRID * np.arange(int(round((end - grid0) / CHIP_GRID)) + 1)
    fb = crossings(t, vec(rr, "ckfb"), vdd / 2, True)
    sup = -vdd * (vec(rr, "vdda:flow(br)") + vec(rr, "vddd:flow(br)"))     # bias_gen, pfd_cp, loop_filter, analog_test
    return finish(d, dict(v_cl=[round(float(x_), 6) for x_ in np.interp(grid, t, vc)], fb_post=[float(x_) for x_ in fb[fb >= stop]],
                          p_xt=power_all(rr, text, stop - 40e-9, stop), p_cl=power_all(rr, text, end - (end - stop) / 2, end),
                          p_sup_xt=mean_over(t, sup, stop - 40e-9, stop), f_model=f_model, ph0=ph0))


# ----------------------------------------------------------------------------- one measurement
def run_job(func, design, work, kw):
    """Run a measurement function of this module and return its result, or {"error": text} when it raises
    (a failed simulation is a result, not a crash)."""
    try:
        return globals()[func](design, work, **kw)
    except Exception as exc:
        return dict(error="%s: %s" % (type(exc).__name__, str(exc)[-600:]))


def warm(dst):
    """Fill the compiled-model folder `dst` for every process corner (run when the image is built)."""
    global OSDI_DIRS
    OSDI_DIRS = [dst]
    os.makedirs(dst, exist_ok=True)
    work = tempfile.mkdtemp()
    tail = "r1 (a 0) gf180_default_mod_r r=1k\nv1 (a 0) v dc=1\ncontrol\n  analysis op1 op\nendc\n"
    for corner, mm in [(c, False) for c in PASSIVE] + [("tt", True)]:
        d = os.path.join(work, "%s%d" % (corner, mm))
        os.makedirs(d)
        text = header("warm", corner)
        if mm:
            text = text.replace('include "design.lib"', 'include "design_mm.lib"')
        open(os.path.join(d, "dut.sim"), "w").close()
        with open(os.path.join(d, "bench.sim"), "w") as handle:
            handle.write(text + tail)
        run_vacask(os.path.join(d, "bench.sim"))
    with open(os.path.join(HERE, "vco_div_beh.va")) as handle:
        compiled(handle.read())
    shutil.rmtree(work, ignore_errors=True)
    print("compiled models: " + ", ".join(sorted(os.listdir(dst))))


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--warm":
    warm(sys.argv[2])
