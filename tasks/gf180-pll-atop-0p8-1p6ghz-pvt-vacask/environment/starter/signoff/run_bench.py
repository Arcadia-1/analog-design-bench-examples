#!/usr/bin/env python3
"""Run one bench of the PLL task the way grading does and print every value the grader takes from it.

Usage, from /app:

  python3 signoff/run_bench.py list                       the benches and their arguments
  python3 signoff/run_bench.py check                      eligibility and planning area
  python3 signoff/run_bench.py <bench> key=value ...      one bench, for example
      vco_point corner=TT band=1 capb=14 vctrl=1.65
      vco_point corner=FAST-COLD band=1 capb=0 vctrl=2.5 stress=true
      clk_run corner=SLOW-HOT fv=1.68e9 n=255
      loop_z cases=[[4,7,1.65],[4,7,2.5]]
  python3 signoff/run_bench.py system point=F01 [start=lo|hi|mid|<volts>]
      lock point, loop bandwidth, phase margin, lock time, reference spur and measured loop gain of a
      frequency point with the settings of config.json (plus closed-loop phase noise and jitter for F01);
      runs the benches it needs
  python3 signoff/run_bench.py chip
      top_run and top_step at the F01 setting of config.json and their replicas loop_twin: power per block,
      the closed-loop VCTRL of the chip against the replica (T1, T2); runs the benches it needs
  python3 signoff/run_bench.py deck testbench/<file>.sim  run a bench file as it is and keep its raw files

Options: --design FILE (pll_blocks.sim)  --config FILE (config.json)  --work DIR (runs)  --keep-raw

Every bench is a function of signoff/pll_signoff.py; a bench writes its files into <work>/<name>/ (bench.sim
is the VACASK input) and reuses the stored result while neither the bench nor the blocks it uses change.
Exit codes: 0 done, 2 the netlist check or a simulation failed.
"""
import argparse
import inspect
import json
import os
import shutil
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_circuit as cc
import pll_signoff as ps

BENCHES = ("vco_point", "vco_noise", "vco_push", "vco_tune", "vco_cctrl", "cp_static", "cp_phase", "cp_noise", "cp_mc", "cp_cin", "loop_z",
           "atest_force", "atest_current", "clk_run", "clk_gate", "clk_cin", "loop_lock", "loop_spur", "loop_gain", "top_off", "top_run", "top_step", "top_icp", "loop_twin", "top_vco",
           "top_noise")


def value(text):
    try:
        return json.loads(text)
    except ValueError:
        return text


def show(result):
    for key, val in result.items():
        text = json.dumps(val)
        if len(text) > 2000:                                       # long tables (loop_z: the impedance per frequency)
            text = text[:600] + " ... (%d characters; call the function from Python for all of it)" % len(text)
        print("  %-16s %s" % (key, text))


def system(args, kw):
    """Composite bench: the system checks of one frequency point."""
    pt = kw.get("point", "F01"); start = str(kw.get("start", "lo"))
    cfg = json.load(open(args.config))[pt]
    run = lambda func, **k: getattr(ps, func)(args.design, args.work, **k)
    f3 = [run("vco_point", corner="TT", band=cfg["band"], capb=cfg["capb"], vctrl=v)["f"] for v in (ps.VLO, ps.VMID, ps.VHI)]
    m = ps.loop_point(pt, cfg, f3)
    if m is None:
        print("the VCO does not oscillate at this setting"); return 2
    print("%s with %s" % (pt, json.dumps(cfg)))
    print("  f(0.8, 1.65, 2.5 V)  %s GHz" % ", ".join("%.4f" % (x / 1e9) for x in f3))
    print("  lock voltage         %.3f V" % m["vlock"])
    if m["vlock"] != m["vlock"]:
        return 0
    v = ps.vkey(m["vlock"])
    cctrl = run("vco_cctrl", cases=[[cfg["band"], cfg["capb"], v]])["c"][0]
    lz = run("loop_z", cases=[[cfg["lfr"], cfg["icp"], v]])
    cps = [run("cp_static", corner="TT", icp=i) for i in (0, 7, 15)]
    own = run("cp_static", corner="TT", icp=cfg["icp"])
    m = ps.loop_point(pt, cfg, f3, cctrl, [0.5 * (x["up"][1] + x["dn"][1]) for x in cps],
                      dict(f=lz["f"], z=lz["z"][0], r=lz["r"][0], c1=lz["c1"][0], c2=lz["c2"][0]),
                      i_cp=0.5 * (own["up"][1] + own["dn"][1]))
    print("  KVCO at lock         %.2f MHz/V" % (m["kvco"] / 1e6))
    print("  I_CP                 %.1f uA" % (m["icp"] * 1e6))
    print("  loop node at lock    fitted R %.2f kohm, C1 %.2f pF, C2 %.2f pF (C2 includes %.2f pF of the VCO)"
          % (m["R"] / 1e3, m["C1"] * 1e12, m["C2"] * 1e12, cctrl * 1e12))
    print("  loop bandwidth       %.3f MHz" % (m["bw"] / 1e6))
    print("  phase margin         %.1f degrees" % m["pm"])
    if start == "mid":
        v0 = None
    elif start in ("lo", "hi"):
        v0 = ps.VLO if start == "lo" else ps.VHI
    else:
        v0 = float(start)
    lk = run("loop_lock", point=pt, icp=cfg["icp"], lfr=cfg["lfr"], par=m["par"], cin=cctrl, v_start=v0)
    print("  lock from %-10s %s, lock time %.2f us, VCTRL %.3f V" % ("mid-point" if v0 is None else "%.2f V" % v0,
                                                                      "locked" if lk["locked"] else "NOT LOCKED", lk["tlock"] * 1e6, lk["vctrl"]))
    sp = run("loop_spur", point=pt, icp=cfg["icp"], lfr=cfg["lfr"], par=m["par"], cin=cctrl)
    print("  reference spur       %.1f dBc (frequency error at the end %.1f ppm, largest after closing the loop %.0f ppm)"
          % (sp["spur"], sp["ferr_end"] * 1e6, sp["ferr_max"] * 1e6))
    g = run("loop_gain", point=pt, icp=cfg["icp"], lfr=cfg["lfr"], par=m["par"], cin=cctrl)
    print("  measured loop gain   bandwidth %.3f MHz, phase margin %.1f degrees; |T| at %s MHz: %s"
          % (g["bw"] / 1e6, g["pm"], "/".join("%g" % (f / 1e6) for f in g["tones"]), " ".join("%.2f" % x for x in g["t_mag"])))
    if pt == "F01":
        pn = run("top_noise", corner="TT", cfg=cfg, vtest=v, f_guess=ps.fvco(pt))
        sq = run("cp_noise", icp=cfg["icp"], vc=v)["sigma_q"]
        L, jit = ps.system_noise(m, ps.fvco(pt), pn["L1M"], sq)
        print("  VCO white-FM level   %.2f dBc/Hz referred to 1 MHz" % pn["L1M"])
        print("  charge noise         %.1f aC per period" % (sq * 1e18))
        print("  closed-loop noise    %.1f / %.1f / %.1f dBc/Hz at 100 kHz / 1 MHz / 10 MHz" % tuple(L))
        print("  RMS jitter           %.1f fs" % (jit * 1e15))
    return 0


def chip(args, kw):
    """Composite bench: top_run and top_step at the F01 setting and their mixed-level replicas loop_twin (T1, T2)."""
    cfg = json.load(open(args.config))["F01"]
    run = lambda func, **k: getattr(ps, func)(args.design, args.work, **k)
    f3 = [run("vco_point", corner="TT", band=cfg["band"], capb=cfg["capb"], vctrl=v)["f"] for v in (ps.VLO, ps.VMID, ps.VHI)]
    m = ps.loop_point("F01", cfg, f3)
    if m is None or m["vlock"] != m["vlock"]:
        print("no lock voltage for F01"); return 2
    v = ps.vkey(m["vlock"])
    cctrl = run("vco_cctrl", cases=[[cfg["band"], cfg["capb"], v]])["c"][0]
    ch = run("top_run", cfg=cfg, vtest=v)
    st = run("top_step", cfg=cfg, vtest=v, fb_pre=ch["fb_pre"], ref_rise=ch["ref_rise"])
    print("F01 chip at VCTRL %.4f V: FVCO %.4f GHz, power %.2f mW before the release, %.2f mW closed loop (top_step %.2f mW)" %
          (v, ch["fvco"] / 1e9, ch["power"] * 1e3, ch["power_cl"] * 1e3, st["power_cl"] * 1e3))
    print("  supply power per block before the release (mW): " + ", ".join("%s %.3f" % (k, x * 1e3) for k, x in ch["p_blk_xt"].items()))
    for name, c, tag in (("top_run", ch, ""), ("top_step", st, "_step")):
        tw = run("loop_twin", icp=cfg["icp"], lfr=cfg["lfr"], par=m["par"], cin=cctrl, vtest=v, vctrl_xt=c["vctrl_xt"], stop=c["stop"],
                 end=c["end"], ref_rise=c["ref_rise"], ref_fall=c["ref_fall"], fb_pre=c["fb_pre"], grid0=c["grid0"], tag=tag)
        g = c["grid0"] + ps.CHIP_GRID * np.arange(len(c["v_cl"]))
        sel = g >= c["stop"]
        vc, vt = np.asarray(c["v_cl"])[sel], np.asarray(tw["v_cl"])[sel]
        print("  %s: loop_twin power (mW) %.3f before the release, %.3f closed loop" % (name, tw["p_xt"] * 1e3, tw["p_cl"] * 1e3))
        print("  %s: VCTRL after the release: RMS chip - twin %.1f mV, RMS excursion of the twin %.1f mV" %
              (name, 1e3 * np.sqrt(np.mean((vc - vt) ** 2)), 1e3 * np.sqrt(np.mean((vt - vt[0]) ** 2))))
        print("  time (ns)  chip (V)  twin (V)")
        for k in range(0, len(vc), 10):
            print("  %8.1f  %8.4f  %8.4f" % (g[sel][k] * 1e9, vc[k], vt[k]))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("bench")
    parser.add_argument("args", nargs="*")
    parser.add_argument("--design", default="pll_blocks.sim")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--work", default="runs")
    parser.add_argument("--keep-raw", action="store_true", help="keep the raw files of the run")
    args = parser.parse_args()
    if args.bench == "list":
        for name in BENCHES:
            func = getattr(ps, name)
            sig = [p for p in inspect.signature(func).parameters.values() if p.name not in ("design", "work")]
            print("%s %s" % (name, " ".join(p.name + ("" if p.default is p.empty else "=%s" % (p.default,)) for p in sig)))
            print("    " + " ".join((func.__doc__ or "").split()))
        print("corners: " + ", ".join("%s = %s / %s C / %s V" % ((k,) + v) for k, v in ps.CORNERS.items()))
        return 0
    subckts, errors = cc.check_file(args.design)
    if args.bench == "check" or errors:
        for error in errors:
            print("ERROR: " + error)
        if not errors:
            per, total, inductors = cc.area(subckts)
            for block, val in per.items():
                print("%-12s %8.4f mm2" % (block, val * 1e6))
            print("%-12s %8.4f mm2  (limit %.2f mm2, %d inductor(s))\nOK" % ("total", total * 1e6, cc.AREA_MAX * 1e6, inductors))
        return 2 if errors else 0
    kw = dict((a.split("=", 1)[0], value(a.split("=", 1)[1])) for a in args.args if "=" in a)
    os.makedirs(args.work, exist_ok=True)
    ps.KEEP_RAW = args.keep_raw
    try:
        if args.bench == "deck":
            deck = args.args[0]
            d = os.path.join(args.work, "deck_" + os.path.splitext(os.path.basename(deck))[0])
            os.makedirs(d, exist_ok=True)
            for f in os.listdir(d):                                        # no raw file from an earlier run
                if f.endswith(".raw"):
                    os.remove(os.path.join(d, f))
            shutil.copy(deck, os.path.join(d, "bench.sim")); shutil.copy(args.design, os.path.join(d, "dut.sim"))
            va = os.path.join(HERE, "vco_div_beh.va")
            shutil.copy(va, d)
            shutil.copy(ps.compiled(open(va).read()), os.path.join(d, "vco_div_beh.osdi"))
            print(ps.run_vacask(os.path.join(d, "bench.sim"))[-1500:])
            raws = sorted(f for f in os.listdir(d) if f.endswith(".raw"))
            print("raw files: " + (", ".join(raws) or "none") + " in " + d)
            return 0 if raws else 2
        if args.bench == "system":
            return system(args, kw)
        if args.bench == "chip":
            return chip(args, kw)
        if args.bench not in BENCHES:
            print("unknown bench %s; try: run_bench.py list" % args.bench)
            return 2
        result = getattr(ps, args.bench)(args.design, args.work, **kw)
        print("%s %s" % (args.bench, " ".join(args.args)))
        show(result)
    except RuntimeError as exc:
        print("RUN FAILED: %s" % exc)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
