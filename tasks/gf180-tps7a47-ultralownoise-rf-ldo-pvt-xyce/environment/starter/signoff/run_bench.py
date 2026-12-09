#!/usr/bin/env python3
"""Run one or all public development testbenches under this task's GF180MCU/Xyce signoff rules.

Usage:
    python3 /app/signoff/run_bench.py /app/testbench/tb_dc_load_tt.cir
    python3 /app/signoff/run_bench.py --all
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import tps7a47_metrics as m  # noqa: E402
import tps7a47_sim as sim  # noqa: E402

KIND_RE = re.compile(r"bench:\s*(\w+)")


def summarize(kind: str, plots: list[m.Plot], noise_data, deck: str) -> str:
    if kind == "dc_load":
        r = m.dc_load(plots[0])
        return (
            f"V(0mA)={r['vout_0ma']:.4f} V, load_reg={r['load_reg_v']*1e3:.2f} mV, "
            f"IQ={r['iq_0ma']*1e6:.1f} uA, max_Ignd={r['ignd_max']*1e6:.1f} uA, |Ien|={r['ien_max']*1e9:.2f} nA"
        )
    if kind == "line":
        r = m.dc_line(plots[0])
        return (
            f"line_reg={r['line_reg_v_per_v']*1e3:.3f} mV/V, Vout={r['vout_min']:.4f}..{r['vout_max']:.4f} V, "
            f"max_Ignd={r['ignd_max']*1e6:.1f} uA"
        )
    if kind == "shdn":
        r = m.dc_shdn(plots[0])
        return f"shdn I_max={r['shdn_isup_max']*1e6:.3f} uA, V_max={r['shdn_vout_max']*1e3:.3f} mV"
    if kind == "dropout":
        r = m.dc_dropout(plots[0])
        return (
            f"V_DO={r['vdo_v']*1e3:.1f} mV, V(3.60V/100mA)={r['v_at_360']:.4f} V, "
            f"max_Ignd={r['ignd_do_max']*1e6:.1f} uA"
        )
    if kind == "ac":
        ops = [p for p in plots if "ac analysis" not in p.name.lower()]
        acs = [p for p in plots if "ac analysis" in p.name.lower()]
        r = m.ac_psrr(ops[0], acs[0])
        return (
            f"PSRR 1k={r['psrr_1k_db']:.1f} dB, 100k={r['psrr_100k_db']:.1f} dB, "
            f"pk={r['peak_tf_db']:.1f} dB, op={r['vop']:.4f} V"
        )
    if kind == "noise":
        r = m.noise_metrics(*noise_data)
        op_s = ""
        if plots:
            nop = m.noise_op(plots[0])
            op_s = f", op={nop['noise_op_v']:.4f} V (Ignd={nop['noise_op_ignd']*1e6:.1f} uA)"
        return (
            f"Vrms(10Hz..100kHz)={r['vrms_10_100k_v']*1e6:.2f} uVrms, "
            f"spot(1k/100k)={r['spot_1khz_v_rthz']*1e9:.1f}/{r['spot_100khz_v_rthz']*1e9:.1f} nV/rtHz{op_s}"
        )
    if kind == "startup":
        cs = m.startup_metrics(plots[0], m.transient_stop(deck))
        return "; ".join(
            f"{c['copy']}: pre={c['pre_vout_max']*1e3:.2f}mV, set={c['settle_s']*1e6:.0f}us, "
            f"pk={c['peak_v']:.3f}V, end={c['final_v']:.4f}V, dis={c['dis_vout_max']*1e3:.1f}mV/{c['dis_isup_max']*1e6:.2f}uA"
            for c in cs
        )
    if kind == "load_step":
        r = m.load_step_single(plots[0], m.transient_stop(deck))
        return (
            f"|dv|={r['max_dev_v']*1e3:.1f}mV, set={r['max_settle_s']*1e6:.1f}us, "
            f"rip={r['max_ripple_v']*1e3:.2f}mV, Ignd={r['ignd_hi']*1e6:.1f}/{r['ignd_lo']*1e6:.1f}uA"
        )
    if kind == "line_step":
        r = m.line_step_single(plots[0], m.transient_stop(deck))
        return f"line|dv|={r['max_dev_v']*1e3:.1f}mV, set={r['max_settle_s']*1e6:.1f}us, rip={r['max_ripple_v']*1e3:.2f}mV"
    if kind == "cap_stab":
        r = m.cap_stab_single(plots[0], m.transient_stop(deck))
        return f"0mA mean={r['mean_v']:.4f}V, rip={r['ripple_v']*1e3:.2f}mV, IQ={r['final_iq']*1e6:.1f}uA"
    return f"{len(plots)} plot(s)"


def run_file(path: Path) -> int:
    deck = path.read_text(errors="replace")
    km = KIND_RE.search(deck)
    kind = km.group(1) if km else "bench"
    try:
        plots, rules, _, noise_data = sim.run(deck, base_dir=path.parent)
    except (sim.RunError, m.MeasurementError) as error:
        print(f"FAIL {path.name}: {error}")
        return 1
    try:
        msg = summarize(kind, plots, noise_data, deck)
    except Exception as error:
        print(f"FAIL {path.name}: measurement error: {error}")
        return 1
    if rules:
        print(f"RULE_FAIL {path.name}: {msg} | SOA/RULE: {'; '.join(rules[:3])}")
        return 1
    print(f"OK   {path.name}: {msg}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("benches", nargs="*", type=Path)
    parser.add_argument("--all", action="store_true", help="Run all benches under /app/testbench/")
    args = parser.parse_args()
    targets = list(args.benches)
    if args.all:
        tb_dir = Path("/app/testbench")
        targets = sorted(tb_dir.glob("tb_*_tt.cir"))
    if not targets:
        parser.error("provide bench file path(s) or --all")
    rc = 0
    for path in targets:
        rc |= run_file(path)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
