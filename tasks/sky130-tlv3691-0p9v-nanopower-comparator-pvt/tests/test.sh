#!/bin/bash
# >>> grading budget (uniform; TASK_QUALITY_STANDARD.md) >>>
# Identical in every task. Re-runs this script under a 3300 s (55 min) grading budget,
# 300 s below the 3600 s Harbor verifier timeout. If grading overruns, the whole process
# tree (verifier and every simulator, including ones started in a new session) is killed
# and the submission scores 0; Harbor never records a FAILED run with no reward.
if [ -z "${ADB_GRADING_BUDGET_ACTIVE:-}" ] && [ -f "$0" ] && command -v python3 >/dev/null 2>&1; then
  adb_rc=0
  ADB_GRADING_BUDGET_ACTIVE=1 python3 - "$0" "$@" <<'ADB_GRADING_BUDGET_PY' || adb_rc=$?
import ctypes, json, math, os, re, signal, subprocess, sys, time
BUDGET_S, GRACE_S = 3300, 20
script, args = sys.argv[1], sys.argv[2:]
shell = "bash" if "bash" in open(script, "rb").readline().decode("utf-8", "replace") else "sh"
log_dir = os.environ.get("VERIFIER_LOG_DIR") or "/logs/verifier"
try:
    ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0)  # PR_SET_CHILD_SUBREAPER
except Exception:
    pass

def _find_pa_config():
    sabs = os.path.abspath(script)
    cands = [os.path.join(os.path.dirname(sabs), "pa_config.json")]
    if sabs.startswith("/tests/"):
        cands.extend([
            "/tests/pa_config.json",
            "/app/analog_arena_tests/pa_config.json",
            "/opt/grader/pa_config.json",
        ])
    for cand in cands:
        if os.path.isfile(cand):
            return cand
    return None

pa_cfg_path = _find_pa_config()

def tree():
    if not os.path.isdir("/proc"):  # non-Linux host (e.g. local macOS run): nothing to walk
        return []
    kids = {}
    for d in os.listdir("/proc"):
        if d.isdigit():
            try:
                ppid = int(open("/proc/%s/stat" % d).read().rsplit(")", 1)[1].split()[1])
            except Exception:
                continue
            kids.setdefault(ppid, []).append(int(d))
    out, todo = [], [os.getpid()]
    while todo:
        for c in kids.get(todo.pop(), []):
            out.append(c)
            todo.append(c)
    return out

def kill_tree():
    for sig in (signal.SIGTERM, signal.SIGKILL):
        end = time.monotonic() + (GRACE_S if sig == signal.SIGTERM else 5)
        while True:
            pids = tree()
            for pid in pids:
                try:
                    os.kill(pid, sig)
                except Exception:
                    pass
            try:
                while os.waitpid(-1, os.WNOHANG)[0] > 0:
                    pass
            except ChildProcessError:
                pass
            if not pids or time.monotonic() > end:
                break
            time.sleep(0.5)

def write_zero(note):
    os.makedirs(log_dir, exist_ok=True)
    doc = {"reward": 0, "tests_total": 1, "tests_passed": 0, "partial": 0.0}
    if globals().get("pa_cfg_path"):
        doc.update({
            "pa_score": 0.0, "power_score": 0.0, "area_score": 0.0,
            "power_efficiency_ratio": 0.0, "area_efficiency_ratio": 0.0, "pa_efficiency_score": 0.0,
            "score_100": 0.0,
        })
    with open(os.path.join(log_dir, "reward.json"), "w") as f:
        f.write(json.dumps(doc) + "\n")
    if os.path.exists(os.path.join(log_dir, "reward.txt")):
        with open(os.path.join(log_dir, "reward.txt"), "w") as f:
            f.write("0.0\n")
    sys.stderr.write("grading budget: %s: reward 0\n" % note)

_PA_NON_POWER_RE = re.compile(
    r"\b(?:missing|incomplete|gated|not regulating|simulation failed|failed to simulate|"
    r"no result|no valid|non-finite|nan|inf|signoff|soa|backfeed|failed gain gate|"
    r"no completed run|no operating-point|not evaluated|not eligible|skipped|did not run|"
    r"timeout|timed out|invalid|forbidden|subcircuit|substrate|cycle|recursion)\b",
    re.IGNORECASE,
)

def _pa_load_json(vdir, fname, cache):
    if fname not in cache:
        p = os.path.join(vdir, fname)
        try:
            cache[fname] = json.load(open(p, encoding="utf-8")) if os.path.isfile(p) else None
        except Exception:
            cache[fname] = None
    return cache[fname]

def _pa_ctrf_tests(vdir, cache):
    ctrf = _pa_load_json(vdir, "new-ctrf.json", cache)
    if isinstance(ctrf, dict):
        tests = (ctrf.get("results") or {}).get("tests")
        if isinstance(tests, list):
            return tests
    chk = _pa_load_json(vdir, "checks.json", cache)
    if isinstance(chk, dict) and isinstance(chk.get("checks"), list):
        return chk["checks"]
    return []

def _pa_agg(vals, agg):
    clean = [v for v in vals if v is not None and math.isfinite(v)]
    if not clean:
        return None
    if agg == "min":
        return min(clean)
    if agg == "max":
        return max(clean)
    if agg == "abs_max":
        return max(abs(v) for v in clean)
    if agg == "mean":
        return sum(clean) / len(clean)
    return clean[0]

def _pa_extract(vdir, ext, cache):
    src = ext.get("source")
    scale = float(ext.get("scale", 1.0))
    agg = ext.get("agg", "first")
    if src == "ctrf_regex":
        t_exact, t_regex = ext.get("test"), ext.get("test_regex")
        pat = re.compile(ext["pattern"])
        vals = []
        for t in _pa_ctrf_tests(vdir, cache):
            name = str(t.get("name", ""))
            if t_exact is not None and name != t_exact:
                continue
            if t_regex is not None and not re.search(t_regex, name):
                continue
            msg = str(t.get("message", ""))
            for m in pat.finditer(msg):
                if agg == "max_numbers":
                    vals.extend(float(x) for x in re.findall(r"[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", m.group(1)))
                else:
                    for g in m.groups():
                        if g is not None:
                            vals.append(float(g))
        val = _pa_agg(vals, "max" if agg == "max_numbers" else agg)
        return val * scale if val is not None else None
    if src == "ctrf_extra":
        t_exact, t_regex, suffix, field = ext.get("test"), ext.get("test_regex"), ext.get("suffix"), ext["field"]
        vals = []
        for t in _pa_ctrf_tests(vdir, cache):
            name = str(t.get("name", ""))
            if t_exact is not None and name != t_exact:
                continue
            if t_regex is not None and not re.search(t_regex, name):
                continue
            if suffix is not None and not name.endswith(suffix):
                continue
            extra = t.get("extra")
            if isinstance(extra, dict) and field in extra and extra[field] is not None:
                vals.append(float(extra[field]))
        val = _pa_agg(vals, agg)
        return val * scale if val is not None else None
    if src == "report_metrics":
        rep = _pa_load_json(vdir, ext.get("file", "report.json"), cache)
        if not isinstance(rep, dict) or not isinstance(rep.get("metrics"), dict):
            return None
        field = ext["field"]
        vals = [float(v[field]) for v in rep["metrics"].values() if isinstance(v, dict) and v.get(field) is not None]
        val = _pa_agg(vals, agg)
        return val * scale if val is not None else None
    if src == "report_runs":
        rep = _pa_load_json(vdir, ext.get("file", "report.json"), cache)
        if not isinstance(rep, dict) or not isinstance(rep.get("runs"), list):
            return None
        r_re, c_key, where = ext.get("run_regex"), ext.get("check_key"), ext.get("where") or {}
        fields = ext.get("fields") or ([ext["field"]] if "field" in ext else [])
        vals = []
        for r in rep["runs"]:
            if r_re and not re.search(r_re, str(r.get("name", ""))):
                continue
            if c_key and c_key not in (r.get("checks") or {}):
                continue
            meas = r.get("measurements")
            items = meas if isinstance(meas, list) else ([meas] if isinstance(meas, dict) else [])
            for it in items:
                if not isinstance(it, dict) or any(it.get(wk) != wv for wk, wv in where.items()):
                    continue
                for f in fields:
                    if it.get(f) is not None:
                        vals.append(float(it[f]))
        val = _pa_agg(vals, agg)
        return val * scale if val is not None else None
    if src == "report_checks":
        rep = _pa_load_json(vdir, ext.get("file", "report.json"), cache)
        if not isinstance(rep, dict) or not isinstance(rep.get("checks"), list):
            return None
        cid, sub_field = ext["check_id"], ext.get("field")
        vals = []
        for c in rep["checks"]:
            if c.get("id") != cid:
                continue
            v = c.get("value")
            if isinstance(v, dict) and sub_field is not None:
                sv = v.get(sub_field)
                if isinstance(sv, (int, float)) and not isinstance(sv, bool):
                    vals.append(float(sv))
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                vals.append(float(v))
            elif isinstance(v, list):
                vals.extend(float(x) for x in v if isinstance(x, (int, float)) and not isinstance(x, bool))
            elif isinstance(v, dict):
                vals.extend(float(x) for x in v.values() if isinstance(x, (int, float)) and not isinstance(x, bool))
        val = _pa_agg(vals, agg)
        return val * scale if val is not None else None
    if src == "json_path":
        cur = _pa_load_json(vdir, ext["file"], cache)
        for part in ext["path"].split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, list):
                cur = next((it for it in cur if isinstance(it, dict) and it.get("name") == part), None)
                if cur is None:
                    return None
            else:
                return None
        if isinstance(cur, (int, float)) and not isinstance(cur, bool):
            return float(cur) * scale
        return None
    if src == "t35_cases":
        cdir = os.path.join(vdir, "cases")
        if not os.path.isdir(cdir):
            return None
        vals = []
        for fn in sorted(os.listdir(cdir)):
            if not fn.endswith(".json"):
                continue
            try:
                r = json.load(open(os.path.join(cdir, fn), encoding="utf-8"))
            except Exception:
                continue
            if ext.get("metric") == "power_mw" and isinstance(r, dict):
                for blk in ("before", "restored", "after"):
                    w = r.get(blk)
                    if isinstance(w, dict) and isinstance(w.get("p_mW"), (int, float)):
                        vals.append(float(w["p_mW"]))
        return max(vals) * scale if vals else None
    return None

def _pa_guard_ok(vdir, check_name, check_msg, guard, cache):
    kind = guard.get("kind")
    if kind == "ctrf_msg_bounds":
        for rule in guard.get("rules", []):
            m = re.search(rule["pattern"], check_msg)
            if not m:
                return False
            try:
                val = float(m.group(1))
            except Exception:
                return False
            if not math.isfinite(val):
                return False
            if "min" in rule and val < float(rule["min"]) - 1e-9:
                return False
            if "max" in rule and val > float(rule["max"]) + 1e-9:
                return False
            if "gt" in rule and val <= float(rule["gt"]):
                return False
        return True
    if kind == "checks_json_msgs_all_match":
        cj = _pa_load_json(vdir, guard.get("file", "checks.json"), cache)
        if not isinstance(cj, dict) or check_name not in cj:
            return False
        entry = cj[check_name]
        if isinstance(entry, list) and len(entry) >= 2 and isinstance(entry[1], list):
            msgs = entry[1]
        elif isinstance(entry, dict) and isinstance(entry.get("messages"), list):
            msgs = entry["messages"]
        else:
            return False
        if not msgs:
            return False
        pat = re.compile(guard["allow_regex"])
        gt_u = bool(guard.get("gt_upper"))
        for msg in msgs:
            m = pat.search(str(msg).strip())
            if not m:
                return False
            if gt_u:
                try:
                    if float(m.group(1)) <= float(m.group(2)):
                        return False
                except Exception:
                    return False
        return True
    if kind == "t17_mc_nonpower_ok":
        rep = _pa_load_json(vdir, guard.get("file", "report.json"), cache)
        if not isinstance(rep, dict) or not isinstance(rep.get("runs"), list):
            return False
        r_pat = re.compile(guard.get("run_regex", "^mm_"))
        matched = 0
        for run in rep["runs"]:
            if not isinstance(run, dict) or not r_pat.search(str(run.get("name", ""))):
                continue
            rows = run.get("measurements")
            if not isinstance(rows, list) or not rows:
                return False
            matched += 1
            for row in rows:
                if not isinstance(row, dict):
                    return False
                for key, lo, hi in (("supply", 0.0, None), ("lo_power", 0.0, 1.0), ("aux", 0.0, 1.5), ("input_ua", 0.0, 5.0)):
                    v = row.get(key)
                    if not isinstance(v, (int, float)) or not math.isfinite(v):
                        return False
                    if lo is not None and v < lo:
                        return False
                    if hi is not None and v > hi:
                        return False
            slp = rows[-1].get("sleep_ua")
            if not isinstance(slp, (int, float)) or not math.isfinite(slp) or not (-1.0 <= slp <= 20.0):
                return False
        return matched > 0
    return False

def _pa_has_signoff_error(vdir, cache):
    srt = os.path.join(vdir, "signoff-rules.txt")
    if os.path.isfile(srt):
        try:
            if any(ln.strip() for ln in open(srt, encoding="utf-8", errors="ignore")):
                return True
        except Exception:
            return True
    srj = _pa_load_json(vdir, "signoff-rules.json", cache)
    if isinstance(srj, dict) and srj.get("signoff_rules"):
        return True
    sj = _pa_load_json(vdir, "signoff.json", cache)
    if isinstance(sj, dict) and (sj.get("passed") is False or sj.get("ok") is False or sj.get("violations")):
        return True
    diag = _pa_load_json(vdir, "diagnostics.json", cache)
    if isinstance(diag, dict) and diag.get("status") in ("invalid_submission", "infrastructure_error", "evaluation_invalid"):
        return True
    return False

def _pa_score_power(val, limit, mode, ceiling=None):
    if val is None or not (math.isfinite(val) and math.isfinite(limit)):
        return 0.0
    if mode == "lower_ratio":
        if val <= 0.0 or limit <= 0.0:
            return 0.0
        return min(1.0, limit / val)
    if mode == "ceiling_gap":
        c = 100.0 if ceiling is None else float(ceiling)
        if c <= limit or val <= 0.0 or val >= c:
            return 0.0
        if val >= limit:
            return 1.0
        return max(0.0, min(1.0, (c - limit) / (c - val)))
    return 0.0

def _pa_power_eff(val, limit, mode, ceiling=None):
    if val is None or not (math.isfinite(val) and math.isfinite(limit)):
        return None
    if mode == "lower_ratio":
        return (limit / val) if (val > 0.0 and limit > 0.0) else None
    if mode == "ceiling_gap":
        c = 100.0 if ceiling is None else float(ceiling)
        return ((c - limit) / (c - val)) if (c > limit and 0.0 < val < c) else None
    return None

_PA_UNIT_TBL = {
    "": ("", 1.0),
    "a": ("a", 1.0), "ma": ("a", 1e-3), "ua": ("a", 1e-6), "\u00b5a": ("a", 1e-6), "na": ("a", 1e-9), "pa": ("a", 1e-12), "fa": ("a", 1e-15),
    "w": ("w", 1.0), "mw": ("w", 1e-3), "uw": ("w", 1e-6), "\u00b5w": ("w", 1e-6), "nw": ("w", 1e-9), "pw": ("w", 1e-12), "fw": ("w", 1e-15),
    "j": ("j", 1.0), "mj": ("j", 1e-3), "uj": ("j", 1e-6), "\u00b5j": ("j", 1e-6), "nj": ("j", 1e-9), "pj": ("j", 1e-12), "fj": ("j", 1e-15),
    "%": ("%", 1.0), "pct": ("%", 1.0),
}
_PA_NUM_P = r"[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"
_PA_UNIT_P = r"(?:f[awj]|p[awj]|n[awj]|[u\u00b5][awj]|m[awj]|[awj]|%|pct)?"
_PA_VAL_P = r"(?:\[\s*" + _PA_NUM_P + r"\s*,\s*(?P<v1r>" + _PA_NUM_P + r")\s*\]|(?P<v1>" + _PA_NUM_P + r"))"
_PA_SLASH_PAREN_RE = re.compile(
    r"(?P<v1a>" + _PA_NUM_P + r")\s*(?P<u1a>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])\s*/\s*"
    r"(?P<v1b>" + _PA_NUM_P + r")\s*(?P<u1b>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])\s*"
    r"\(\s*(?P<op><=|>=|<|>|\u2264|\u2265|limit(?:\s*(?:<=|>=|<|>|\u2264|\u2265))?|max(?:\s*(?:<=|<|\u2264))?|min(?:\s*(?:>=|>|\u2265))?)\s*"
    r"(?P<v2a>" + _PA_NUM_P + r")\s*(?P<u2a>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])\s*/\s*"
    r"(?P<v2b>" + _PA_NUM_P + r")\s*(?P<u2b>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])",
    re.IGNORECASE,
)
_PA_INTERVAL_RE = re.compile(
    _PA_VAL_P + r"\s*(?P<u1>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])\s*"
    r"\(\s*(?:(?:lim(?:it)?)\s*)?[\(\[]\s*"
    r"(?P<lo>" + _PA_NUM_P + r")\s*(?P<ulo>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])\s*,\s*"
    r"(?P<hi>" + _PA_NUM_P + r")\s*(?P<uhi>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])\s*[\)\]]\s*"
    r"(?P<u2>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])",
    re.IGNORECASE,
)
_PA_DIRECT_RE = re.compile(
    r"(?P<v1>" + _PA_NUM_P + r")\s*(?P<u1>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])\s*"
    r"(?P<op>>=|<=|>|<|\u2265|\u2264)\s*"
    r"(?P<v2>" + _PA_NUM_P + r")\s*(?P<u2>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])",
    re.IGNORECASE,
)
_PA_PAREN_RE = re.compile(
    _PA_VAL_P + r"\s*(?P<u1>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])\s*"
    r"\(\s*(?P<op><=|>=|<|>|\u2264|\u2265|limit(?:\s*(?:<=|>=|<|>|\u2264|\u2265))?|max(?:\s*(?:<=|<|\u2264))?|min(?:\s*(?:>=|>|\u2265))?|must\s+exceed)\s*"
    r"(?P<v2>" + _PA_NUM_P + r")\s*(?P<u2>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])",
    re.IGNORECASE,
)
_PA_EXCEEDS_RE = re.compile(
    r"(?P<v1>" + _PA_NUM_P + r")\s*(?P<u1>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])\s+"
    r"exceeds\s+(?:the\s+)?(?:upper\s+)?limit(?:\s+of)?\s+"
    r"(?P<v2>" + _PA_NUM_P + r")\s*(?P<u2>" + _PA_UNIT_P + r")(?![a-zA-Z%\u00b5])",
    re.IGNORECASE,
)
_PA_LEGACY_EXTRA_UPPER = {
    "idle_power_uW": 65.0,
    "cold_energy_nJ": 32.0,
    "long_cycle_energy_nJ": 10.0,
}

def _pa_eval_ratio_pair(v1_s, u1_s, v2_s, u2_s, op_raw, mode, c):
    u1, u2 = (u1_s or "").lower(), (u2_s or "").lower()
    if u1 not in _PA_UNIT_TBL or u2 not in _PA_UNIT_TBL:
        return None
    d1, s1 = _PA_UNIT_TBL[u1]
    d2, s2 = _PA_UNIT_TBL[u2]
    if d1 and d2 and d1 != d2:
        return None
    dim = d1 or d2
    try:
        v1, v2 = float(v1_s), float(v2_s)
    except Exception:
        return None
    if not (math.isfinite(v1) and math.isfinite(v2)):
        return None
    op = re.sub(r"\s+", " ", (op_raw or "").strip().lower())
    is_eff = dim == "%" or (mode == "ceiling_gap" and dim == "")
    if is_eff:
        if op in ("<", "<=", "\u2264", ">", ">=", "\u2265", "must exceed", "min", "min >", "min >=", "min \u2265", "limit >=", "limit >", "limit \u2265"):
            if 0.0 < v1 < v2 < c:
                r = (c - v2) / (c - v1)
                if r > 0.0:
                    return 0.999999 if r >= 1.0 - 1e-9 else r
    else:
        if op in (">", ">=", "\u2265", "<=", "<", "\u2264", "limit", "limit <=", "limit <", "limit \u2264", "max", "max <=", "max <", "max \u2264"):
            sv1 = v1 * (s1 if d1 else s2)
            sv2 = v2 * (s2 if d2 else s1)
            if sv1 > sv2 > 0.0:
                r = sv2 / sv1
                if r > 0.0:
                    return 0.999999 if r >= 1.0 - 1e-9 else r
    return None

def _pa_mask_spans(text, spans):
    if not spans:
        return text
    chars = list(text)
    for st, en in spans:
        for idx in range(st, en):
            chars[idx] = " "
    return "".join(chars)

def _pa_parse_failed_power_ratios(msg, mode="lower_ratio", ceiling=None):
    c = 100.0 if ceiling is None else float(ceiling)
    work = msg or ""
    ratios = []

    slash_spans = []
    for m in _PA_SLASH_PAREN_RE.finditer(work):
        u1a, u1b = (m.group("u1a") or "").lower(), (m.group("u1b") or "").lower()
        u2a, u2b = (m.group("u2a") or "").lower(), (m.group("u2b") or "").lower()
        u1a_e, u1b_e = u1a or u1b, u1b or u1a
        u2a_e, u2b_e = u2a or u2b, u2b or u2a
        if any(u not in _PA_UNIT_TBL for u in (u1a_e, u1b_e, u2a_e, u2b_e)):
            continue
        d1a, _ = _PA_UNIT_TBL[u1a_e]
        d1b, _ = _PA_UNIT_TBL[u1b_e]
        d2a, _ = _PA_UNIT_TBL[u2a_e]
        d2b, _ = _PA_UNIT_TBL[u2b_e]
        if (d1a and d2a and d1a != d2a) or (d1b and d2b and d1b != d2b):
            continue
        ra = _pa_eval_ratio_pair(m.group("v1a"), u1a_e, m.group("v2a"), u2a_e, m.group("op"), mode, c)
        rb = _pa_eval_ratio_pair(m.group("v1b"), u1b_e, m.group("v2b"), u2b_e, m.group("op"), mode, c)
        if ra is not None:
            ratios.append(ra)
        if rb is not None:
            ratios.append(rb)
        slash_spans.append((m.start(), m.end()))
    work = _pa_mask_spans(work, slash_spans)

    iv_spans = []
    for m in _PA_INTERVAL_RE.finditer(work):
        v1_s = m.group("v1r") if m.group("v1r") is not None else m.group("v1")
        u1 = (m.group("u1") or "").lower()
        u2_t = (m.group("u2") or "").lower()
        ulo = (m.group("ulo") or u2_t).lower()
        uhi = (m.group("uhi") or u2_t).lower()
        if any(u not in _PA_UNIT_TBL for u in (u1, ulo, uhi)):
            continue
        d1, _ = _PA_UNIT_TBL[u1]
        d_lo, _ = _PA_UNIT_TBL[ulo]
        d_hi, _ = _PA_UNIT_TBL[uhi]
        if (d1 and d_hi and d1 != d_hi) or (d1 and d_lo and d1 != d_lo):
            continue
        dim = d1 or d_hi or d_lo
        is_eff = dim == "%" or (mode == "ceiling_gap" and dim == "")
        if is_eff:
            r = _pa_eval_ratio_pair(v1_s, u1, m.group("lo"), ulo, ">=", mode, c)
        else:
            r = _pa_eval_ratio_pair(v1_s, u1, m.group("hi"), uhi, "<=", mode, c)
        if r is not None:
            ratios.append(r)
        iv_spans.append((m.start(), m.end()))
    work = _pa_mask_spans(work, iv_spans)

    for m in _PA_DIRECT_RE.finditer(work):
        r = _pa_eval_ratio_pair(m.group("v1"), m.group("u1"), m.group("v2"), m.group("u2"), m.group("op"), mode, c)
        if r is not None:
            ratios.append(r)
    for m in _PA_PAREN_RE.finditer(work):
        v1_s = m.group("v1r") if m.group("v1r") is not None else m.group("v1")
        r = _pa_eval_ratio_pair(v1_s, m.group("u1"), m.group("v2"), m.group("u2"), m.group("op"), mode, c)
        if r is not None:
            ratios.append(r)
    for m in _PA_EXCEEDS_RE.finditer(work):
        r = _pa_eval_ratio_pair(m.group("v1"), m.group("u1"), m.group("v2"), m.group("u2"), ">", mode, c)
        if r is not None:
            ratios.append(r)
    return ratios

def _pa_legacy_extra_ratios(check_name, extra):
    if not isinstance(extra, dict):
        return []
    raw_v = extra.get("value")
    if not isinstance(raw_v, (int, float)) or isinstance(raw_v, bool) or not math.isfinite(raw_v):
        return []
    val = float(raw_v)
    raw_u = extra.get("upper")
    if isinstance(raw_u, (int, float)) and not isinstance(raw_u, bool) and math.isfinite(raw_u):
        lim = float(raw_u)
    else:
        lim = _PA_LEGACY_EXTRA_UPPER.get(check_name.rsplit("/", 1)[-1])
    if lim is None or not (val > lim > 0.0):
        return []
    r = lim / val
    return [0.999999 if r >= 1.0 - 1e-9 else r]

def _pa_load_power_metrics(vdir, cache):
    pm = _pa_load_json(vdir, "power_metrics.json", cache)
    if isinstance(pm, dict) and pm.get("schema_version") == "1.0" and isinstance(pm.get("checks"), list):
        return pm
    return None

def _pa_apply_post_score(vdir, cfg_path):
    rpath = os.path.join(vdir, "reward.json")
    if not os.path.isfile(rpath):
        return
    try:
        pa_cfg = json.load(open(cfg_path, encoding="utf-8"))
        rj = json.load(open(rpath, encoding="utf-8"))
        if not isinstance(rj, dict):
            rj = {}
        orig_reward = float(rj.get("reward", 0))
        cache = {}
        asj = _pa_load_json(vdir, "area_status.json", cache)
        area_status = asj if isinstance(asj, dict) else None

        a_max = float(pa_cfg["area_max_um2"])
        abort_mult = float(pa_cfg.get("area_hard_abort_mult", 10.0))
        w_p = float(pa_cfg.get("power_weight", 0.5))
        w_a = float(pa_cfg.get("area_weight", 0.5))

        area_um2 = None
        area_runaway = False
        if area_status is None:
            area_runaway = True
        else:
            raw_a = area_status.get("area_um2")
            if isinstance(raw_a, (int, float)) and not isinstance(raw_a, bool) and math.isfinite(raw_a):
                area_um2 = float(raw_a)
            area_runaway = bool(area_status.get("runaway", False)) or (
                area_um2 is None or area_um2 <= 0.0 or area_um2 > abort_mult * a_max * (1.0 + 1e-9)
            )
        area_exceeded = (
            area_um2 is not None
            and math.isfinite(area_um2)
            and area_um2 > a_max * (1.0 + 1e-9)
        )

        pm = _pa_load_power_metrics(vdir, cache)
        pm_by_check = {}
        if pm is not None:
            for row in pm["checks"]:
                if isinstance(row, dict) and isinstance(row.get("check"), str) and row["check"]:
                    pm_by_check.setdefault(row["check"], []).append(row)

        pwr_cfg = pa_cfg["power"]
        p_mode, p_lim, p_ceil = str(pwr_cfg["mode"]), float(pwr_cfg["limit"]), pwr_cfg.get("ceiling")
        p_val = None
        if pm is not None:
            raw_pv = pm.get("primary_power_value")
            if isinstance(raw_pv, (int, float)) and not isinstance(raw_pv, bool) and math.isfinite(raw_pv):
                p_val = float(raw_pv)
        if p_val is None:
            p_val = _pa_extract(vdir, pwr_cfg["extract"], cache)

        power_checks = set(pa_cfg.get("power_checks") or [])
        area_checks = set(pa_cfg.get("area_checks") or [])
        guards = pa_cfg.get("power_check_guards") or {}

        final_reward, pa_score, power_score, area_score = 0, 0.0, 0.0, 0.0
        p_eff, a_eff, pa_eff = 0.0, 0.0, 0.0
        if not area_runaway and not _pa_has_signoff_error(vdir, cache):
            orig_passed = orig_reward >= 1.0
            failed_p, failed_a = [], []
            struct_cands, legacy_failed_p = [], []
            if orig_passed:
                perf_ok = True
            else:
                tests = _pa_ctrf_tests(vdir, cache)
                perf_ok = bool(tests)
                for t in tests:
                    st = str(t.get("status", "")).lower()
                    if st == "passed" or (st == "" and bool(t.get("passed") or t.get("ok"))):
                        continue
                    name, msg = str(t.get("name", "")), str(t.get("message", ""))
                    if name in area_checks:
                        failed_a.append(name)
                        continue
                    if name in power_checks:
                        rows = pm_by_check.get(name)
                        if rows:
                            if any(bool(r.get("non_power_failure")) for r in rows):
                                perf_ok = False
                                break
                            if any(not isinstance(r.get("passed"), bool) for r in rows):
                                perf_ok = False
                                break
                            frows = [r for r in rows if not r["passed"]]
                            if not frows:
                                perf_ok = False
                                break
                            row_ok = True
                            for r in frows:
                                rmode = r.get("mode") if r.get("mode") is not None else p_mode
                                if rmode not in ("lower_ratio", "ceiling_gap"):
                                    row_ok = False
                                    break
                                meas, lim = r.get("measured"), r.get("limit")
                                if (
                                    not isinstance(meas, (int, float)) or isinstance(meas, bool) or not math.isfinite(meas)
                                    or not isinstance(lim, (int, float)) or isinstance(lim, bool) or not math.isfinite(lim)
                                ):
                                    row_ok = False
                                    break
                                meas_f, lim_f = float(meas), float(lim)
                                if rmode == "lower_ratio":
                                    if meas_f <= 0.0 or lim_f <= 0.0:
                                        row_ok = False
                                        break
                                    r_sc = _pa_score_power(meas_f, lim_f, "lower_ratio")
                                else:
                                    raw_c = r.get("ceiling")
                                    if raw_c is None:
                                        ceil_f = 100.0
                                    elif isinstance(raw_c, (int, float)) and not isinstance(raw_c, bool) and math.isfinite(raw_c):
                                        ceil_f = float(raw_c)
                                    else:
                                        row_ok = False
                                        break
                                    if not (0.0 < meas_f < ceil_f and ceil_f > lim_f):
                                        row_ok = False
                                        break
                                    r_sc = _pa_score_power(meas_f, lim_f, "ceiling_gap", ceiling=ceil_f)
                                if not math.isfinite(r_sc) or r_sc <= 0.0:
                                    row_ok = False
                                    break
                                if r_sc >= 1.0 - 1e-9:
                                    r_sc = 0.999999
                                struct_cands.append(r_sc)
                            if not row_ok:
                                perf_ok = False
                                break
                            failed_p.append((name, msg))
                            continue
                        if _PA_NON_POWER_RE.search(msg):
                            perf_ok = False
                            break
                        if name in guards and not _pa_guard_ok(vdir, name, msg, guards[name], cache):
                            perf_ok = False
                            break
                        extra = t.get("extra") if isinstance(t.get("extra"), dict) else None
                        failed_p.append((name, msg))
                        legacy_failed_p.append((name, msg, extra))
                        continue
                    perf_ok = False
                    break
                if perf_ok and not failed_p and not failed_a and not area_exceeded:
                    perf_ok = False

            if perf_ok:
                if not failed_p:
                    power_score, power_passed = 1.0, True
                elif not legacy_failed_p and struct_cands:
                    power_score, power_passed = min(struct_cands), False
                else:
                    prim_s = (
                        _pa_score_power(p_val, p_lim, p_mode, ceiling=p_ceil)
                        if (p_val is not None and math.isfinite(p_val))
                        else None
                    )
                    prim_ex = False
                    if p_val is not None and math.isfinite(p_val):
                        if p_mode == "lower_ratio":
                            prim_ex = p_val > p_lim > 0.0
                        elif p_mode == "ceiling_gap":
                            cv = 100.0 if p_ceil is None else float(p_ceil)
                            prim_ex = 0.0 < p_val < p_lim < cv
                    cands = list(struct_cands)
                    if prim_s is not None and prim_ex and prim_s > 0.0:
                        cands.append(0.999999 if prim_s >= 1.0 - 1e-9 else prim_s)
                    for _cn, _cm, _ce in legacy_failed_p:
                        mr = _pa_parse_failed_power_ratios(_cm, p_mode, ceiling=p_ceil)
                        cands.extend(mr)
                        if not mr:
                            cands.extend(_pa_legacy_extra_ratios(_cn, _ce))
                    if prim_s is not None and prim_s <= 0.0:
                        power_score = 0.0
                    elif cands:
                        power_score = min(cands)
                    else:
                        power_score = 0.0
                    power_passed = False

                if area_um2 is not None:
                    area_score = min(1.0, a_max / area_um2) if (0.0 < area_um2 <= abort_mult * a_max * (1.0 + 1e-9)) else 0.0
                    area_passed = (area_um2 <= a_max * (1.0 + 1e-9)) and not failed_a
                else:
                    area_score, area_passed = 0.0, False

                pa_score = round(w_p * power_score + w_a * area_score, 6)
                power_score = round(power_score, 6)
                area_score = round(area_score, 6)
                final_reward = 1 if (orig_passed and power_passed and area_passed and abs(pa_score - 1.0) <= 1e-9) else 0
                if final_reward == 1:
                    raw_pe = _pa_power_eff(p_val, p_lim, p_mode, ceiling=p_ceil)
                    p_eff = round(max(1.0, raw_pe), 6) if (raw_pe is not None and math.isfinite(raw_pe)) else 1.0
                    a_eff = round(max(1.0, a_max / area_um2), 6) if (area_um2 is not None and math.isfinite(area_um2) and area_um2 > 0.0) else 1.0
                    pa_eff = round(math.sqrt(p_eff * a_eff), 6)

        out_doc = {}
        for k, v in rj.items():
            if isinstance(v, bool):
                out_doc[k] = int(v)
            elif isinstance(v, (int, float)) and math.isfinite(v):
                out_doc[k] = v
        out_doc["reward"] = int(final_reward)
        out_doc["pa_score"] = float(pa_score)
        out_doc["power_score"] = float(power_score)
        out_doc["area_score"] = float(area_score)
        out_doc["power_efficiency_ratio"] = float(p_eff)
        out_doc["area_efficiency_ratio"] = float(a_eff)
        out_doc["pa_efficiency_score"] = float(pa_eff)
        out_doc["partial"] = float(pa_score)
        out_doc["score_100"] = round(100.0 * float(pa_score), 2)
        with open(rpath, "w", encoding="utf-8") as f:
            f.write(json.dumps(out_doc) + "\n")
        rtxt = os.path.join(vdir, "reward.txt")
        if os.path.exists(rtxt):
            with open(rtxt, "w", encoding="utf-8") as f:
                f.write("1\n" if final_reward else "0\n")
    except Exception as exc:
        sys.stderr.write("pa post-scorer error (failing closed): %s\n" % exc)
        try:
            with open(rpath, "w", encoding="utf-8") as f:
                f.write(json.dumps({
                    "reward": 0, "pa_score": 0.0, "power_score": 0.0,
                    "area_score": 0.0, "power_efficiency_ratio": 0.0,
                    "area_efficiency_ratio": 0.0, "pa_efficiency_score": 0.0,
                    "partial": 0.0, "score_100": 0.0,
                }) + "\n")
            rtxt = os.path.join(vdir, "reward.txt")
            if os.path.exists(rtxt):
                with open(rtxt, "w", encoding="utf-8") as f:
                    f.write("0\n")
        except Exception:
            pass

signal.signal(signal.SIGTERM, lambda *_: (kill_tree(), sys.exit(143)))
child_env = None
if pa_cfg_path:
    _as_path = os.path.join(log_dir, "area_status.json")
    _pm_path = os.path.join(log_dir, "power_metrics.json")
    for _stale in (_as_path, _pm_path):
        try:
            if os.path.exists(_stale):
                os.remove(_stale)
        except OSError:
            pass
    child_env = dict(os.environ)
    child_env["ADB_SOFT_AREA"] = "1"
    child_env["ADB_AREA_STATUS_JSON"] = _as_path
t0 = time.monotonic()
child = subprocess.Popen([shell, script] + args, stdin=subprocess.DEVNULL, env=child_env)
try:
    rc = child.wait(timeout=BUDGET_S)
except subprocess.TimeoutExpired:
    kill_tree()
    try:  # direct child as a fallback when /proc is unavailable
        child.kill()
        child.wait(5)
    except Exception:
        pass
    write_zero("grading exceeded %d s" % BUDGET_S)
    sys.exit(0)
elapsed = time.monotonic() - t0
kill_tree()  # reap simulators left behind by an otherwise finished run
code = 128 - rc if rc < 0 else rc
have = [n for n in ("reward.json", "reward.txt")
        if os.path.isfile(os.path.join(log_dir, n)) and os.path.getsize(os.path.join(log_dir, n)) > 0]
if not have:
    write_zero("verifier exited with status %d after %d s without writing a reward%s"
               % (code, elapsed, " (killed by SIGKILL, likely out of memory)" if rc == -9 or code == 137 else ""))
elif pa_cfg_path:
    _pa_apply_post_score(log_dir, pa_cfg_path)
sys.exit(code)
ADB_GRADING_BUDGET_PY
  exit "$adb_rc"
fi
# <<< grading budget <<<
set -uo pipefail
export OMP_NUM_THREADS=1
trap 'if [ ! -f /logs/verifier/reward.json ]; then mkdir -p /logs/verifier; printf "%s\n" "{\"reward\":0,\"tests_total\":8,\"tests_passed\":0,\"partial\":0.0}" > /logs/verifier/reward.json; fi' EXIT

test -s /app/circuit.spi || exit 0
/opt/analog-arena/check_circuit.py /app/circuit.spi --enforce-sky130-geometry --sky130-per-finger-width \
    --allow-pdk sky130_fd_pr__nfet_01v8 sky130_fd_pr__pfet_01v8 sky130_fd_pr__nfet_01v8_lvt sky130_fd_pr__pfet_01v8_lvt sky130_fd_pr__pfet_01v8_hvt \
                sky130_fd_pr__res_high_po sky130_fd_pr__res_xhigh_po sky130_fd_pr__cap_mim_m3_1 sky130_fd_pr__cap_mim_m3_2 \
    --require-subcircuit nanopower_comparator vdd vss vinp vinn vout || exit 0
python3 /app/analog_arena_tests/netlist_rules.py /app/circuit.spi || exit 0
python3 /app/analog_arena_tests/verify.py
