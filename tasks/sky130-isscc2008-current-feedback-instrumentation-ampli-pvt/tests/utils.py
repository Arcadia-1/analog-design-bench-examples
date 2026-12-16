"""Shared SPICE signoff execution, cgroup CPU detection, NaN-safe math, and Harbor result-writing helpers."""

from __future__ import annotations

import json
import math
import os
import subprocess
from pathlib import Path

import signoff_ngspice


def is_finite_num(val: object) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def nan_min(vals: list[float]) -> float:
    if not vals:
        return float("nan")
    out = float("inf")
    for v in vals:
        if not is_finite_num(v):
            return float("nan")
        if v < out:
            out = float(v)
    return out


def nan_max(vals: list[float]) -> float:
    if not vals:
        return float("nan")
    out = float("-inf")
    for v in vals:
        if not is_finite_num(v):
            return float("nan")
        if v > out:
            out = float(v)
    return out


def cgroup_cpu_cap(default_max: int = 4) -> int:
    """Detect available CPUs respecting cgroup v2 and v1 quotas, capped at default_max."""
    avail = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    cap = avail
    try:
        parts = Path("/sys/fs/cgroup/cpu.max").read_text().strip().split()
        if len(parts) == 2 and parts[0] != "max":
            quota, period = float(parts[0]), float(parts[1])
            if quota > 0 and period > 0:
                cap = min(cap, max(1, int(math.floor(quota / period + 1e-9))))
    except (OSError, ValueError):
        pass
    for cg_dir in ("/sys/fs/cgroup/cpu", "/sys/fs/cgroup/cpu,cpuacct"):
        try:
            q_txt = Path(f"{cg_dir}/cpu.cfs_quota_us").read_text().strip()
            p_txt = Path(f"{cg_dir}/cpu.cfs_period_us").read_text().strip()
            quota, period = float(q_txt), float(p_txt)
            if quota > 0 and period > 0:
                cap = min(cap, max(1, int(math.floor(quota / period + 1e-9))))
                break
        except (OSError, ValueError):
            pass
    env_w = os.environ.get("VERIFIER_WORKERS")
    if env_w:
        try:
            cap = min(cap, max(1, int(env_w)))
        except ValueError:
            pass
    return max(1, min(default_max, cap))


def run_spice_raw(
    deck: Path,
    work: str,
    replacements: dict[str, object] | None = None,
    timeout: int = 240,
) -> tuple[int, str]:
    """Render a template deck and execute ngspice under Sky130 signoff rules."""
    source = deck.read_text()
    for old, new in (replacements or {}).items():
        source = source.replace(old, str(new))
    run_deck = Path(work) / deck.name
    run_deck.write_text(source)
    result = signoff_ngspice.run(
        ["ngspice", "-b", str(run_deck)],
        cwd=work,
        timeout=timeout,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    return result.returncode, result.stdout or ""


def write_results(
    checks: list[tuple[str, bool, str]],
    output: Path = Path("/logs/verifier"),
) -> None:
    """Write flat numeric reward.json, reward.txt, detailed checks.json, and Harbor new-ctrf.json."""
    rules_file = signoff_ngspice.RULES_FILE
    rule_lines = [l for l in (rules_file.read_text().splitlines() if rules_file.exists() else []) if l.strip()]
    signoff_failed = bool(signoff_ngspice.VIOLATIONS or rule_lines)

    passed = sum(bool(ok) for _, ok, _ in checks)
    total = len(checks)
    partial = round(passed / total, 12) if total > 0 else 0.0
    reward = 1 if (total > 0 and passed == total and not signoff_failed) else 0
    if signoff_failed:
        partial = 0.0

    tests = [
        {"name": name, "status": "passed" if ok else "failed", "message": message}
        for name, ok, message in checks
    ]
    output.mkdir(parents=True, exist_ok=True)
    (output / "reward.json").write_text(
        json.dumps(
            {
                "reward": reward,
                "tests_total": total,
                "tests_passed": passed,
                "partial": partial,
            }
        )
        + "\n"
    )
    (output / "reward.txt").write_text(f"{float(reward):.1f}\n")
    (output / "checks.json").write_text(
        json.dumps(
            {
                "reward": reward,
                "tests_total": total,
                "tests_passed": passed,
                "partial": partial,
                "checks": tests,
            },
            indent=2,
        )
        + "\n"
    )
    (output / "new-ctrf.json").write_text(
        json.dumps(
            {
                "results": {
                    "summary": {"tests": total, "passed": passed, "failed": total - passed},
                    "tests": tests,
                }
            },
            indent=2,
        )
        + "\n"
    )
    for test in tests:
        print(f"{test['status'].upper()} {test['name']}: {test['message']}")
