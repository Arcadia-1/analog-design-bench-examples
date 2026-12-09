#!/usr/bin/env python3
"""Simulate a public bench the way grading does, apply signoff rules, and print every metric.

Usage, from /app:
  python3 signoff/run_bench.py testbench/tb_dc_tt.sim [--corner ss]
  python3 signoff/run_bench.py testbench/tb_load_tt.sim [--corner ff]
  python3 signoff/run_bench.py testbench/tb_step_tt.sim [--corner fs] [--vdd 2.5] [--temp -40]
  python3 signoff/run_bench.py testbench/tb_start_tt.sim [--corner ss] [--vdd 2.5] [--temp -40]

Exit codes: 0 clean run, 2 netlist check or simulation failed, 3 a signoff rule is broken.
"""
import argparse
import re
import sys

import ref70_signoff as rs


def rewrite(deck, corner=None, vdd=None, temp=None):
    if corner:
        mos, hbt, res, cap = rs.CORNERS[corner]
        deck = re.sub(r'^(\s*include\s+"cornerMOShv\.lib"\s+section=)\S+', rf"\g<1>{mos}", deck, flags=re.M)
        deck = re.sub(r'^(\s*include\s+"cornerMOSlv\.lib"\s+section=)\S+', rf"\g<1>{mos}", deck, flags=re.M)
        deck = re.sub(r'^(\s*include\s+"cornerHBT\.lib"\s+section=)\S+', rf"\g<1>{hbt}", deck, flags=re.M)
        deck = re.sub(r'^(\s*include\s+"cornerRES\.lib"\s+section=)\S+', rf"\g<1>{res}", deck, flags=re.M)
        deck = re.sub(r'^(\s*include\s+"cornerCAP\.lib"\s+section=)\S+', rf"\g<1>{cap}", deck, flags=re.M)
    if vdd is not None:
        v = f"{vdd:g}"
        deck = re.sub(r"^(\s*vdd\s+\(vin 0\)\s+vsource\s+dc=)([0-9.eE+-]+)", rf"\g<1>{v}", deck, flags=re.M)
        deck = re.sub(r"^(\s*vensrc\s+\(ensrc 0\)\s+vsource\s+dc=)([0-9.eE+-]+)", rf"\g<1>{v}", deck, flags=re.M)
        deck = re.sub(r'^(\s*alter\s+instance\("(?:vdd|vensrc)"\)\s+type="pulse".*\bval0=)(?!0(?:\s|$))\S+', rf"\g<1>{v}", deck, flags=re.M)
        deck = re.sub(r'^(\s*alter\s+instance\("(?:vdd|vensrc)"\)\s+type="pulse".*\bval1=)(?!0(?:\s|$))\S+', rf"\g<1>{v}", deck, flags=re.M)
        deck = re.sub(r'^(\s*alter\s+instance\("(?:vdd|vensrc)"\)\s+type="dc"\s+dc=)\S+', rf"\g<1>{v}", deck, flags=re.M)
    if temp is not None:
        deck = re.sub(r"^(\s*options\s+temp=)\S+", rf"\g<1>{temp:g}", deck, flags=re.M)
    return deck


def show_dc(label, m):
    print(label)
    v25 = m["v25"]
    if 3.0 in v25:
        print(f"  Vout(25 C, 3.0 V):          {v25[3.0]:.5f} V  (err {(v25[3.0]/rs.VREF_NOM - 1)*100:+.3f}%)")
    all_v = list(m["tc_vout"].values())
    print(f"  Vout range (TC sweep):      {min(all_v):.5f} .. {max(all_v):.5f} V")
    tcs = list(m["tc_ppm"].values())
    print(f"  box TC (-40..125 C):        {min(tcs):.2f} .. {max(tcs):.2f} ppm/C")
    print(f"  max line reg (2.0..3.3 V):  {max(m['line_mv_per_v'].values()):.3f} mV/V")
    print(f"  max 1.80 V unloaded drop:   {max(m['dropout_unloaded_err_v'].values())*1e3:.3f} mV")
    all_iq = list(m["tc_iq"].values())
    print(f"  active IQ (metered):        {min(all_iq)*1e6:.1f} .. {max(all_iq)*1e6:.1f} uA")
    print(f"  shutdown (en=0):            max IQ {max(m['off_iq'].values())*1e6:.4f} uA, "
          f"max |Vout| {max(abs(v) for v in m['off_vout'].values())*1e3:.3f} mV")
    print(f"  PSRR worst (1k / 100k / min): {min(m['psrr_1k_db'].values()):.1f} / "
          f"{min(m['psrr_100k_db'].values()):.1f} / {min(m['psrr_min_db'].values()):.1f} dB")
    print(f"  noise @ 10 kHz (C_NR=100n): {m['noise_10k_nv']:.2f} nV/rtHz  "
          f"(NR open: {m['noise_open_10k_nv']:.1f} nV/rtHz, reduction: {m['nr_reduction_db']:.1f} dB)")
    print(f"  integrated noise (10-100k): {m['noise_rms_uv']:.1f} uVrms")


def show_load(label, m):
    print(label)
    grid = m["grid"]
    max_src = max(v["source_err_v"] for v in grid.values()) * 1e3
    max_snk = max(v["sink_err_v"] for v in grid.values()) * 1e3
    max_kcl = max(max(v["kcl_src_a"], v["kcl_snk_a"]) for v in grid.values()) * 1e6
    print(f"  worst +5 mA source error:   {max_src:.3f} mV")
    print(f"  worst -5 mA sink error:     {max_snk:.3f} mV")
    print(f"  worst KCL internal current: {max_kcl:.1f} uA")
    if m["dropout_5m_err_v"]:
        print(f"  worst 1.80 V +5 mA drop:    {max(m['dropout_5m_err_v'].values())*1e3:.3f} mV")


def show_step(label, m):
    print(label)
    print(f"  DC target:                  {m['target_v']:.5f} V  (IQ = {m['target_iq']*1e6:.1f} uA)")
    for sname, info in m["loads"].items():
        print(f"  {sname:7s}: droop (+5m {info['droop_src_v']*1e3:5.2f}, -5m {info['droop_snk_v']*1e3:5.2f}) mV, "
              f"settle ({info['settle_src_s']*1e6:5.2f}, {info['settle_snk_s']*1e6:5.2f}) us, "
              f"rip {info['max_rip_v']*1e3:.3f} mVpp, zerr {info['zero_err_v']*1e3:.3f} mV, "
              f"ziq {info['zero_iq_a']*1e6:.1f} uA")


def show_start(label, m):
    print(label)
    print(f"  DC target:                  {m['target_v']:.5f} V  (IQ = {m['target_iq']*1e6:.1f} uA)")
    for sname, info in m["runs"].items():
        print(f"  {sname:7s}: settle {info['settle_s']*1e3:6.2f} ms (to +/-5 mV), "
              f"final err {info['final_err_v']*1e3:.3f} mV, rip {info['final_rip_v']*1e3:.3f} mVpp, "
              f"end IQ {info['end_iq_a']*1e6:.1f} uA")
    if "tr_off" in m:
        off = m["tr_off"]
        print(f"  tr_off : final max |Vout| {off['final_vout_v']*1e3:.3f} mV, "
              f"end IQ {off['final_iq_a']*1e6:.4f} uA, max |I_en| {off['final_ien_a']*1e6:.4f} uA")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("bench")
    parser.add_argument("--circuit", default="circuit.sim")
    parser.add_argument("--corner", choices=sorted(rs.CORNERS))
    parser.add_argument("--vdd", type=float)
    parser.add_argument("--temp", type=float)
    parser.add_argument("--keep", help="copy the simulation directory (deck and raw files) here")
    args = parser.parse_args()
    with open(args.bench) as handle:
        deck = handle.read().replace('include "../circuit.sim"', 'include "circuit.sim"')
    deck = rewrite(deck, args.corner, args.vdd, args.temp)
    try:
        devices = rs.dut_devices(args.circuit)
        plots = rs.run_deck(deck, args.circuit, keep=args.keep)
        violations = rs.signoff_violations(devices, plots)
        if "tc" in plots and "line" in plots:
            show_dc(args.bench, rs.dc_metrics(plots))
        elif "l0" in plots and "lp" in plots:
            show_load(args.bench, rs.load_metrics(plots))
        elif "target" in plots and "tr_0p" in plots:
            show_step(args.bench, rs.step_metrics(plots))
        elif "target" in plots and ("tr_cold" in plots or "tr_en" in plots):
            show_start(args.bench, rs.start_metrics(plots))
        else:
            raise rs.RunError("unrecognized bench: expected DC/AC/noise, load, step, or startup plots")
    except rs.RunError as exc:
        print(f"RUN FAILED: {exc}")
        return 2
    for line in violations:
        print(f"SIGNOFF RULE: {line}")
    return 3 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
