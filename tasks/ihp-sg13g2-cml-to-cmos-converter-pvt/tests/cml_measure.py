"""Waveform measurements for the IHP SG13G2 CML-to-CMOS converter.

The same file is shipped in /app/signoff/ (public) and in the grader. Every measurement is computed directly from the
raw transient vectors checked by ihp_signoff.py, using deck .param values so the same module handles both the public
diagnostic benches and the hidden signoff benches without hardcoding hidden stimuli.
"""

import bisect
import math
import re

import ihp_netlist

PARAM_RE = re.compile(r"^\s*\.param\s+([a-z][a-z0-9_]*)\s*=\s*([^\s]+)\s*$", re.I | re.M)


class MeasureError(Exception):
    pass


def parse_params(deck_text):
    params = {}
    for match in PARAM_RE.finditer(deck_text):
        key = match.group(1).lower()
        try:
            params[key] = ihp_netlist.number(match.group(2))
        except ihp_netlist.NetlistError:
            continue
    return params


def _as_list(vec):
    return vec.tolist() if hasattr(vec, "tolist") else list(vec)


def _interp_at(t, y, ts):
    """Linearly interpolate y(ts) on a monotonically increasing time vector t."""
    idx = bisect.bisect_right(t, ts)
    if idx <= 0:
        return y[0]
    if idx >= len(t):
        return y[-1]
    t0, t1 = t[idx - 1], t[idx]
    if t1 == t0:
        return y[idx]
    return y[idx - 1] + (y[idx] - y[idx - 1]) * (ts - t0) / (t1 - t0)


def _slice_bounds(t, t0, t1):
    """Return index range [i0, i1) of points strictly inside (t0, t1)."""
    i0 = bisect.bisect_right(t, t0)
    i1 = bisect.bisect_left(t, t1)
    return i0, i1


def _integrate_window(t, y, t0, t1):
    """Exact trapezoidal integral of y(t) over [t0, t1] with linear endpoint interpolation."""
    if t1 <= t0:
        return 0.0
    i0, i1 = _slice_bounds(t, t0, t1)
    y0 = _interp_at(t, y, t0)
    y1 = _interp_at(t, y, t1)
    if i0 >= i1:
        return 0.5 * (y0 + y1) * (t1 - t0)
    acc = 0.5 * (y0 + y[i0]) * (t[i0] - t0)
    for k in range(i0, i1 - 1):
        acc += 0.5 * (y[k] + y[k + 1]) * (t[k + 1] - t[k])
    acc += 0.5 * (y[i1 - 1] + y1) * (t1 - t[i1 - 1])
    return acc


def _integrate_pos_neg(t, y, t0, t1):
    """Exact trapezoidal integrals of max(y, 0) and max(-y, 0) over [t0, t1], splitting zero-crossings."""
    if t1 <= t0:
        return 0.0, 0.0
    i0, i1 = _slice_bounds(t, t0, t1)
    pts_t = [t0] + t[i0:i1] + [t1]
    pts_y = [_interp_at(t, y, t0)] + y[i0:i1] + [_interp_at(t, y, t1)]
    qp = 0.0
    qn = 0.0
    for k in range(len(pts_t) - 1):
        ta, tb = pts_t[k], pts_t[k + 1]
        ya, yb = pts_y[k], pts_y[k + 1]
        dt = tb - ta
        if dt <= 0.0:
            continue
        if ya >= 0.0 and yb >= 0.0:
            qp += 0.5 * (ya + yb) * dt
        elif ya <= 0.0 and yb <= 0.0:
            qn += 0.5 * (-ya - yb) * dt
        else:
            frac = abs(ya) / (abs(ya) + abs(yb))
            dt1 = dt * frac
            dt2 = dt - dt1
            if ya > 0.0:
                qp += 0.5 * ya * dt1
                qn += 0.5 * (-yb) * dt2
            else:
                qn += 0.5 * (-ya) * dt1
                qp += 0.5 * yb * dt2
    return qp, qn


def _window_minmax(t, y, t0, t1):
    """Return (min, max) of y over [t0, t1], including linearly interpolated endpoints."""
    i0, i1 = _slice_bounds(t, t0, t1)
    y0 = _interp_at(t, y, t0)
    y1 = _interp_at(t, y, t1)
    lo = min(y0, y1)
    hi = max(y0, y1)
    for k in range(i0, i1):
        v = y[k]
        if v < lo:
            lo = v
        if v > hi:
            hi = v
    return lo, hi


def _crossings(t, y, thresh, direction, t_lo=None, t_hi=None):
    """Linearly interpolated threshold crossings in [t_lo, t_hi]. direction: +1 rising, -1 falling."""
    n = len(t)
    if n < 2:
        return []
    start = max(0, bisect.bisect_left(t, t_lo) - 1) if t_lo is not None else 0
    stop = min(n - 1, bisect.bisect_right(t, t_hi)) if t_hi is not None else n - 1
    out = []
    if direction > 0:
        for i in range(start, stop):
            a, b = y[i], y[i + 1]
            if a < thresh <= b:
                tc = t[i] + (thresh - a) / (b - a) * (t[i + 1] - t[i]) if b != a else t[i]
                if (t_lo is None or tc >= t_lo) and (t_hi is None or tc <= t_hi):
                    out.append(tc)
    else:
        for i in range(start, stop):
            a, b = y[i], y[i + 1]
            if a > thresh >= b:
                tc = t[i] + (thresh - a) / (b - a) * (t[i + 1] - t[i]) if b != a else t[i]
                if (t_lo is None or tc >= t_lo) and (t_hi is None or tc <= t_hi):
                    out.append(tc)
    return out


def _first_after(xs, t_after, t_before=None):
    idx = bisect.bisect_right(xs, t_after)
    if idx >= len(xs):
        return None
    val = xs[idx]
    if t_before is not None and val >= t_before:
        return None
    return val


def _last_before(xs, t_before, t_after=None):
    idx = bisect.bisect_left(xs, t_before) - 1
    if idx < 0:
        return None
    val = xs[idx]
    if t_after is not None and val <= t_after:
        return None
    return val


def _clamped_norm(vec, supply):
    inv = 1.0 / supply
    return [0.0 if v <= 0.0 else (1.0 if v >= supply else v * inv) for v in vec]


def _metered_power(t, vvdd, ivdd, sp, ip, sn, in_, w0, w1, tramp):
    """Anti-reservoir total metered power: max over full window, first half, second half, and [0, w1].
    Includes vdd (which also supplies ibias) plus non-negative average input-source power."""
    p_vdd_inst = [-v * i for v, i in zip(vvdd, ivdd)]
    p_sp_inst = [v * i for v, i in zip(sp, ip)]
    p_sn_inst = [v * i for v, i in zip(sn, in_)]

    def avg_p(a, b):
        span = b - a
        pv = _integrate_window(t, p_vdd_inst, a, b) / span
        psp = max(_integrate_window(t, p_sp_inst, a, b) / span, 0.0)
        psn = max(_integrate_window(t, p_sn_inst, a, b) / span, 0.0)
        return pv + psp + psn

    wmid = 0.5 * (w0 + w1)
    p_win = avg_p(w0, w1)
    p_h1 = avg_p(w0, wmid)
    p_h2 = avg_p(wmid, w1)
    eff_span = max(w1 - 0.5 * tramp, 1e-12)
    e_all = (
        _integrate_window(t, p_vdd_inst, 0.0, w1)
        + max(_integrate_window(t, p_sp_inst, 0.0, w1), 0.0)
        + max(_integrate_window(t, p_sn_inst, 0.0, w1), 0.0)
    )
    p_all = e_all / eff_span
    return max(p_win, p_h1, p_h2, p_all), p_win, p_h1, p_h2, p_all


def _require(raw, names):
    missing = [n for n in names if n not in raw]
    if missing:
        raise MeasureError(f"missing transient vector(s): {', '.join(missing)}")


def _require_time(t, t_min_end):
    if len(t) < 20 or t[-1] < t_min_end:
        raise MeasureError(f"incomplete transient: ended at {t[-1] if t else 0.0:.3e} s, need >= {t_min_end:.3e} s")
    for k in range(len(t) - 1):
        if t[k + 1] < t[k]:
            raise MeasureError("non-monotonic time axis")


def measure_clk(params, raw):
    """Measure multi-copy clock bench (tb_clk.spi / tb_clk_tt.spi)."""
    supply = params["supply"]
    tramp = params["tramp"]
    tstart = params["tstart"]
    tper = params["tper"]
    nwarm = int(round(params["nwarm"]))
    ncyc = int(round(params["ncyc"]))
    ncopies = int(round(params.get("ncopies", 4)))

    _require(raw, ["time"])
    t = _as_list(raw["time"])
    w0 = tstart + nwarm * tper
    w1 = w0 + ncyc * tper
    _require_time(t, w1 + 2.4 * tper)

    vm = 0.5 * supply
    v90 = 0.9 * supply
    v10 = 0.1 * supply
    wmid = 0.5 * (w0 + w1)

    total_nerr = 0
    worst_dcd = 0.0
    worst_tpd = 0.0
    worst_skew = 0.0
    worst_trise = 0.0
    worst_tfall = 0.0
    min_voh = 1.0
    max_vol = 0.0
    max_power = 0.0
    max_power_win = 0.0
    max_power_all = 0.0
    max_cin = 0.0
    max_idc = 0.0
    min_ibias = math.inf
    min_ibias_headroom = math.inf
    any_failed = False

    per_copy = {}

    for i in range(ncopies):
        _require(raw, [
            f"vdd{i}", f"ib{i}", f"sp{i}", f"sn{i}", f"inp{i}", f"inn{i}",
            f"out{i}", f"outb{i}", f"vdd{i}#branch", f"vap{i}#branch", f"van{i}#branch",
        ])
        vvdd = _as_list(raw[f"vdd{i}"])
        vib = _as_list(raw[f"ib{i}"])
        sp = _as_list(raw[f"sp{i}"])
        sn = _as_list(raw[f"sn{i}"])
        vip = _as_list(raw[f"inp{i}"])
        vin = _as_list(raw[f"inn{i}"])
        vo = _as_list(raw[f"out{i}"])
        vob = _as_list(raw[f"outb{i}"])
        ivdd = _as_list(raw[f"vdd{i}#branch"])
        ip = _as_list(raw[f"vap{i}#branch"])
        in_ = _as_list(raw[f"van{i}#branch"])
        dvin_src = params.get(f"dvin{i}", 0.1)

        # Always meter power, input current, input capacitance, and ibias compliance even if output stalls
        p_copy, p_win, _ph1, _ph2, p_all = _metered_power(t, vvdd, ivdd, sp, ip, sn, in_, w0, w1, tramp)
        max_power = max(max_power, p_copy)
        max_power_win = max(max_power_win, p_win)
        max_power_all = max(max_power_all, p_all)

        for i_pin, v_pin in ((ip, vip), (in_, vin)):
            idc = max(
                abs(_integrate_window(t, i_pin, w0, w1) / (w1 - w0)),
                abs(_integrate_window(t, i_pin, w0, wmid) / (wmid - w0)),
                abs(_integrate_window(t, i_pin, wmid, w1) / (w1 - wmid)),
            )
            max_idc = max(max_idc, idc)
            # Per-cycle bidirectional input charge, sliced on flat plateaus (-0.25*T offset from transitions)
            for m in range(ncyc):
                ca = w0 + (m - 0.25) * tper
                cb = ca + tper
                qp, qn = _integrate_pos_neg(t, i_pin, ca, cb)
                vlo_p, vhi_p = _window_minmax(t, v_pin, ca, cb)
                dv_pin = vhi_p - vlo_p
                if dv_pin < 0.5 * dvin_src:
                    max_cin = max(max_cin, 1.0)
                else:
                    dv_eff = min(dv_pin, dvin_src)
                    max_cin = max(max_cin, max(qp, qn) / dv_eff)

        ib_lo, _ib_hi = _window_minmax(t, vib, w0, w1)
        head_vec = [vd - vb for vd, vb in zip(vvdd, vib)]
        head_lo, _head_hi = _window_minmax(t, head_vec, w0, w1)
        min_ibias = min(min_ibias, ib_lo)
        min_ibias_headroom = min(min_ibias_headroom, head_lo)

        vo_c = _clamped_norm(vo, supply)
        vob_c = _clamped_norm(vob, supply)

        # Input zero crossings at the pins (finite burst of nwarm + ncyc + 1 pulses followed by static LOW)
        vdiff = [p - n for p, n in zip(vip, vin)]
        in_r = _crossings(t, vdiff, 0.0, +1, w0 - 0.15 * tper, w1 - 0.35 * tper)
        in_f = _crossings(t, vdiff, 0.0, -1, w0, w1 + 1.00 * tper)
        in_f_end = _first_after(in_f, w1 + 0.15 * tper, w1 + 0.85 * tper)
        if len(in_r) != ncyc or in_f_end is None:
            total_nerr += abs(len(in_r) - ncyc) + ncyc
            any_failed = True
            per_copy[f"dcd_{i}"] = 100.0
            continue

        tail_end = w1 + 2.4 * tper
        or_all = _crossings(t, vo, vm, +1, w0 - 0.25 * tper, tail_end)
        of_all = _crossings(t, vo, vm, -1, w0 - 0.25 * tper, tail_end)
        obr_all = _crossings(t, vob, vm, +1, w0 - 0.25 * tper, tail_end)
        obf_all = _crossings(t, vob, vm, -1, w0 - 0.25 * tper, tail_end)

        r_o, f_o, r_o2 = [], [], []
        f_ob, r_ob, f_ob2 = [], [], []
        inf_paired = []
        copy_ok = True
        for k, ir in enumerate(in_r):
            inf = _first_after(in_f, ir, ir + 0.85 * tper)
            ro = _first_after(or_all, ir, ir + 0.90 * tper)
            fob = _first_after(obf_all, ir, ir + 0.90 * tper)
            if inf is None or ro is None or fob is None:
                copy_ok = False
                break
            fo = _first_after(of_all, ro, inf + 0.90 * tper)
            rob = _first_after(obr_all, fob, inf + 0.90 * tper)
            if fo is None or rob is None:
                copy_ok = False
                break
            ro_next = _first_after(or_all, fo, fo + 0.95 * tper)
            fob_next = _first_after(obf_all, rob, rob + 0.95 * tper)
            if ro_next is None or fob_next is None:
                copy_ok = False
                break
            inf_paired.append(inf)
            r_o.append(ro)
            f_o.append(fo)
            r_o2.append(ro_next)
            f_ob.append(fob)
            r_ob.append(rob)
            f_ob2.append(fob_next)

        fo_end = _first_after(of_all, r_o2[-1], in_f_end + 0.90 * tper) if copy_ok else None
        rob_end = _first_after(obr_all, f_ob2[-1], in_f_end + 0.90 * tper) if copy_ok else None
        if not copy_ok or fo_end is None or rob_end is None:
            total_nerr += ncyc
            any_failed = True
            per_copy[f"dcd_{i}"] = 100.0
            continue

        # Post-burst static polarity & anti-aliasing check:
        # After the final closing pulse falls at in_f_end (vinp < vinn static), any modulo-T wrapped delay
        # (tpd >= T) or free-running oscillator emits extra crossings after fo_end/rob_end, and any 180-deg
        # inverted output settles to the wrong static rail during [w1 + 1.7*T, w1 + 2.3*T].
        eps = 1e-13
        tail_o_x = (
            len(_crossings(t, vo, vm, +1, fo_end + eps, tail_end))
            + len(_crossings(t, vo, vm, -1, fo_end + eps, tail_end))
        )
        tail_ob_x = (
            len(_crossings(t, vob, vm, +1, rob_end + eps, tail_end))
            + len(_crossings(t, vob, vm, -1, rob_end + eps, tail_end))
        )
        tail_a, tail_b = w1 + 1.7 * tper, w1 + 2.3 * tper
        vo_tail = _integrate_window(t, vo_c, tail_a, tail_b) / (tail_b - tail_a)
        vob_tail = _integrate_window(t, vob_c, tail_a, tail_b) / (tail_b - tail_a)
        tail_pol_err = (1 if vo_tail > 0.10 else 0) + (1 if vob_tail < 0.90 else 0)

        # Pulse-anchored glitch & full-swing edge count on out and outb
        o_r50 = len(_crossings(t, vo, vm, +1, r_o[0] - eps, r_o2[-1] - eps))
        o_f50 = len(_crossings(t, vo, vm, -1, r_o[0], r_o2[-1]))
        o_r90 = len(_crossings(t, vo, v90, +1, r_o[0], r_o2[-1]))
        o_f10 = len(_crossings(t, vo, v10, -1, r_o[0], r_o2[-1]))
        ob_f50 = len(_crossings(t, vob, vm, -1, f_ob[0] - eps, f_ob2[-1] - eps))
        ob_r50 = len(_crossings(t, vob, vm, +1, f_ob[0], f_ob2[-1]))
        ob_r90 = len(_crossings(t, vob, v90, +1, f_ob[0], f_ob2[-1]))
        ob_f10 = len(_crossings(t, vob, v10, -1, f_ob[0], f_ob2[-1]))
        copy_nerr = (
            tail_o_x + tail_ob_x + tail_pol_err * ncyc
            + abs(o_r50 - ncyc) + abs(o_f50 - ncyc) + abs(o_r90 - ncyc) + abs(o_f10 - ncyc)
            + abs(ob_f50 - ncyc) + abs(ob_r50 - ncyc) + abs(ob_r90 - ncyc) + abs(ob_f10 - ncyc)
        )
        total_nerr += copy_nerr
        if copy_nerr > 0:
            any_failed = True
            per_copy[f"dcd_{i}"] = 100.0
            continue

        # Pre-compute 10%/90% crossings once over the copy's anchored spans
        o_r10_all = _crossings(t, vo, v10, +1, r_o[0] - 0.4 * tper, r_o2[-1] + 0.2 * tper)
        o_r90_all = _crossings(t, vo, v90, +1, r_o[0] - 0.2 * tper, r_o2[-1] + 0.2 * tper)
        o_f90_all = _crossings(t, vo, v90, -1, r_o[0], r_o2[-1] + 0.2 * tper)
        o_f10_all = _crossings(t, vo, v10, -1, r_o[0], r_o2[-1] + 0.2 * tper)
        ob_r10_all = _crossings(t, vob, v10, +1, f_ob[0], f_ob2[-1] + 0.2 * tper)
        ob_r90_all = _crossings(t, vob, v90, +1, f_ob[0], f_ob2[-1] + 0.2 * tper)
        ob_f90_all = _crossings(t, vob, v90, -1, f_ob[0] - 0.4 * tper, f_ob2[-1] + 0.2 * tper)
        ob_f10_all = _crossings(t, vob, v10, -1, f_ob[0] - 0.2 * tper, f_ob2[-1] + 0.2 * tper)

        copy_dcd = 0.0
        for k in range(ncyc):
            ir, inf = in_r[k], inf_paired[k]
            ro, fo, ro_n = r_o[k], f_o[k], r_o2[k]
            fob, rob, fob_n = f_ob[k], r_ob[k], f_ob2[k]

            worst_tpd = max(worst_tpd, ro - ir, fob - ir, fo - inf, rob - inf)
            worst_skew = max(worst_skew, abs(ro - fob), abs(fo - rob))

            duty_o = (fo - ro) / (ro_n - ro)
            duty_ob = (fob_n - rob) / (fob_n - fob)
            copy_dcd = max(copy_dcd, abs(duty_o - 0.5) * 100.0, abs(duty_ob - 0.5) * 100.0)

            # 10-90% rise and 90-10% fall times anchored strictly around each 50% crossing
            for r_mid, r10_l, r90_l, prev_lim, next_lim in (
                (ro, o_r10_all, o_r90_all, ro - 0.40 * tper, fo),
                (rob, ob_r10_all, ob_r90_all, fob, fob_n),
            ):
                t10 = _last_before(r10_l, r_mid, prev_lim)
                t90 = _first_after(r90_l, r_mid, next_lim)
                if t10 is None or t90 is None:
                    any_failed = True
                else:
                    worst_trise = max(worst_trise, t90 - t10)

            for f_mid, f90_l, f10_l, prev_lim, next_lim in (
                (fo, o_f90_all, o_f10_all, ro, ro_n),
                (fob, ob_f90_all, ob_f10_all, fob - 0.40 * tper, rob),
            ):
                t90 = _last_before(f90_l, f_mid, prev_lim)
                t10 = _first_after(f10_l, f_mid, next_lim)
                if t90 is None or t10 is None:
                    any_failed = True
                else:
                    worst_tfall = max(worst_tfall, t10 - t90)

            # Clamped central-40% plateau levels
            pw_o, lw_o = fo - ro, ro_n - fo
            lw_ob, pw_ob = rob - fob, fob_n - rob
            voh_o = _integrate_window(t, vo_c, ro + 0.30 * pw_o, fo - 0.30 * pw_o) / (0.40 * pw_o)
            vol_o = _integrate_window(t, vo_c, fo + 0.30 * lw_o, ro_n - 0.30 * lw_o) / (0.40 * lw_o)
            vol_ob = _integrate_window(t, vob_c, fob + 0.30 * lw_ob, rob - 0.30 * lw_ob) / (0.40 * lw_ob)
            voh_ob = _integrate_window(t, vob_c, rob + 0.30 * pw_ob, fob_n - 0.30 * pw_ob) / (0.40 * pw_ob)
            min_voh = min(min_voh, voh_o, voh_ob)
            max_vol = max(max_vol, vol_o, vol_ob)

        worst_dcd = max(worst_dcd, copy_dcd)
        per_copy[f"dcd_{i}"] = copy_dcd

    if any_failed or total_nerr > 0:
        return {
            "clk_nerr": float(max(total_nerr, 1)),
            "dcd": 100.0,
            "tpd_max": 1.0,
            "skew": 1.0,
            "trise": 1.0,
            "tfall": 1.0,
            "voh": 0.0,
            "vol": 1.0,
            "power": max_power,
            "power_win": max_power_win,
            "power_all": max_power_all,
            "cin": max_cin,
            "idc_in": max_idc,
            "ibias_min": min_ibias,
            "ibias_headroom": min_ibias_headroom,
            **per_copy,
        }

    return {
        "clk_nerr": 0.0,
        "dcd": worst_dcd,
        "tpd_max": worst_tpd,
        "skew": worst_skew,
        "trise": worst_trise,
        "tfall": worst_tfall,
        "voh": min_voh,
        "vol": max_vol,
        "power": max_power,
        "power_win": max_power_win,
        "power_all": max_power_all,
        "cin": max_cin,
        "idc_in": max_idc,
        "ibias_min": min_ibias,
        "ibias_headroom": min_ibias_headroom,
        **per_copy,
    }


def measure_prbs(params, raw):
    """Measure PRBS data bench (tb_prbs.spi / tb_prbs_tt.spi).
    Reads the expected input bit stream directly from the ideal source nodes sp0 - sn0."""
    supply = params["supply"]
    tramp = params["tramp"]
    tstart = params["tstart"]
    ui = params["ui"]
    npre = int(round(params["npre"]))
    nbits = int(round(params["nbits"]))

    _require(raw, [
        "time", "vdd0", "ib0", "sp0", "sn0", "inp0", "inn0",
        "out0", "outb0", "vdd0#branch", "vap0#branch", "van0#branch",
    ])
    t = _as_list(raw["time"])
    w0 = tstart + npre * ui
    w1 = w0 + nbits * ui
    _require_time(t, w1 + 1.5 * ui)

    vvdd = _as_list(raw["vdd0"])
    vib = _as_list(raw["ib0"])
    sp = _as_list(raw["sp0"])
    sn = _as_list(raw["sn0"])
    vip = _as_list(raw["inp0"])
    vin = _as_list(raw["inn0"])
    vo = _as_list(raw["out0"])
    vob = _as_list(raw["outb0"])
    ivdd = _as_list(raw["vdd0#branch"])
    ip = _as_list(raw["vap0#branch"])
    in_ = _as_list(raw["van0#branch"])

    # Always meter power, input DC current, and ibias compliance
    power, p_win, _ph1, _ph2, p_all = _metered_power(t, vvdd, ivdd, sp, ip, sn, in_, w0, w1, tramp)
    wmid = 0.5 * (w0 + w1)
    max_idc = 0.0
    for i_pin in (ip, in_):
        idc = max(
            abs(_integrate_window(t, i_pin, w0, w1) / (w1 - w0)),
            abs(_integrate_window(t, i_pin, w0, wmid) / (wmid - w0)),
            abs(_integrate_window(t, i_pin, wmid, w1) / (w1 - wmid)),
        )
        max_idc = max(max_idc, idc)
    ib_lo, _ib_hi = _window_minmax(t, vib, w0, w1)
    head_lo, _head_hi = _window_minmax(t, [vd - vb for vd, vb in zip(vvdd, vib)], w0, w1)

    # Extract expected bit sequence from ideal differential source sp0 - sn0
    sdiff = [p - n for p, n in zip(sp, sn)]
    bits = []
    for k in range(npre + nbits):
        ts = tstart + (k + 0.5) * ui
        bits.append(1 if _interp_at(t, sdiff, ts) > 0.0 else 0)

    # Pin differential zero crossings and output 50% crossings
    vdiff = [p - n for p, n in zip(vip, vin)]
    in_r = _crossings(t, vdiff, 0.0, +1, w0 - 0.5 * ui, w1 + 0.5 * ui)
    in_f = _crossings(t, vdiff, 0.0, -1, w0 - 0.5 * ui, w1 + 0.5 * ui)
    vm = 0.5 * supply
    or_all = _crossings(t, vo, vm, +1, w0 - 0.5 * ui, w1 + 1.5 * ui)
    of_all = _crossings(t, vo, vm, -1, w0 - 0.5 * ui, w1 + 1.5 * ui)
    obr_all = _crossings(t, vob, vm, +1, w0 - 0.5 * ui, w1 + 1.5 * ui)
    obf_all = _crossings(t, vob, vm, -1, w0 - 0.5 * ui, w1 + 1.5 * ui)

    offs_o, offs_ob, skews = [], [], []
    co_times, cob_times = [], []
    trans_ok = True
    n_expected_trans = 0
    for k in range(npre, npre + nbits):
        if bits[k] == bits[k - 1]:
            continue
        n_expected_trans += 1
        te_nom = tstart + k * ui
        if bits[k] == 1:
            te_pin = _first_after(in_r, te_nom - 0.25 * ui, te_nom + 0.25 * ui)
            co = _first_after(or_all, te_pin, te_pin + 1.8 * ui) if te_pin is not None else None
            cob = _first_after(obf_all, te_pin, te_pin + 1.8 * ui) if te_pin is not None else None
        else:
            te_pin = _first_after(in_f, te_nom - 0.25 * ui, te_nom + 0.25 * ui)
            co = _first_after(of_all, te_pin, te_pin + 1.8 * ui) if te_pin is not None else None
            cob = _first_after(obr_all, te_pin, te_pin + 1.8 * ui) if te_pin is not None else None
        if te_pin is None or co is None or cob is None:
            trans_ok = False
            break
        offs_o.append(co - te_pin)
        offs_ob.append(cob - te_pin)
        skews.append(abs(co - cob))
        co_times.append(co)
        cob_times.append(cob)

    if not trans_ok or n_expected_trans < 2:
        return {
            "nerr": float(2 * nbits),
            "prbs_edge_err": float(max(n_expected_trans, 1)),
            "tj": 1.0,
            "tdel": 1.0,
            "skew": 1.0,
            "vhi": 0.0,
            "vlo": 1.0,
            "power": power,
            "power_win": p_win,
            "power_all": p_all,
            "idc_in": max_idc,
            "ibias_min": ib_lo,
            "ibias_headroom": head_lo,
        }

    # Verify zero extra glitches or missing transitions over the PRBS transition span
    span_o_lo, span_o_hi = co_times[0] - 0.25 * ui, co_times[-1] + 0.25 * ui
    span_ob_lo, span_ob_hi = cob_times[0] - 0.25 * ui, cob_times[-1] + 0.25 * ui
    n_o_edges = (
        len(_crossings(t, vo, vm, +1, span_o_lo, span_o_hi))
        + len(_crossings(t, vo, vm, -1, span_o_lo, span_o_hi))
    )
    n_ob_edges = (
        len(_crossings(t, vob, vm, +1, span_ob_lo, span_ob_hi))
        + len(_crossings(t, vob, vm, -1, span_ob_lo, span_ob_hi))
    )
    edge_err = abs(n_o_edges - n_expected_trans) + abs(n_ob_edges - n_expected_trans)

    tdel = sum(offs_o) / len(offs_o)
    tj = max(max(offs_o) - min(offs_o), max(offs_ob) - min(offs_ob))
    worst_skew = max(skews)

    # Sample every PRBS bit over a central 20%-UI plateau around (bit_center + tdel) using clamped rails
    vo_c = _clamped_norm(vo, supply)
    vob_c = _clamped_norm(vob, supply)
    nerr = 0
    vhi = 1.0
    vlo = 0.0
    half_win = 0.10 * ui
    for k in range(npre, npre + nbits):
        ts = tstart + (k + 0.5) * ui + tdel
        so = _integrate_window(t, vo_c, ts - half_win, ts + half_win) / (2.0 * half_win)
        sob = _integrate_window(t, vob_c, ts - half_win, ts + half_win) / (2.0 * half_win)
        if bits[k] == 1:
            vhi = min(vhi, so)
            vlo = max(vlo, sob)
            if so < 0.80:
                nerr += 1
            if sob > 0.20:
                nerr += 1
        else:
            vlo = max(vlo, so)
            vhi = min(vhi, sob)
            if so > 0.20:
                nerr += 1
            if sob < 0.80:
                nerr += 1

    if edge_err > 0:
        return {
            "nerr": float(max(nerr, edge_err)),
            "prbs_edge_err": float(edge_err),
            "tj": 1.0,
            "tdel": 1.0,
            "skew": 1.0,
            "vhi": 0.0,
            "vlo": 1.0,
            "power": power,
            "power_win": p_win,
            "power_all": p_all,
            "idc_in": max_idc,
            "ibias_min": ib_lo,
            "ibias_headroom": head_lo,
        }

    return {
        "nerr": float(nerr),
        "prbs_edge_err": 0.0,
        "tj": tj,
        "tdel": tdel,
        "skew": worst_skew,
        "vhi": vhi,
        "vlo": vlo,
        "power": power,
        "power_win": p_win,
        "power_all": p_all,
        "idc_in": max_idc,
        "ibias_min": ib_lo,
        "ibias_headroom": head_lo,
    }


def measure(deck_text, raw):
    """Dispatch clock or PRBS measurement based on the deck's .param definitions."""
    params = parse_params(deck_text)
    if "supply" not in params or "tramp" not in params or "tstart" not in params:
        raise MeasureError("deck missing required .param supply, tramp, or tstart")
    if "tper" in params:
        return measure_clk(params, raw)
    if "ui" in params:
        return measure_prbs(params, raw)
    raise MeasureError("deck must define either .param tper (clock bench) or .param ui (PRBS bench)")
