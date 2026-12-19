"""Two-node CAN FD physical layer fixture. Times below are in ns."""

import numpy as np
import ratings as rt
import signoff as so


def pwl(pairs, slew=3):
    result = ["0", str(pairs[0][1])]
    last = pairs[0][1]
    for t, y in pairs[1:]:
        if last != y:
            result.extend([f"{t}n", str(last), f"{t + slew}n", str(y)])
            last = y
    return "PWL " + " ".join(result)


def setup(path, corner, temp):
    root = "/opt/gf180/pdk/gf180mcuD/libs.tech/xyce"
    return [
        "* bench: shared_bus",
        f'.include "{root}/design.xyce"',
        *[
            f'.lib "{root}/sm141064.xyce" {k}'
            for k in (*rt.CORNER_SECTIONS[corner], "cap_mim")
        ],
        f'.include "{path.resolve()}"',
        f".options device temp={temp}",
        ".options timeint reltol=0.0002",
    ]


def device(net, k, vc, vi, tx, st=0, top=rt.TOP):
    for name, val in [("vcc", vc), ("vio", vi), ("txd", tx), ("stb", st)]:
        net += [
            f"V{k}{name} {k}s{name} 0 {val}",
            f"R{k}{name} {k}s{name} {k}{name} {50 if name in ('txd', 'stb') else 0.1}",
        ]
    net += [f"V{k}0 {k}vss 0 0", f"C{k}load {k}rxd 0 15p"]
    for p in rt.TOP_PINS:
        net.append(f"Vm{k}{p} {k}{p} {k}x{p} 0")
    net.append(
        "X" + k + " " + " ".join(k + "x" + p for p in rt.TOP_PINS) + " " + top
    )


def simulate(net, end, step=1, seed=None, *, peer=False):
    deck = "\n".join(net + [f".tran {step}n {end}n 0 {step}n", ".end", ""])
    plots, stress, _ = so.run(deck, seed=seed, peer=peer)
    p = plots[-1]
    t = p.real("time") * 1e9
    if (
        t[0] > 0.001
        or t[-1] < end - 0.001
        or not np.all(np.diff(t) > 0)
        or np.diff(t).max() > step * 1.01
        or not all(np.isfinite(v).all() for v in p.vectors.values())
    ):
        raise ValueError("Incomplete or invalid transient")
    return t, p, stress


def bus(net, vc, load, stub):
    net.extend([f"Vcm cm 0 {vc / 2}"])
    for k, l in (("a", stub), ("b", stub * 0.7)):
        net += [
            f"R{k}ht {k}canh cm {load}",
            f"R{k}lt {k}canl cm {load}",
            f"C{k}hl {k}canh {k}canl 45p",
        ]
        for leg in "hl":
            net += [
                f"L{k}{leg} {k}can{leg} {k}wire{leg} {l}n",
                f"R{k}{leg} {k}wire{leg} wire{leg} 1.2",
            ]


def traffic(path, case):
    _, corner, vc, vi, temp, load, stub, pattern, bit, *seeds = case
    seed = seeds[0] if seeds else None
    net = setup(path, corner, temp)
    bus(net, vc, load, stub)
    for j, k in enumerate("ab"):
        tx = pwl([(i * bit, 0 if x & (1 << j) else vi) for i, x in enumerate(pattern)])
        top = so.PEER_TOP if k == "b" and seed is not None else rt.TOP
        device(net, k, vc, vi, tx, top=top)
    return simulate(net, len(pattern) * bit, min(2, bit / 200), seed=seed, peer=seed is not None)


def external(path, case):
    mode, c, v, w, t, cm, rate, *seeds = case
    net = setup(path, c, t)
    powered_vcc = powered_vio = True
    st = 0
    if mode == "wake":
        st = w
        pulses = [
            (0, 0),
            (300, 2),
            (450, 0),
            (1250, 2),
            (2050, 0),
            (3200, 2),
            (4200, 0),
        ]
        end = 5500
    elif mode == "hyst":
        pulses = [
            (0, 0),
            (300, 0),
            (300 + rate, 1.25),
            (600 + rate, 1.25),
            (600 + 2 * rate, 0),
        ]
        end = 900 + 2 * rate
    else:
        pulses = [(0, 0), (250, 1.5), (650, 0), (850, 1.5), (1050, 0)]
        end = 1300
        if mode == "vcc_off":
            powered_vcc = False
        if mode == "vio_off":
            powered_vio = False
    for k, sign in [("h", 1), ("l", -1)]:
        points = [(x, cm + sign * y / 2) for x, y in pulses]
        if mode == "hyst":
            wave = "PWL " + " ".join(f"{x}n {y}" for x, y in points)
        else:
            wave = pwl(points)
        net += [f"Vpeer{k} peer{k} 0 {wave}", f"Rpeer{k} peer{k} acan{k} 20"]
    tx = w if powered_vio else 0
    if mode == "wake":
        # Try to drive dominant while the peer is recessive and STB is high.
        tx = pwl([(0, w), (625, 0), (1075, w)])
    device(net, "a", v if powered_vcc else 0, w if powered_vio else 0, tx, st)
    return simulate(
        net,
        end,
        min(2, rate / 500) if mode == "hyst" else 1,
        seed=seeds[0] if seeds else None,
    )


def fault(path, case):
    _mode, c, v, w, t, kind = case
    net = setup(path, c, t)
    device(net, "a", v, w, pwl([(0, w), (200, 0), (700, w), (900, 0), (1100, w)]))
    net += [
        f"Vcm cm 0 {v / 2}",
        "Rh acanh cm 60",
        "Rl acanl cm 60",
        "Cld acanh acanl 60p",
        "Ch acanh 0 65p",
        "Cl acanl 0 65p",
        "Vshort s 0 PWL 0 0 310n 0 320n 1 670n 1 680n 0",
        ".model contact VSWITCH(RON=2 ROFF=1e9 VON=1 VOFF=0)",
    ]
    pair = {"diff": "acanh acanl", "high": "acanh avss", "low": "acanl avcc"}[kind]
    net.append(f"Serr {pair} s 0 contact")
    return simulate(net, 1350)


def restart(path, case):
    _mode, c, v, w, t, seq = case
    net = setup(path, c, t)
    a = pwl([(0, 0), (100 if seq else 450, v)], 100)
    b = pwl([(0, 0), (450 if seq else 100, w)], 100)
    device(net, "a", a, b, b)
    for k, sign in [("h", 1), ("l", -1)]:
        points = [
            (i * 200, v / 2 + sign * bit * 0.8)
            for i, bit in enumerate([0, 1, 0, 1, 0, 1, 0])
        ]
        net += [f"Vpeer{k} peer{k} 0 {pwl(points)}", f"Rpeer{k} peer{k} acan{k} 20"]
    return simulate(net, 1400)


class Results:
    def __init__(self):
        self.checks = {}

    def require(self, check, ok, why):
        if not ok:
            self.checks[check] = self.checks.get(check) or why
        else:
            self.checks.setdefault(check, "")

    def limits(self, group, row, **bounds):
        for key, (lo, hi) in bounds.items():
            value = float(row[key])
            ok = (
                np.isfinite(value)
                and (lo is None or value >= lo)
                and (hi is None or value <= hi)
            )
            self.require(group, ok, f"{key} = {value:.6g}, expected [{lo}, {hi}]")

    def finish(self, rows):
        return {"checks": self.checks, "measurements": rows}


# Tightened electrical signoff limits (verified inside reference margins)
RECESSIVE_RESIDUAL_MAX_V = 0.015  # <= 15 mV (was 40 mV; ref = 0.124 mV)
DOM_CM_ERR_MAX_V = 0.020          # <= 20 mV (was 35 mV; ref = 3.48 mV)
TRACE_CM_BOUNCE_MAX_V = 0.65      # <= 650 mV (was 850 mV; ref = 573.2 mV)
ARB_DELAY_MAX_NS = 55.0           # <= 55 ns at 500 kb/s (was 95 ns; ref = 28.8 ns)
FAST_DELAY_MAX_NS = 32.0          # <= 32 ns at 5 Mb/s (was 42 ns; ref = 27.1 ns)
DELAY_SPREAD_MAX_NS = 18.0        # <= 18 ns per trace (was 25 ns; ref = 15.90 ns)
HYST_MIN_V = 0.08                 # >= 80 mV (was 40 mV; ref min = 158.1 mV)
HYST_MAX_V = 0.28                 # <= 280 mV (was 330 mV)
FAULT_CURRENT_MAX_MA = 150.0      # <= 150 mA (was 200 mA; ref = 121.0 mA)
STANDBY_CURRENT_MAX_UA = 550.0    # <= 550 uA (was 750 uA; ref = 452.2 uA)
NODE_POWER_MAX_MW = 250.0         # <= 250 mW (was 260 mW; ref = 229.3 mW)

# 30 atomic fine-grained checks summing to 100.0 points.
# Each entry is (check_id, weight, core_gated).
# Checks with core_gated=True earn 0.0 points unless ALL CORE_GATE_CHECKS pass,
# preventing an empty/starter submission from collecting passive/leakage points.
RUBRIC_SPEC = (
    # Arbitration (500 kb/s, PVT) — 16.0 pts
    ("arb_dominant_swing", 5.0, False),
    ("arb_rxd_levels", 5.0, False),
    ("arb_rxd_delay", 3.0, False),
    ("arb_delay_spread", 3.0, False),
    # Fast data (5 Mb/s, PVT) — 18.0 pts
    ("fast_data_dominant_swing", 5.0, False),
    ("fast_data_rxd_levels", 5.0, False),
    ("fast_data_rxd_delay", 4.0, False),
    ("fast_data_delay_spread", 4.0, False),
    # Bus release & common-mode balance (PVT, core-gated) — 8.5 pts
    ("bus_recessive_residual", 2.5, True),
    ("bus_dom_cm_error", 3.5, True),
    ("bus_trace_cm_bounce", 2.5, True),
    # Peer remote reception across 3 common-mode levels (PVT) — 5.0 pts
    ("remote_pulse_rx", 5.0, False),
    # Receiver thresholds & hysteresis (PVT, 2 slew rates) — 10.0 pts
    ("rx_rising_threshold", 3.0, False),
    ("rx_falling_threshold", 3.0, False),
    ("rx_pvt_hysteresis", 4.0, False),
    # 12-die deterministic SHA-256 TT local mismatch Monte Carlo — 10.0 pts
    ("mc_hysteresis_12die", 5.0, False),
    ("mc_traffic_12die", 5.0, False),
    # Unpowered fail-silent (vcc_off / vio_off) & power-sequencing restart — 10.5 pts
    ("unpowered_bus_leakage", 3.0, True),
    ("unpowered_rail_current", 2.5, True),
    ("unpowered_bus_perturbation", 2.5, True),
    ("supply_restart_recovery", 2.5, False),
    # Bus short-circuit protection & recovery (diff, low, high) — 6.0 pts
    ("fault_short_current", 3.0, True),
    ("fault_post_recovery", 3.0, True),
    # Standby & continuous-time wake filter — 8.5 pts
    ("wake_glitch_reject", 2.5, True),
    ("wake_pulse_accept", 3.5, False),
    ("standby_current", 2.5, True),
    # Active power & signoff integrity — 7.5 pts
    ("active_node_power", 3.0, True),
    ("standby_txd_override", 1.5, True),
    ("input_pin_current", 1.0, True),
    ("pin_kcl_soa", 2.0, True),
)

CHECKS = tuple(cid for cid, _w, _g in RUBRIC_SPEC)
CHECK_WEIGHTS = {cid: w for cid, w, _g in RUBRIC_SPEC}
CORE_GATE_CHECKS = (
    "arb_dominant_swing",
    "arb_rxd_levels",
    "fast_data_dominant_swing",
    "fast_data_rxd_levels",
    "remote_pulse_rx",
)
CORE_GATED_CHECKS = frozenset(cid for cid, _w, gated in RUBRIC_SPEC if gated)


def expected_checks_for_case(case):
    """Return the exact tuple of atomic check IDs exercised by `case`."""
    mode = case[0]
    checks = ["active_node_power", "input_pin_current", "pin_kcl_soa"]
    if mode == "bus":
        if len(case) > 9:
            checks.append("mc_traffic_12die")
        else:
            pfx = "fast_data" if case[8] == 200 else "arb"
            checks.extend(
                [
                    f"{pfx}_dominant_swing",
                    f"{pfx}_rxd_levels",
                    f"{pfx}_rxd_delay",
                    f"{pfx}_delay_spread",
                    "bus_recessive_residual",
                    "bus_dom_cm_error",
                    "bus_trace_cm_bounce",
                ]
            )
    elif mode == "hyst":
        if len(case) > 7:
            checks.append("mc_hysteresis_12die")
        else:
            checks.extend(
                ["rx_rising_threshold", "rx_falling_threshold", "rx_pvt_hysteresis"]
            )
    elif mode == "wake":
        checks.extend(
            [
                "wake_glitch_reject",
                "wake_pulse_accept",
                "standby_current",
                "standby_txd_override",
            ]
        )
    elif mode in ("vcc_off", "vio_off"):
        checks.extend(
            [
                "unpowered_bus_leakage",
                "unpowered_rail_current",
                "unpowered_bus_perturbation",
            ]
        )
    elif mode == "restart":
        checks.append("supply_restart_recovery")
    elif mode == "fault":
        checks.extend(["fault_short_current", "fault_post_recovery"])
    else:
        checks.append("remote_pulse_rx")
    return tuple(checks)


def grade(path, case):
    mode, _c, v, w, _temp, *extra = case
    func = {"bus": traffic, "fault": fault, "restart": restart}.get(mode, external)
    time, p, errors = func(path, case)
    r = Results()
    r.require("pin_kcl_soa", not errors, " ".join(errors[:2]))
    rows = []
    for k in "ab" if mode == "bus" else "a":

        def sig(pin, k=k):
            return p.real(k + pin)

        def amps(pin, k=k):
            return p.real(f"i(vm{k}{pin})")

        def window(a, b):
            if not time[0] <= a < b <= time[-1]:
                raise ValueError("Incomplete measurement window")
            return np.r_[a, time[(time > a) & (time < b)], b]

        def crossing(x):
            inds = np.flatnonzero(np.diff((x > w / 2).astype(int)))
            return (
                time[inds] + (w / 2 - x[inds]) * np.diff(time)[inds] / np.diff(x)[inds]
            )

        d = sig("canh") - sig("canl")
        common = (sig("canh") + sig("canl")) / 2
        y = sig("rxd")
        edges = crossing(y)
        power = sum(
            np.maximum(sig(a) * amps(a), 0) for a in ("vcc", "vio", "txd", "stb")
        )
        trap = getattr(np, "trapezoid", None) or np.trapz
        row = {
            "kcl_ua": np.max(abs(sum(amps(pin) for pin in rt.TOP_PINS))) * 1e6,
            "power_mw": trap(power, time) / (time[-1] - time[0]) * 1e3,
            "input_ua": max(
                abs(trap(amps(pin), time)) for pin in ("txd", "stb")
            ) * 1e6 / (time[-1] - time[0]),
        }
        r.limits("pin_kcl_soa", row, kcl_ua=(None, 3))
        r.limits("active_node_power", row, power_mw=(0, NODE_POWER_MAX_MW))
        r.limits("input_pin_current", row, input_ua=(None, 25))

        def logic(a, b, dominant, group, output=y, k=k):
            seg = np.interp(window(a, b), time, output)
            margin = (0.25 * w - seg.max()) if dominant else (seg.min() - 0.75 * w)
            r.require(group, margin >= 0, f"{k} RXD at {a:g} ns margin {margin:.4g} V")

        if mode == "bus":
            _load, _stub, pattern, bit = extra[:4]
            is_mc = len(extra) > 4
            is_fast = bit == 200
            pfx = "fast_data" if is_fast else "arb"
            c_swing = "mc_traffic_12die" if is_mc else f"{pfx}_dominant_swing"
            c_levels = "mc_traffic_12die" if is_mc else f"{pfx}_rxd_levels"
            c_delay = "mc_traffic_12die" if is_mc else f"{pfx}_rxd_delay"
            c_spread = "mc_traffic_12die" if is_mc else f"{pfx}_delay_spread"
            c_rec = "mc_traffic_12die" if is_mc else "bus_recessive_residual"
            c_cm = "mc_traffic_12die" if is_mc else "bus_dom_cm_error"
            c_bounce = "mc_traffic_12die" if is_mc else "bus_trace_cm_bounce"
            times = np.flatnonzero(np.diff(np.asarray(pattern) > 0)) + 1
            if len(times) != len(edges):
                msg = f"{k} saw {len(edges)} RXD edges, expected {len(times)}"
                for grp in (c_levels, c_delay, c_spread):
                    r.require(grp, False, msg)
            else:
                lag = edges - times * bit
                row.update(delay=lag.max(), advance=lag.min(), distortion=np.ptp(lag))
                dominant = np.asarray(pattern)[times] > 0
                row.update(
                    to_dominant_ns=lag[dominant].max(),
                    to_recessive_ns=lag[~dominant].max(),
                )
                r.limits(
                    c_delay,
                    row,
                    delay=(None, FAST_DELAY_MAX_NS if is_fast else ARB_DELAY_MAX_NS),
                    advance=(0, None),
                )
                r.limits(c_spread, row, distortion=(None, DELAY_SPREAD_MAX_NS))
            mins = []
            peaks = []
            idle = []
            cm = []
            for i, state in enumerate(pattern):
                start = (i + 0.56) * bit
                end = (i + 0.97) * bit
                logic(start, end, state > 0, c_levels)
                ts = window(start, end)
                diff = np.interp(ts, time, d)
                if state:
                    if state != 3:
                        mins.append(diff.min())
                        peaks.append(diff.max())
                    else:
                        r.require(
                            c_swing,
                            diff.min() >= 1.5 and diff.max() <= 4.2,
                            "overlap drive",
                        )
                    cm.append(np.max(abs(np.interp(ts, time, common) - v / 2)))
                else:
                    idle.append(abs(diff).max())
                if i and state and pattern[i - 1]:
                    logic((i - 0.03) * bit, start, True, c_levels)
            row.update(
                dom_min=min(mins),
                dom_max=max(peaks),
                idle=max(idle),
                cm=max(cm),
                bounce=np.max(abs(common - v / 2)),
            )
            r.limits(c_swing, row, dom_min=(1.50, None), dom_max=(None, 3.0))
            r.limits(c_rec, row, idle=(None, RECESSIVE_RESIDUAL_MAX_V))
            r.limits(c_cm, row, cm=(None, DOM_CM_ERR_MAX_V))
            r.limits(c_bounce, row, bounce=(None, TRACE_CM_BOUNCE_MAX_V))
        elif mode == "hyst":
            is_mc = len(extra) > 2
            if len(edges) == 2:
                rate = extra[1]
                rise_ok = y[0] > w / 2 and 300 <= edges[0] <= 300 + rate
                fall_ok = 600 + rate <= edges[1] <= 600 + 2 * rate
                up, down = np.interp(edges, time, d)
                row.update(up=up, down=down, width=up - down)
                if is_mc:
                    r.require(
                        "mc_hysteresis_12die",
                        rise_ok and fall_ok,
                        "expected RXD to fall on the rising ramp and rise on the falling ramp",
                    )
                    r.limits(
                        "mc_hysteresis_12die",
                        row,
                        up=(0.5, 0.93),
                        down=(0.3, 0.75),
                        width=(HYST_MIN_V, HYST_MAX_V),
                    )
                else:
                    r.require(
                        "rx_rising_threshold",
                        rise_ok,
                        "expected RXD to start high and fall on the rising ramp",
                    )
                    r.require(
                        "rx_falling_threshold",
                        fall_ok,
                        "expected RXD to rise on the falling ramp",
                    )
                    r.require(
                        "rx_pvt_hysteresis",
                        rise_ok and fall_ok,
                        "expected RXD to fall on the rising ramp and rise on the falling ramp",
                    )
                    r.limits("rx_rising_threshold", row, up=(0.5, 0.93))
                    r.limits("rx_falling_threshold", row, down=(0.3, 0.75))
                    r.limits("rx_pvt_hysteresis", row, width=(HYST_MIN_V, HYST_MAX_V))
            else:
                msg = f"expected two RXD crossings, got {len(edges)}"
                if is_mc:
                    r.require("mc_hysteresis_12die", False, msg)
                else:
                    for grp in (
                        "rx_rising_threshold",
                        "rx_falling_threshold",
                        "rx_pvt_hysteresis",
                    ):
                        r.require(grp, False, msg)
        elif mode == "wake":
            logic(100, 1220, False, "wake_glitch_reject")
            row["standby_diff"] = np.max(abs(np.interp(window(810, 1000), time, d)))
            r.limits("standby_txd_override", row, standby_diff=(None, 0.04))
            if len(edges) == 4:
                for i, (a, b) in enumerate(
                    zip([1250, 2050, 3200, 4200], [2050, 3200, 4200, 5400])
                ):
                    logic(a + 600, b - 20, i % 2 == 0, "wake_pulse_accept")
                    r.require(
                        "wake_pulse_accept",
                        150 < edges[i] - a < 600,
                        f"wake edge {i} at {edges[i]:.1f}",
                    )
            else:
                r.require("wake_pulse_accept", False, f"{len(edges)} wake edges")
            # Include both boundaries even on the adaptive transient time grid.
            ts = window(15, 260)
            supply = np.interp(ts, time, amps("vio") + amps("vcc"))
            row["idle_ua"] = 1e6 * trap(supply, ts) / (ts[-1] - ts[0])
            r.limits("standby_current", row, idle_ua=(0, STANDBY_CURRENT_MAX_UA))
        elif mode in ("vcc_off", "vio_off"):
            for i, (a, b, expected) in enumerate(
                [
                    (125, 230, 0),
                    (430, 620, 1.5),
                    (750, 830, 0),
                    (965, 1040, 1.5),
                    (1170, 1290, 0),
                ]
            ):
                ts = window(a, b)
                row[f"leak{i}"] = 1e6 * max(
                    abs(np.interp(ts, time, amps(pin))).max() for pin in ("canh", "canl")
                )
                row[f"dead{i}"] = 1e6 * abs(np.interp(ts, time, amps(mode.split("_")[0]))).max()
                row[f"error{i}"] = np.max(abs(np.interp(ts, time, d) - expected))
                r.limits("unpowered_bus_leakage", row, **{f"leak{i}": (None, 20)})
                r.limits("unpowered_rail_current", row, **{f"dead{i}": (None, 30)})
                r.limits(
                    "unpowered_bus_perturbation", row, **{f"error{i}": (None, 0.002)}
                )
        elif mode == "restart":
            for i in range(3, 7):
                logic(
                    i * 200 + 105,
                    i * 200 + 190,
                    i % 2 == 1,
                    "supply_restart_recovery",
                )
        elif mode == "fault":
            ts = window(400, 650)
            row["fault_ma"] = 1e3 * max(
                abs(np.interp(ts, time, amps(pin))).max() for pin in ("canh", "canl")
            )
            r.limits("fault_short_current", row, fault_ma=(None, FAULT_CURRENT_MAX_MA))
            for a, b, x in [(800, 890, 0), (1000, 1090, 1), (1210, 1320, 0)]:
                logic(a, b, x, "fault_post_recovery")
                r.require(
                    "fault_post_recovery",
                    np.min(np.interp(window(a, b), time, d)) > 1.45
                    if x
                    else np.max(abs(np.interp(window(a, b), time, d))) < 0.04,
                    "bus recovery",
                )
        else:
            for a, b, x in [
                (100, 240, 0),
                (350, 640, 1),
                (750, 840, 0),
                (950, 1040, 1),
                (1160, 1290, 0),
            ]:
                logic(a, b, x, "remote_pulse_rx")
            r.require("remote_pulse_rx", len(edges) == 4, f"{len(edges)} peer edges")
        rows.append({name: float(val) for name, val in row.items()})
    return r.finish(rows)
