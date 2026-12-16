#!/usr/bin/env sh
# >>> grading budget (uniform; TASK_QUALITY_STANDARD.md) >>>
# Identical in every task. Re-runs this script under a 3300 s (55 min) grading budget,
# 300 s below the 3600 s Harbor verifier timeout. If grading overruns, the whole process
# tree (verifier and every simulator, including ones started in a new session) is killed
# and the submission scores 0; Harbor never records a FAILED run with no reward.
if [ -z "${ADB_GRADING_BUDGET_ACTIVE:-}" ] && [ -f "$0" ] && command -v python3 >/dev/null 2>&1; then
  adb_rc=0
  ADB_GRADING_BUDGET_ACTIVE=1 python3 - "$0" "$@" <<'ADB_GRADING_BUDGET_PY' || adb_rc=$?
import ctypes, json, os, signal, subprocess, sys, time
BUDGET_S, GRACE_S = 3300, 20
script, args = sys.argv[1], sys.argv[2:]
shell = "bash" if "bash" in open(script, "rb").readline().decode("utf-8", "replace") else "sh"
log_dir = os.environ.get("VERIFIER_LOG_DIR") or "/logs/verifier"
try:
    ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0)  # PR_SET_CHILD_SUBREAPER
except Exception:
    pass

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
    with open(os.path.join(log_dir, "reward.json"), "w") as f:
        f.write(json.dumps({"reward": 0, "tests_total": 1, "tests_passed": 0, "partial": 0.0}) + "\n")
    if os.path.exists(os.path.join(log_dir, "reward.txt")):
        with open(os.path.join(log_dir, "reward.txt"), "w") as f:
            f.write("0.0\n")
    sys.stderr.write("grading budget: %s: reward 0\n" % note)

signal.signal(signal.SIGTERM, lambda *_: (kill_tree(), sys.exit(143)))
t0 = time.monotonic()
child = subprocess.Popen([shell, script] + args, stdin=subprocess.DEVNULL)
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
sys.exit(code)
ADB_GRADING_BUDGET_PY
  exit "$adb_rc"
fi
# <<< grading budget <<<
set -u

export OMP_NUM_THREADS=1
export PYTHONDONTWRITEBYTECODE=1
printf '%s\n' 'set ngbehavior=hsa' 'set num_threads=1' > /root/.spiceinit
mkdir -p /logs/verifier
rm -f /logs/verifier/reward.json /logs/verifier/reward.txt /logs/verifier/checks.json /logs/verifier/new-ctrf.json /logs/verifier/signoff-rules.txt /logs/verifier/signoff-rules.json
trap 'if [ ! -f /logs/verifier/reward.json ]; then printf "%s\n" "{\"reward\":0,\"tests_total\":9,\"tests_passed\":0,\"partial\":0.0}" > /logs/verifier/reward.json; printf "0.0\n" > /logs/verifier/reward.txt; fi' EXIT

test -s /app/circuit.spi || exit 0
/opt/analog-arena/check_circuit.py /app/circuit.spi --enforce-sky130-geometry --enforce-sky130-passive-geometry --sky130-per-finger-width \
    --allow-pdk sky130_fd_pr__nfet_g5v0d10v5 sky130_fd_pr__pfet_g5v0d10v5 \
    sky130_fd_pr__nfet_05v0_nvt sky130_fd_pr__nfet_03v3_nvt \
    sky130_fd_pr__nfet_01v8 sky130_fd_pr__pfet_01v8 \
    sky130_fd_pr__nfet_01v8_lvt sky130_fd_pr__pfet_01v8_lvt sky130_fd_pr__pfet_01v8_hvt \
    sky130_fd_pr__pnp_05v5_W0p68L0p68 sky130_fd_pr__pnp_05v5_W3p40L3p40 \
    sky130_fd_pr__res_high_po sky130_fd_pr__res_xhigh_po sky130_fd_pr__res_generic_po \
    sky130_fd_pr__cap_mim_m3_1 sky130_fd_pr__cap_mim_m3_2 \
    --require-subcircuit cfia vdd vss vinp vinn vref vfb vout en || exit 0
python3 /app/analog_arena_tests/check_circuit.py /app/circuit.spi || exit 0
python3 /app/analog_arena_tests/verify.py
python3 /app/analog_arena_tests/signoff_ngspice.py
