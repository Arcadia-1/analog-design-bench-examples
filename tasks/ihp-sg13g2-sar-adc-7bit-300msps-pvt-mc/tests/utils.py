"""Harbor result files and unified 0-100 rubric writer for the verifier."""

from __future__ import annotations

import json
from pathlib import Path

GATED_SUFFIX = " [gated: core functional check failed]"


def build_rubric(
    specs: list[dict],
    *,
    core_functional_ok: bool,
    signoff_ok: bool,
) -> dict:
    """Build anti-cheat core-function-gated 0-100 partial scoring rubric."""
    weights_sum = round(sum(float(s["weight"]) for s in specs), 6)
    if abs(weights_sum - 100.0) >= 1e-6:
        raise ValueError(f"rubric weights must sum to 100.0, got {weights_sum}")

    core_ok = bool(core_functional_ok)
    so_ok = bool(signoff_ok)
    checks_out: list[dict] = []
    for s in specs:
        weight = float(s["weight"])
        if weight <= 0.0:
            raise ValueError(f"non-positive rubric weight for {s['id']}: {weight}")
        core_gated = bool(s["core_gated"])
        raw_passed = bool(s["raw_passed"])
        detail = str(s["detail"])

        if (not core_ok) and core_gated:
            passed = False
            earned = 0.0
            if GATED_SUFFIX not in detail:
                detail = f"{detail}{GATED_SUFFIX}" if detail else GATED_SUFFIX.strip()
        else:
            passed = raw_passed
            earned = weight if (passed and core_ok and so_ok) else 0.0

        checks_out.append(
            {
                "id": str(s["id"]),
                "group": str(s["group"]),
                "weight": weight,
                "core_gated": core_gated,
                "raw_passed": raw_passed,
                "passed": passed,
                "earned_points": round(earned, 4),
                "detail": detail,
            }
        )

    tests_total = len(checks_out)
    tests_passed = sum(1 for c in checks_out if c["passed"])
    all_passed = tests_total > 0 and tests_passed == tests_total and core_ok and so_ok

    if not core_ok or not so_ok:
        score_100 = 0.0
        partial = 0.0
        reward = 0
    elif all_passed:
        score_100 = 100.0
        partial = 1.0
        reward = 1
    else:
        score_100 = min(99.99, round(sum(c["earned_points"] for c in checks_out), 2))
        partial = round(score_100 / 100.0, 4)
        reward = 0

    return {
        "schema_version": "1.0",
        "reward": reward,
        "score_100": score_100,
        "partial": partial,
        "core_functional_ok": core_ok,
        "signoff_ok": so_ok,
        "tests_total": tests_total,
        "tests_passed": tests_passed,
        "weights_sum": round(weights_sum, 4),
        "checks": checks_out,
    }


def write_rubric_results(
    rubric: dict,
    output: Path = Path("/logs/verifier"),
) -> None:
    """Write reward.json, new-ctrf.json, and rubric.json, and print each check."""
    tests = [
        {
            "name": c["id"],
            "status": "passed" if c["passed"] else "failed",
            "message": c["detail"],
        }
        for c in rubric["checks"]
    ]
    tests_total = rubric["tests_total"]
    tests_passed = rubric["tests_passed"]
    output.mkdir(parents=True, exist_ok=True)
    (output / "reward.json").write_text(
        json.dumps(
            {
                "reward": rubric["reward"],
                "tests_total": tests_total,
                "tests_passed": tests_passed,
                "partial": rubric["partial"],
                "score_100": rubric["score_100"],
            }
        )
        + "\n"
    )
    (output / "new-ctrf.json").write_text(
        json.dumps(
            {
                "results": {
                    "summary": {
                        "tests": tests_total,
                        "passed": tests_passed,
                        "failed": tests_total - tests_passed,
                    },
                    "tests": tests,
                }
            },
            indent=2,
        )
        + "\n"
    )
    (output / "rubric.json").write_text(json.dumps(rubric, indent=2) + "\n")
    for test in tests:
        print(f"{test['status'].upper()} {test['name']}: {test['message']}")


def write_results(
    checks: list[tuple[str, bool, str]],
    integrity: list[tuple[str, bool, str]],
    output: Path = Path("/logs/verifier"),
) -> None:
    """Legacy fallback writer (kept for backwards compatibility)."""
    every = list(integrity) + list(checks)
    passed = sum(1 for _, ok, _ in every if ok)
    reward = 1 if passed == len(every) and len(every) > 0 else 0
    tests = [
        {"name": name, "status": "passed" if ok else "failed", "message": message}
        for name, ok, message in every
    ]
    output.mkdir(parents=True, exist_ok=True)
    (output / "reward.json").write_text(
        json.dumps(
            {
                "reward": reward,
                "tests_total": len(every),
                "tests_passed": passed,
                "partial": float(reward),
                "score_100": 100.0 if reward else 0.0,
            }
        )
        + "\n"
    )
    (output / "new-ctrf.json").write_text(
        json.dumps(
            {
                "results": {
                    "summary": {
                        "tests": len(every),
                        "passed": passed,
                        "failed": len(every) - passed,
                    },
                    "tests": tests,
                }
            },
            indent=2,
        )
        + "\n"
    )
    for test in tests:
        print(f"{test['status'].upper()} {test['name']}: {test['message']}")
