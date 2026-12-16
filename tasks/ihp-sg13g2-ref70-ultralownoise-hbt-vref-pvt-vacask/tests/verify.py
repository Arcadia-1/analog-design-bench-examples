#!/usr/bin/env python3
"""Hidden verifier for the IHP SG13G2 1.250 V ultra-low-noise HBT bandgap voltage reference task."""
import math
import os
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

import ref70_signoff as rs
import utils

HERE = os.path.dirname(os.path.abspath(__file__))

CIRCUIT = os.environ.get("REF70_CIRCUIT", "/app/circuit.sim")
LOG_DIR = os.environ.get("REF70_LOG_DIR", "/logs/verifier")
BENCHES = os.path.join(HERE, "benches")

# Graded limits (spec/README.md).
V_NOM_MIN, V_NOM_MAX = 1.250 * 0.995, 1.250 * 1.005       # +/-0.5% at tt, 3.0 V, 25 C
V_25_PVT_MIN, V_25_PVT_MAX = 1.250 * 0.985, 1.250 * 1.015 # +/-1.5% across 5 corners & supplies at 25 C
V_ALL_PVT_MIN, V_ALL_PVT_MAX = 1.250 * 0.980, 1.250 * 1.020  # +/-2.0% across all 45 PVT (-40..125 C)
TC_TT_MAX_PPM = 7.0                                       # <= 7.0 ppm/C at tt (requires curvature comp)
TC_PVT_MAX_PPM = 50.0                                     # <= 50.0 ppm/C across all 5 untrimmed corners

NOISE_10K_MAX_NV = 25.0                                   # <= 25.0 nV/rtHz at 10 kHz (C_NR = 100 nF)
NOISE_RMS_MAX_UV = 150.0                                  # <= 150.0 uVrms integrated 10 Hz..100 kHz
NR_REDUCTION_MIN_DB = 18.0                                # >= 18.0 dB reduction vs NR open (C_NR = 0)

LINE_MAX_MV_PER_V = 1.0                                   # <= 1.0 mV/V across 2.0..3.3 V
DROPOUT_0M_MAX_V = 3.0e-3                                 # <= 3.0 mV error at 1.80 V, 0 mA
DROPOUT_5M_MAX_V = 5.0e-3                                 # <= 5.0 mV error at 1.80 V, +5 mA

LOAD_DC_MAX_V = 2.0e-3                                    # <= 2.0 mV for +/-5 mA sourcing & sinking
KCL_LOADED_MAX_A = 600.0e-6                               # <= 600 uA internal current under +/-5 mA load

PSRR_1K_MIN_DB = 75.0                                     # >= 75.0 dB at 1 kHz
PSRR_100K_MIN_DB = 55.0                                   # >= 55.0 dB at 100 kHz
PSRR_MIN_DB = 30.0                                        # >= 30.0 dB across 100 Hz..1 MHz

STEP_DROOP_MAX_V = 10.0e-3                                # <= 10.0 mV peak excursion vs fixed target op
STEP_SETTLE_MAX_S = 10.0e-6                               # <= 10.0 us settling to +/-2.5 mV of target op
STEP_RIP_MAX_V = 1.5e-3                                   # <= 1.5 mVpp final 5 us plateau ripple
STEP_ZERO_ERR_MAX_V = 1.5e-3                              # <= 1.5 mV final zero-return mean error

OFF_IQ_MAX_A = 2.0e-6                                     # <= 2.0 uA total metered current in shutdown
OFF_VOUT_MAX_V = 50.0e-3                                  # <= 50.0 mV |Vout| in shutdown
START_SETTLE_MAX_S = 25.0e-3                              # <= 25.0 ms cold-start / EN turn-on to +/-5 mV
START_FINAL_ERR_MAX_V = 2.0e-3                            # <= 2.0 mV final 1 ms mean error vs target op
START_FINAL_RIP_MAX_V = 1.0e-3                            # <= 1.0 mVpp final 1 ms ripple

IQ_NOM_MAX_A = 350.0e-6                                   # <= 350.0 uA at tt, 3.0 V, 25 C
IQ_PVT_MAX_A = 500.0e-6                                   # <= 500.0 uA across all PVT
IEN_MAX_A = 2.0e-6                                        # <= 2.0 uA EN pin leakage current

TARGET_MATCH_V = 1.5e-3                                   # target op matches DC bench within 1.5 mV
IQ_MATCH_REL = 0.10
IQ_MATCH_ABS = 5.0e-6

# Hidden PVT coverage.
CORNERS = ["tt", "ss", "ff", "sf", "fs"]
SUPPLIES = [3.3, 3.0, 2.5]
EDGE_TEMPS = [-40, 25, 125]
TC_TEMPS = [-40, -25, -10, 5, 25, 45, 65, 85, 105, 125]
LINE_SUPPLIES = [3.3, 3.0, 2.7, 2.5, 2.2, 2.0, 1.8]
STEP_POINTS = [
    ("tt", 3.0, 25),
    ("ss", 2.5, -40),
    ("ff", 3.3, 125),
    ("sf", 3.3, 125),
    ("fs", 2.5, -40),
]
START_POINTS = [
    ("tt", 3.0, 25),
    ("ss", 2.5, -40),
    ("ff", 3.3, 125),
]

CHECKS = [
    "vout_accuracy_and_tc",
    "ultralow_noise_and_nr_pin",
    "line_reg_and_low_dropout",
    "bidirectional_load_reg",
    "psrr_wideband",
    "capacitive_stability_and_load_step",
    "enable_shutdown_and_coldstart",
    "quiescent_power_and_soa",
]
DEPENDENT_CHECKS = {
    "dc": [
        "vout_accuracy_and_tc",
        "ultralow_noise_and_nr_pin",
        "line_reg_and_low_dropout",
        "psrr_wideband",
        "enable_shutdown_and_coldstart",
        "quiescent_power_and_soa",
    ],
    "load": [
        "bidirectional_load_reg",
        "line_reg_and_low_dropout",
        "quiescent_power_and_soa",
    ],
    "step": [
        "capacitive_stability_and_load_step",
        "quiescent_power_and_soa",
    ],
    "start": [
        "enable_shutdown_and_coldstart",
        "quiescent_power_and_soa",
    ],
}


def fmt_list(values):
    return ", ".join(f"{v:g}" for v in values)


def template(name):
    with open(os.path.join(BENCHES, name)) as handle:
        return handle.read()


def dc_job(corner):
    deck = rs.render(
        template("tb_dc.sim"),
        **rs.corner_tokens(corner),
        supplies=fmt_list(SUPPLIES),
        edge_temps=fmt_list(EDGE_TEMPS),
        off_temps=fmt_list([25, 125, -40]),
        tc_temps=fmt_list(TC_TEMPS),
        line_supplies=fmt_list(LINE_SUPPLIES),
    )
    return f"dc/{corner}", deck


def load_job(corner):
    deck = rs.render(
        template("tb_load.sim"),
        **rs.corner_tokens(corner),
        supplies=fmt_list(SUPPLIES),
        load_supplies=fmt_list(SUPPLIES + [1.8]),
        edge_temps=fmt_list(EDGE_TEMPS),
        load=f"{rs.LOAD_CURRENT:g}",
    )
    return f"load/{corner}", deck


def step_job(corner, vdd, temp):
    deck = rs.render(
        template("tb_step.sim"),
        **rs.corner_tokens(corner),
        vdd=f"{vdd:g}",
        temp=f"{temp:g}",
    )
    return f"step/{corner}/{vdd:g}V/{temp:g}C", deck


def start_job(corner, vdd, temp):
    deck = rs.render(
        template("tb_start.sim"),
        **rs.corner_tokens(corner),
        vdd=f"{vdd:g}",
        temp=f"{temp:g}",
    )
    return f"start/{corner}/{vdd:g}V/{temp:g}C", deck


def simulate(job, devices):
    label, deck = job
    violations = []
    try:
        plots = rs.run_deck(deck, CIRCUIT)
        violations = rs.signoff_violations(devices, plots, f"{label}/")
        if label.startswith("dc/"):
            metrics = rs.dc_metrics(plots)
        elif label.startswith("load/"):
            metrics = rs.load_metrics(plots)
        elif label.startswith("step/"):
            metrics = rs.step_metrics(plots)
        else:
            metrics = rs.start_metrics(plots)
        return label, metrics, violations, None
    except rs.RunError as exc:
        return label, None, violations, str(exc)


def _iq_matches_target(final_iq, target_iq):
    if not (math.isfinite(final_iq) and math.isfinite(target_iq) and final_iq > 0.0 and target_iq > 0.0):
        return False
    return abs(final_iq - target_iq) <= max(IQ_MATCH_REL * abs(target_iq), IQ_MATCH_ABS)


def evaluate(results):
    report = {"checks": {}, "metrics": {}, "failed_runs": {}, "violations": []}
    checks = {name: [True, []] for name in CHECKS}

    def fail(check, message):
        checks[check][0] = False
        if len(checks[check][1]) < 12:
            checks[check][1].append(message)

    expected_dc = {f"dc/{c}" for c in CORNERS}
    expected_ld = {f"load/{c}" for c in CORNERS}
    expected_st = {f"step/{c}/{v:g}V/{t:g}C" for c, v, t in STEP_POINTS}
    expected_sr = {f"start/{c}/{v:g}V/{t:g}C" for c, v, t in START_POINTS}
    seen_labels = set()
    dc_vout_ref = {}

    # Pass 1: DC/AC/Noise/Shutdown and Bidirectional DC Load benches.
    for label, m, violations, error in results:
        seen_labels.add(label)
        kind = label.split("/")[0]
        report["violations"] += violations
        if error or m is None:
            report["failed_runs"][label] = error or "missing metrics"
            for check in DEPENDENT_CHECKS.get(kind, CHECKS):
                fail(check, f"{label}: simulation failed")
            continue

        if kind == "dc":
            corner = label.split("/")[1]
            if len(m["tc_vout"]) != len(SUPPLIES) * len(TC_TEMPS):
                fail("vout_accuracy_and_tc", f"{label}: incomplete tc sweep ({len(m['tc_vout'])})")
            if len(m["line_vout"]) != len(EDGE_TEMPS) * len(LINE_SUPPLIES):
                fail("line_reg_and_low_dropout", f"{label}: incomplete line sweep")
            if len(m["off_vout"]) != len(EDGE_TEMPS) * len(SUPPLIES):
                fail("enable_shutdown_and_coldstart", f"{label}: incomplete shutdown sweep")
            if len(m["psrr_1k_db"]) != len(EDGE_TEMPS) * len(SUPPLIES):
                fail("psrr_wideband", f"{label}: incomplete PSRR sweep")

            all_iq = list(m["tc_iq"].values())
            report["metrics"][label] = {
                "v25_3v_v": m["v25"].get(3.0, float("nan")),
                "vout_min_v": min(m["tc_vout"].values()) if m["tc_vout"] else float("nan"),
                "vout_max_v": max(m["tc_vout"].values()) if m["tc_vout"] else float("nan"),
                "tc_max_ppm": max(m["tc_ppm"].values()) if m["tc_ppm"] else float("nan"),
                "line_max_mv_v": max(m["line_mv_per_v"].values()) if m["line_mv_per_v"] else float("nan"),
                "drop_18_0m_mv": max(m["dropout_unloaded_err_v"].values()) * 1e3 if m["dropout_unloaded_err_v"] else float("nan"),
                "off_iq_max_ua": max(m["off_iq"].values()) * 1e6 if m["off_iq"] else float("nan"),
                "off_vout_max_mv": max(abs(v) for v in m["off_vout"].values()) * 1e3 if m["off_vout"] else float("nan"),
                "psrr_1k_min_db": min(m["psrr_1k_db"].values()) if m["psrr_1k_db"] else float("nan"),
                "psrr_100k_min_db": min(m["psrr_100k_db"].values()) if m["psrr_100k_db"] else float("nan"),
                "psrr_min_db": min(m["psrr_min_db"].values()) if m["psrr_min_db"] else float("nan"),
                "noise_10k_nv": m["noise_10k_nv"],
                "nr_reduction_db": m["nr_reduction_db"],
                "noise_rms_uv": m["noise_rms_uv"],
                "iq_25_3v_ua": m["tc_iq"].get((3.0, 25.0), float("nan")) * 1e6,
                "iq_max_ua": max(all_iq) * 1e6 if all_iq else float("nan"),
            }

            # Check 1: Vout accuracy & box TC.
            for (vs, t), vo in m["tc_vout"].items():
                dc_vout_ref[(corner, vs, t)] = vo
                if not (math.isfinite(vo) and V_ALL_PVT_MIN <= vo <= V_ALL_PVT_MAX):
                    fail("vout_accuracy_and_tc", f"{label} {vs:g}V {t:g}C: Vout={vo:.5f}V outside +/-2.0%")
                if math.isclose(t, 25.0, abs_tol=1e-6):
                    if corner == "tt" and math.isclose(vs, 3.0, abs_tol=1e-6):
                        if not (math.isfinite(vo) and V_NOM_MIN <= vo <= V_NOM_MAX):
                            fail("vout_accuracy_and_tc", f"{label} nom 3V 25C: Vout={vo:.5f}V outside +/-0.5%")
                    if not (math.isfinite(vo) and V_25_PVT_MIN <= vo <= V_25_PVT_MAX):
                        fail("vout_accuracy_and_tc", f"{label} {vs:g}V 25C: Vout={vo:.5f}V outside +/-1.5%")

            for vs, tc_val in m["tc_ppm"].items():
                lim = TC_TT_MAX_PPM if corner == "tt" else TC_PVT_MAX_PPM
                if not (math.isfinite(tc_val) and tc_val <= lim):
                    fail("vout_accuracy_and_tc", f"{label} {vs:g}V: box TC={tc_val:.2f} ppm/C > {lim:g} ppm/C")

            # Check 2: Ultra-low noise & NR pin attenuation.
            if not (math.isfinite(m["noise_10k_nv"]) and m["noise_10k_nv"] <= NOISE_10K_MAX_NV):
                fail("ultralow_noise_and_nr_pin", f"{label}: noise@10kHz={m['noise_10k_nv']:.2f} nV/rtHz > {NOISE_10K_MAX_NV:g}")
            if not (math.isfinite(m["noise_rms_uv"]) and m["noise_rms_uv"] <= NOISE_RMS_MAX_UV):
                fail("ultralow_noise_and_nr_pin", f"{label}: integrated noise={m['noise_rms_uv']:.1f} uVrms > {NOISE_RMS_MAX_UV:g}")
            if not (math.isfinite(m["nr_reduction_db"]) and m["nr_reduction_db"] >= NR_REDUCTION_MIN_DB):
                fail("ultralow_noise_and_nr_pin", f"{label}: NR reduction={m['nr_reduction_db']:.2f} dB < {NR_REDUCTION_MIN_DB:g} dB")

            # Check 3: Line reg (2.0..3.3 V) & unloaded 1.80 V dropout.
            for t, lreg in m["line_mv_per_v"].items():
                if not (math.isfinite(lreg) and lreg <= LINE_MAX_MV_PER_V):
                    fail("line_reg_and_low_dropout", f"{label} {t:g}C: line reg={lreg:.3f} mV/V > {LINE_MAX_MV_PER_V:g}")
            for t, derr in m["dropout_unloaded_err_v"].items():
                if not (math.isfinite(derr) and derr <= DROPOUT_0M_MAX_V):
                    fail("line_reg_and_low_dropout", f"{label} {t:g}C: 1.80V unloaded err={derr*1e3:.2f} mV > {DROPOUT_0M_MAX_V*1e3:g} mV")

            # Check 5: Wideband PSRR.
            for (vs, t), db in m["psrr_1k_db"].items():
                if not (math.isfinite(db) and db >= PSRR_1K_MIN_DB):
                    fail("psrr_wideband", f"{label} {vs:g}V {t:g}C: PSRR@1kHz={db:.1f} dB < {PSRR_1K_MIN_DB:g} dB")
            for (vs, t), db in m["psrr_100k_db"].items():
                if not (math.isfinite(db) and db >= PSRR_100K_MIN_DB):
                    fail("psrr_wideband", f"{label} {vs:g}V {t:g}C: PSRR@100kHz={db:.1f} dB < {PSRR_100K_MIN_DB:g} dB")
            for (vs, t), db in m["psrr_min_db"].items():
                if not (math.isfinite(db) and db >= PSRR_MIN_DB):
                    fail("psrr_wideband", f"{label} {vs:g}V {t:g}C: min PSRR={db:.1f} dB < {PSRR_MIN_DB:g} dB")

            # Check 7 (DC half): Shutdown (en = 0).
            for (vs, t), iq in m["off_iq"].items():
                if not (math.isfinite(iq) and -1e-9 <= iq <= OFF_IQ_MAX_A):
                    fail("enable_shutdown_and_coldstart", f"{label} off {vs:g}V {t:g}C: IQ={iq*1e6:.3f} uA > {OFF_IQ_MAX_A*1e6:g} uA")
            for (vs, t), vo in m["off_vout"].items():
                if not (math.isfinite(vo) and abs(vo) <= OFF_VOUT_MAX_V):
                    fail("enable_shutdown_and_coldstart", f"{label} off {vs:g}V {t:g}C: Vout={vo*1e3:.2f} mV > {OFF_VOUT_MAX_V*1e3:g} mV")

            # Check 8 (DC active IQ & EN leakage across full 1.80..3.3 V supply sweep).
            for (vs, t), iq in m["tc_iq"].items():
                if corner == "tt" and math.isclose(vs, 3.0, abs_tol=1e-6) and math.isclose(t, 25.0, abs_tol=1e-6):
                    if not (math.isfinite(iq) and 0.0 < iq <= IQ_NOM_MAX_A):
                        fail("quiescent_power_and_soa", f"{label} nom 3V 25C: IQ={iq*1e6:.1f} uA > {IQ_NOM_MAX_A*1e6:g} uA")
                if not (math.isfinite(iq) and 0.0 < iq <= IQ_PVT_MAX_A):
                    fail("quiescent_power_and_soa", f"{label} tc {vs:g}V {t:g}C: IQ={iq*1e6:.1f} uA > {IQ_PVT_MAX_A*1e6:g} uA")
            for (vs, t), iq in m["line_iq"].items():
                if not (math.isfinite(iq) and 0.0 < iq <= IQ_PVT_MAX_A):
                    fail("quiescent_power_and_soa", f"{label} line {vs:g}V {t:g}C: IQ={iq*1e6:.1f} uA > {IQ_PVT_MAX_A*1e6:g} uA")
            for (vs, t), ie in list(m["tc_ien"].items()) + list(m["line_ien"].items()) + list(m["off_ien"].items()):
                if not (math.isfinite(ie) and abs(ie) <= IEN_MAX_A):
                    fail("quiescent_power_and_soa", f"{label} {vs:g}V {t:g}C: |I_en|={abs(ie)*1e6:.2f} uA > {IEN_MAX_A*1e6:g} uA")

        elif kind == "load":
            grid = m["grid"]
            drop18 = m.get("dropout_18", {})
            if len(grid) != len(SUPPLIES) * len(EDGE_TEMPS):
                fail("bidirectional_load_reg", f"{label}: incomplete load grid ({len(grid)})")
            if len(drop18) != len(EDGE_TEMPS):
                fail("line_reg_and_low_dropout", f"{label}: incomplete 1.80 V +5 mA dropout sweep")

            report["metrics"][label] = {
                "max_src_mv": max(v["source_err_v"] for v in grid.values()) * 1e3 if grid else float("nan"),
                "max_snk_mv": max(v["sink_err_v"] for v in grid.values()) * 1e3 if grid else float("nan"),
                "max_kcl_ua": max(
                    [max(v["kcl_src_a"], v["kcl_snk_a"]) for v in grid.values()]
                    + [d["kcl_src_a"] for d in drop18.values()]
                ) * 1e6 if (grid or drop18) else float("nan"),
                "drop_18_5m_mv": max(d["err_5m_v"] for d in drop18.values()) * 1e3 if drop18 else float("nan"),
            }
            for (vs, t), info in grid.items():
                if not (math.isfinite(info["max_err_v"]) and info["max_err_v"] <= LOAD_DC_MAX_V):
                    fail("bidirectional_load_reg", f"{label} {vs:g}V {t:g}C: +5m={info['source_err_v']*1e3:.2f}mV, -5m={info['sink_err_v']*1e3:.2f}mV")
                if not (math.isfinite(info["kcl_src_a"]) and 0.0 < info["kcl_src_a"] <= KCL_LOADED_MAX_A):
                    fail("bidirectional_load_reg", f"{label} {vs:g}V {t:g}C: +5m KCL={info['kcl_src_a']*1e6:.1f} uA")
                if not (math.isfinite(info["kcl_snk_a"]) and 0.0 < info["kcl_snk_a"] <= KCL_LOADED_MAX_A):
                    fail("bidirectional_load_reg", f"{label} {vs:g}V {t:g}C: -5m KCL={info['kcl_snk_a']*1e6:.1f} uA")
                if not (math.isfinite(info["iq0_a"]) and 0.0 < info["iq0_a"] <= IQ_PVT_MAX_A):
                    fail("quiescent_power_and_soa", f"{label} {vs:g}V {t:g}C l0: IQ={info['iq0_a']*1e6:.1f} uA")
                for tag_ie, ie_val in (("l0", info["ien0_a"]), ("lp", info["ienp_a"]), ("ln", info["ienn_a"])):
                    if not (math.isfinite(ie_val) and abs(ie_val) <= IEN_MAX_A):
                        fail("quiescent_power_and_soa", f"{label} {vs:g}V {t:g}C {tag_ie}: |I_en|={abs(ie_val)*1e6:.2f} uA")
            for t, dinfo in drop18.items():
                if not (math.isfinite(dinfo["err_5m_v"]) and dinfo["err_5m_v"] <= DROPOUT_5M_MAX_V):
                    fail("line_reg_and_low_dropout", f"{label} {t:g}C: 1.80V +5mA err={dinfo['err_5m_v']*1e3:.2f} mV > {DROPOUT_5M_MAX_V*1e3:g} mV")
                if not (math.isfinite(dinfo["iq0_a"]) and 0.0 < dinfo["iq0_a"] <= IQ_PVT_MAX_A):
                    fail("quiescent_power_and_soa", f"{label} 1.8V {t:g}C l0: IQ={dinfo['iq0_a']*1e6:.1f} uA > {IQ_PVT_MAX_A*1e6:g} uA")
                if not (math.isfinite(dinfo["kcl_src_a"]) and 0.0 < dinfo["kcl_src_a"] <= KCL_LOADED_MAX_A):
                    fail("bidirectional_load_reg", f"{label} 1.8V {t:g}C +5m KCL={dinfo['kcl_src_a']*1e6:.1f} uA > {KCL_LOADED_MAX_A*1e6:g} uA")
                    fail("quiescent_power_and_soa", f"{label} 1.8V {t:g}C +5m KCL={dinfo['kcl_src_a']*1e6:.1f} uA > {KCL_LOADED_MAX_A*1e6:g} uA")
                for tag_ie, ie_val in (("l0", dinfo["ien0_a"]), ("lp", dinfo["ienp_a"])):
                    if not (math.isfinite(ie_val) and abs(ie_val) <= IEN_MAX_A):
                        fail("quiescent_power_and_soa", f"{label} 1.8V {t:g}C {tag_ie}: |I_en|={abs(ie_val)*1e6:.2f} uA")

    # Pass 2: Capacitive-load step stability & cold-start / EN turn-on benches.
    for label, m, _, error in results:
        if error or m is None:
            continue
        kind = label.split("/")[0]
        if kind not in ("step", "start"):
            continue
        _, corner, vdd_str, temp_str = label.split("/")
        vs, t = float(vdd_str[:-1]), float(temp_str[:-1])
        dc_ref = dc_vout_ref.get((corner, vs, t))
        target_v = m["target_v"]
        target_iq = m["target_iq"]

        if not (math.isfinite(target_iq) and 0.0 < target_iq <= IQ_PVT_MAX_A):
            fail("quiescent_power_and_soa", f"{label} target: IQ={target_iq*1e6:.1f} uA")

        if kind == "step":
            rec = {"target_v": target_v, "target_iq_ua": target_iq * 1e6}
            if dc_ref is None:
                dc_err = report["failed_runs"].get(f"dc/{corner}", "upstream DC run did not produce a reference")
                fail("capacitive_stability_and_load_step", f"{label}: missing DC reference ({dc_err})")
            elif not math.isfinite(target_v):
                fail("capacitive_stability_and_load_step", f"{label}: non-finite target_v")
            elif abs(target_v - dc_ref) > TARGET_MATCH_V:
                fail("capacitive_stability_and_load_step", f"{label}: target {target_v:.5f}V differs from DC bench ({dc_ref:.5f}V, |diff|={abs(target_v - dc_ref)*1e3:.2f} mV > {TARGET_MATCH_V*1e3:g} mV)")
            for sname in ("tr_0p", "tr_100p", "tr_10n", "tr_1u"):
                info = m["loads"].get(sname)
                if info is None:
                    fail("capacitive_stability_and_load_step", f"{label}: missing {sname}")
                    continue
                rec[f"{sname}_droop_mv"] = info["peak_excursion_v"] * 1e3
                rec[f"{sname}_settle_us"] = info["max_settle_s"] * 1e6
                rec[f"{sname}_rip_mv"] = info["max_rip_v"] * 1e3
                if not (math.isfinite(info["peak_excursion_v"]) and info["peak_excursion_v"] <= STEP_DROOP_MAX_V):
                    fail("capacitive_stability_and_load_step", f"{label} {sname}: droop={info['peak_excursion_v']*1e3:.2f} mV > {STEP_DROOP_MAX_V*1e3:g} mV")
                if not (math.isfinite(info["max_settle_s"]) and info["max_settle_s"] <= STEP_SETTLE_MAX_S):
                    fail("capacitive_stability_and_load_step", f"{label} {sname}: settle={info['max_settle_s']*1e6:.2f} us > {STEP_SETTLE_MAX_S*1e6:g} us")
                if not (math.isfinite(info["max_rip_v"]) and info["max_rip_v"] <= STEP_RIP_MAX_V):
                    fail("capacitive_stability_and_load_step", f"{label} {sname}: ripple={info['max_rip_v']*1e3:.2f} mVpp > {STEP_RIP_MAX_V*1e3:g} mVpp")
                if not (math.isfinite(info["zero_err_v"]) and info["zero_err_v"] <= STEP_ZERO_ERR_MAX_V):
                    fail("capacitive_stability_and_load_step", f"{label} {sname}: zero-return err={info['zero_err_v']*1e3:.2f} mV")
                if not _iq_matches_target(info["zero_iq_a"], target_iq):
                    fail("capacitive_stability_and_load_step", f"{label} {sname}: return IQ={info['zero_iq_a']*1e6:.1f} uA vs target {target_iq*1e6:.1f} uA")
            report["metrics"][label] = rec

        elif kind == "start":
            rec = {"target_v": target_v, "target_iq_ua": target_iq * 1e6}
            if dc_ref is None:
                dc_err = report["failed_runs"].get(f"dc/{corner}", "upstream DC run did not produce a reference")
                fail("enable_shutdown_and_coldstart", f"{label}: missing DC reference ({dc_err})")
            elif not math.isfinite(target_v):
                fail("enable_shutdown_and_coldstart", f"{label}: non-finite target_v")
            elif abs(target_v - dc_ref) > TARGET_MATCH_V:
                fail("enable_shutdown_and_coldstart", f"{label}: target {target_v:.5f}V differs from DC bench ({dc_ref:.5f}V, |diff|={abs(target_v - dc_ref)*1e3:.2f} mV > {TARGET_MATCH_V*1e3:g} mV)")
            for sname in ("tr_cold", "tr_en"):
                info = m["runs"].get(sname)
                if info is None:
                    fail("enable_shutdown_and_coldstart", f"{label}: missing {sname}")
                    continue
                rec[f"{sname}_settle_ms"] = info["settle_s"] * 1e3
                rec[f"{sname}_err_mv"] = info["final_err_v"] * 1e3
                rec[f"{sname}_rip_mv"] = info["final_rip_v"] * 1e3
                if not (math.isfinite(info["settle_s"]) and info["settle_s"] <= START_SETTLE_MAX_S
                        and math.isfinite(info["final_err_v"]) and info["final_err_v"] <= START_FINAL_ERR_MAX_V
                        and math.isfinite(info["final_rip_v"]) and info["final_rip_v"] <= START_FINAL_RIP_MAX_V):
                    fail("enable_shutdown_and_coldstart", f"{label} {sname}: settle={info['settle_s']*1e3:.2f} ms, "
                         f"err={info['final_err_v']*1e3:.2f} mV, rip={info['final_rip_v']*1e3:.2f} mVpp")
                if not _iq_matches_target(info["end_iq_a"], target_iq):
                    fail("enable_shutdown_and_coldstart", f"{label} {sname}: end IQ={info['end_iq_a']*1e6:.1f} uA vs target {target_iq*1e6:.1f} uA")
            off_tr = m.get("tr_off")
            if off_tr is None:
                fail("enable_shutdown_and_coldstart", f"{label}: missing tr_off")
            else:
                rec["tr_off_vout_mv"] = off_tr["final_vout_v"] * 1e3
                rec["tr_off_iq_ua"] = off_tr["final_iq_a"] * 1e6
                if not (math.isfinite(off_tr["final_vout_v"]) and off_tr["final_vout_v"] <= OFF_VOUT_MAX_V):
                    fail("enable_shutdown_and_coldstart", f"{label} tr_off: final |Vout|={off_tr['final_vout_v']*1e3:.2f} mV > {OFF_VOUT_MAX_V*1e3:g} mV")
                if not (math.isfinite(off_tr["final_iq_a"]) and -1e-9 <= off_tr["final_iq_a"] <= OFF_IQ_MAX_A):
                    fail("enable_shutdown_and_coldstart", f"{label} tr_off: final IQ={off_tr['final_iq_a']*1e6:.3f} uA > {OFF_IQ_MAX_A*1e6:g} uA")
                if not (math.isfinite(off_tr["final_ien_a"]) and off_tr["final_ien_a"] <= IEN_MAX_A):
                    fail("quiescent_power_and_soa", f"{label} tr_off: final |I_en|={off_tr['final_ien_a']*1e6:.2f} uA > {IEN_MAX_A*1e6:g} uA")
            report["metrics"][label] = rec

    # Check missing runs.
    for missing, deps, name in (
        (expected_dc - seen_labels, DEPENDENT_CHECKS["dc"], "DC"),
        (expected_ld - seen_labels, DEPENDENT_CHECKS["load"], "load"),
        (expected_st - seen_labels, DEPENDENT_CHECKS["step"], "step"),
        (expected_sr - seen_labels, DEPENDENT_CHECKS["start"], "start"),
    ):
        if missing:
            for label in sorted(missing):
                report["failed_runs"].setdefault(label, "missing required run")
            for check in deps:
                fail(check, f"missing {name} runs: {sorted(missing)[:3]}")

    # Fold SOA violations into quiescent_power_and_soa as well as hard signoff gate.
    if report["violations"]:
        for vmsg in report["violations"][:6]:
            fail("quiescent_power_and_soa", f"SOA: {vmsg}")

    passed = sum(1 for ok, _ in checks.values() if ok)
    reward = 1 if passed == len(CHECKS) and not report["violations"] else 0
    report["checks"] = {name: {"passed": ok, "failures": msgs} for name, (ok, msgs) in checks.items()}
    return checks, reward, report


def main():
    t0 = time.monotonic()
    devices = rs.dut_devices(CIRCUIT)
    jobs = (
        [dc_job(c) for c in CORNERS]
        + [load_job(c) for c in CORNERS]
        + [step_job(c, v, t) for c, v, t in STEP_POINTS]
        + [start_job(c, v, t) for c, v, t in START_POINTS]
    )
    with ThreadPoolExecutor(max_workers=utils.available_cpus()) as pool:
        results = list(pool.map(lambda j: simulate(j, devices), jobs))
    checks, reward, report = evaluate(results)
    report["total_seconds"] = round(time.monotonic() - t0, 2)
    extra = [utils.signoff_test(report)]
    utils.write_results(LOG_DIR, checks, reward, report, extra_tests=extra)
    passed = sum(1 for ok, _ in checks.values() if ok)
    print(f"reward={reward} passed={passed}/{len(CHECKS)} violations={len(report['violations'])} "
          f"time={report['total_seconds']:.1f}s")
    for name, (ok, msgs) in checks.items():
        status = "PASS" if ok else "FAIL"
        tail = f" ({msgs[0]})" if msgs else ""
        print(f"  {status}  {name}{tail}")
    if extra[0]["status"] == "failed":
        print(f"  FAIL  signoff_rules ({extra[0]['message']})")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
