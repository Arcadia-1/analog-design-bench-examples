"""Harbor result files for the verifier."""

from __future__ import annotations

import json
from pathlib import Path

GATED_SUFFIX = "[gated: core functional check failed]"


def build_rubric_outputs(
    specs: list[dict],
    *,
    core_functional_ok: bool,
    signoff_ok: bool,
) -> tuple[dict, dict, dict]:
    weights_sum = round(sum(float(item["weight"]) for item in specs), 6)
    if abs(weights_sum - 100.0) >= 1e-6:
        raise ValueError(f"Rubric weights must sum to 100.0, got {weights_sum}")
    if any(float(item["weight"]) <= 0.0 for item in specs):
        raise ValueError("Every rubric check must have strictly positive weight")

    rubric_checks = []
    ctrf_tests = []
    for item in specs:
        cid = str(item["id"])
        group = str(item["group"])
        weight = float(item["weight"])
        core_gated = bool(item["core_gated"])
        raw_ok = bool(item["raw_passed"])
        detail = str(item.get("detail", ""))

        if core_gated and not core_functional_ok:
            eff_ok = False
            if GATED_SUFFIX not in detail:
                detail = f"{detail} {GATED_SUFFIX}" if detail else GATED_SUFFIX
        else:
            eff_ok = raw_ok

        earned = round(weight, 6) if (eff_ok and signoff_ok) else 0.0
        rubric_checks.append({
            "id": cid,
            "group": group,
            "weight": round(weight, 6),
            "core_gated": core_gated,
            "raw_passed": raw_ok,
            "passed": eff_ok,
            "earned_points": earned,
            "detail": detail,
        })
        ctrf_tests.append({
            "name": cid,
            "status": "passed" if eff_ok else "failed",
            "message": detail,
        })

    total = len(rubric_checks)
    passed = sum(1 for c in rubric_checks if c["passed"])
    all_passed = total > 0 and passed == total and bool(core_functional_ok) and bool(signoff_ok)

    if not signoff_ok:
        score_100 = 0.0
        partial = 0.0
        reward = 0
    elif all_passed:
        score_100 = 100.0
        partial = 1.0
        reward = 1
    else:
        raw_score = round(sum(c["earned_points"] for c in rubric_checks), 2)
        score_100 = min(99.99, max(0.0, raw_score))
        partial = round(score_100 / 100.0, 4)
        reward = 0

    reward_doc = {
        "reward": reward,
        "tests_total": total,
        "tests_passed": passed,
        "partial": partial,
        "score_100": score_100,
    }
    ctrf_doc = {
        "results": {
            "summary": {"tests": total, "passed": passed, "failed": total - passed},
            "tests": ctrf_tests,
        }
    }
    rubric_doc = {
        "schema_version": "1.0",
        "reward": reward,
        "score_100": score_100,
        "partial": partial,
        "core_functional_ok": bool(core_functional_ok),
        "signoff_ok": bool(signoff_ok),
        "tests_total": total,
        "tests_passed": passed,
        "weights_sum": 100.0,
        "checks": rubric_checks,
    }
    return reward_doc, ctrf_doc, rubric_doc


def write_rubric_results(
    specs: list[dict],
    *,
    core_functional_ok: bool,
    signoff_ok: bool,
    output: Path = Path("/logs/verifier"),
    power_metrics: dict | None = None,
) -> tuple[dict, dict, dict]:
    reward_doc, ctrf_doc, rubric_doc = build_rubric_outputs(
        specs,
        core_functional_ok=core_functional_ok,
        signoff_ok=signoff_ok,
    )
    output.mkdir(parents=True, exist_ok=True)
    (output / "reward.json").write_text(json.dumps(reward_doc) + "\n")
    (output / "new-ctrf.json").write_text(json.dumps(ctrf_doc, indent=2) + "\n")
    (output / "rubric.json").write_text(json.dumps(rubric_doc, indent=2) + "\n")
    if power_metrics is not None:
        (output / "power_metrics.json").write_text(
            json.dumps(power_metrics, indent=2, allow_nan=False) + "\n"
        )
    for test in ctrf_doc["results"]["tests"]:
        print(f"{test['status'].upper()} {test['name']}: {test['message']}")
    return reward_doc, ctrf_doc, rubric_doc


def write_results(checks: list[tuple[str, bool, str]], output: Path = Path("/logs/verifier")) -> None:
    """Keep both score fields binary. Report individual measurements in the test log."""
    passed = sum(bool(ok) for _, ok, _ in checks)
    reward = float(bool(checks) and passed == len(checks))
    tests = [
        {"name": name, "status": "passed" if ok else "failed", "message": message}
        for name, ok, message in checks
    ]
    output.mkdir(parents=True, exist_ok=True)
    (output / "reward.json").write_text(json.dumps({
        "reward": reward, "tests_total": len(checks), "tests_passed": passed, "partial": reward,
    }) + "\n")
    (output / "new-ctrf.json").write_text(json.dumps({
        "results": {
            "summary": {"tests": len(checks), "passed": passed, "failed": len(checks) - passed},
            "tests": tests,
        }
    }, indent=2) + "\n")
    for test in tests:
        print(f"{test['status'].upper()} {test['name']}: {test['message']}")
