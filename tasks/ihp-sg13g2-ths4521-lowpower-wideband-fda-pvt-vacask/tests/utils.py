"""Task-agnostic verifier utilities (CPU discovery and Harbor result writing)."""
import json
import os


def available_cpus():
    """CPUs this process may use: cgroup quota (v2 cpu.max or v1 cfs quota) and affinity mask, capped at 4."""
    count = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    quota = None
    try:
        text = open("/sys/fs/cgroup/cpu.max").read().split()
        if text[0] != "max":
            quota = int(text[0]) / int(text[1])
    except (OSError, ValueError, IndexError):
        try:
            q = int(open("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read())
            p = int(open("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read())
            if q > 0 and p > 0:
                quota = q / p
        except (OSError, ValueError):
            pass
    if quota:
        count = min(count, max(1, int(quota + 0.999)))
    env_jobs = os.environ.get("VERIFIER_JOBS")
    if env_jobs:
        try:
            count = min(count, max(1, int(env_jobs)))
        except ValueError:
            pass
    return max(1, min(4, count))


def signoff_test(report):
    """An incomplete analysis cannot certify safe operation."""
    reasons = list(report["violations"][:3])
    failed = report["failed_runs"]
    if failed:
        label, error = next(iter(failed.items()))
        detail = str(error or "missing results").splitlines()[0]
        reasons.append(f"incomplete: {len(failed)} failed runs, first {label}: {detail}")
    return {"name": "signoff_rules", "status": "failed" if reasons else "passed",
            "message": " | ".join(reasons)}


def write_results(log_dir, checks, reward, report, extra_tests=None, *, rubric=None, power_metrics=None):
    """Write Harbor reward.json, new-ctrf.json, rubric.json, power_metrics.json, report.json and signoff.json."""
    os.makedirs(log_dir, exist_ok=True)
    if power_metrics is not None:
        with open(os.path.join(log_dir, "power_metrics.json"), "w") as handle:
            json.dump(power_metrics, handle, indent=2, allow_nan=False)
            handle.write("\n")
    if rubric is not None:
        r_reward = rubric["reward"]
        passed = rubric["tests_passed"]
        total = rubric["tests_total"]
        with open(os.path.join(log_dir, "report.json"), "w") as handle:
            json.dump(report, handle, indent=1, default=str)
        with open(os.path.join(log_dir, "rubric.json"), "w") as handle:
            json.dump(rubric, handle, indent=2)
        with open(os.path.join(log_dir, "reward.json"), "w") as handle:
            json.dump({
                "reward": r_reward,
                "tests_total": total,
                "tests_passed": passed,
                "partial": rubric["partial"],
                "score_100": rubric["score_100"],
            }, handle)
        tests = [
            {"name": c["id"], "status": "passed" if c["passed"] else "failed", "message": c["detail"]}
            for c in rubric["checks"]
        ]
        with open(os.path.join(log_dir, "new-ctrf.json"), "w") as handle:
            json.dump({"results": {"summary": {"tests": total, "passed": passed, "failed": total - passed},
                                   "tests": tests}}, handle, indent=2)
        with open(os.path.join(log_dir, "signoff.json"), "w") as handle:
            json.dump({k: report.get(k) for k in ("checks", "metrics", "failed_runs", "violations", "total_seconds")},
                      handle, indent=1, default=str)
        return

    passed = sum(1 for ok, _ in checks.values() if ok)
    total = len(checks)
    with open(os.path.join(log_dir, "report.json"), "w") as handle:
        json.dump(report, handle, indent=1, default=str)
    with open(os.path.join(log_dir, "reward.json"), "w") as handle:
        json.dump({"reward": reward, "tests_total": total, "tests_passed": passed,
                   "partial": float(reward)}, handle)
    tests = [{"name": name, "status": "passed" if ok else "failed", "message": "; ".join(msgs[:3])}
             for name, (ok, msgs) in checks.items()]
    if extra_tests:
        tests += extra_tests
    ctrf_passed = sum(test["status"] == "passed" for test in tests)
    with open(os.path.join(log_dir, "new-ctrf.json"), "w") as handle:
        json.dump({"results": {"summary": {"tests": len(tests), "passed": ctrf_passed,
                                           "failed": len(tests) - ctrf_passed},
                               "tests": tests}}, handle, indent=2)
    with open(os.path.join(log_dir, "signoff.json"), "w") as handle:
        json.dump({k: report.get(k) for k in ("checks", "metrics", "failed_runs", "violations", "total_seconds")},
                  handle, indent=1, default=str)
