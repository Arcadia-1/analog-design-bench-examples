"""Result files of the verifier."""

import json
from pathlib import Path

import ihp_signoff


def write_results(checks, output=Path("/logs/verifier"), zero=None):
    """Write strictly flat-numeric reward.json and detailed new-ctrf.json.
    Reward is 1 only when every check passes with zero signoff violations and no reward gate failure."""
    passed = sum(ok for _, ok, _ in checks)
    reward = 1 if (checks and passed == len(checks) and not ihp_signoff.VIOLATIONS and not zero) else 0
    tests = [{"name": name, "status": "passed" if ok else "failed", "message": message} for name, ok, message in checks]
    output.mkdir(parents=True, exist_ok=True)
    (output / "reward.json").write_text(json.dumps({
        "reward": reward, "tests_total": len(checks), "tests_passed": passed,
        **{f"check_{name}": int(bool(ok)) for name, ok, _ in checks},
    }) + "\n")
    (output / "new-ctrf.json").write_text(json.dumps({
        "results": {
            "summary": {"tests": len(checks), "passed": passed, "failed": len(checks) - passed},
            "tests": tests,
        }
    }, indent=2) + "\n")
    for test in tests:
        print(f"{test['status'].upper()} {test['name']}: {test['message']}")
    if ihp_signoff.VIOLATIONS:
        _, _, msg = ihp_signoff.rule_check()
        print(f"SIGNOFF_VIOLATION: {msg}")
    if zero:
        print(f"REWARD_GATE: {zero}")
