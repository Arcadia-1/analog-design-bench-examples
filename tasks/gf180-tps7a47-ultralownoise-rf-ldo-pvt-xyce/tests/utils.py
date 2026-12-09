"""Harbor result files for the verifier."""

from __future__ import annotations

import json
from pathlib import Path


def write_results(
    checks: list[tuple[str, bool, str]],
    integrity: list[tuple[str, bool, str]],
    output: Path = Path("/logs/verifier"),
) -> float:
    """Write reward.json and new-ctrf.json, and print each check.

    `integrity` holds the gate and integrity checks, `checks` the performance checks. The reward is 1 when every one
    of them passes and 0 otherwise. Both lists are always reported, so tests_total is constant.
    """
    every = list(integrity) + list(checks)
    reward = 1.0 if every and all(ok for _, ok, _ in every) else 0.0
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
                "tests_passed": sum(bool(ok) for _, ok, _ in every),
                "partial": reward,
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
                        "passed": sum(bool(ok) for _, ok, _ in every),
                        "failed": sum(not ok for _, ok, _ in every),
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
    return reward
