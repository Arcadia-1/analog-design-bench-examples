"""Fine-grained atomic grading (30 checks), core-gated 0-100 rubric score, and strict binary reward.

No cell names enter the scoring rules.
"""

import json
import math
import os
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bench

DEADLINE_S = 3220
OUTPUT = Path(os.environ.get("VERIFIER_LOG_DIR", "/logs/verifier"))

CORNERS = [
    ("tt", 5, 3.3, 27),
    ("ss", 4.5, 1.8, 85),
    ("ff", 5.5, 5, -20),
    ("ss", 4.5, 5, 85),
    ("ff", 5.5, 1.8, -20),
]


def cases(i):
    z = CORNERS[i]
    v = z[1]
    pattern = (0, 1, 3, 2, 0, 2, 3, 1, 0, 1, 2, 0, 2, 0)
    yield ("bus", *z, 60, 55, (0, 1, 3, 2, 0, 2, 3, 1, 0), 2000)
    yield ("bus", *z, 45, 80, pattern, 200)
    yield ("bus", *z, 60, 120, tuple(reversed(pattern)), 200)
    for mode in ["peer", "vcc_off", "vio_off", "wake", "hyst"]:
        for cm in [1.25, v / 2, v - 1.25] if mode == "peer" else [v / 2]:
            for rate in [1800, 4200] if mode == "hyst" else [500]:
                yield (mode, *z, cm, rate)
    for f in ("diff", "low", "high"):
        yield ("fault", *z, f)
    for order in (0, 1):
        yield ("restart", *z, order)


CIRCUIT = Path("/app/circuit.spi")
WORKERS = 3
CASES = [(f"{x[0]}_{i}_{j}", x) for i in range(len(CORNERS)) for j, x in enumerate(cases(i))]
# Measure both speeds before early exit so a local TXD echo fails arbitration directly.
FIRST = (0, 1, 3, 6, 8, 9, 12)
# Pair receiver hysteresis and two-node traffic on the same first die.
MC_SEEDS = range(12)
FAST_BUS = next(case for _, case in CASES if case[0] == "bus" and case[-1] == 200)
GROUPS = [
    [CASES[i] for i in FIRST],
    [z for i, z in enumerate(CASES) if i not in FIRST],
    [(f"offset_{j}", ("hyst", *CORNERS[0], 2.5, 2100, j)) for j in MC_SEEDS]
    + [(f"traffic_mm_{j}", (*FAST_BUS, j)) for j in MC_SEEDS],
]


def score_rubric(failures: dict[str, str], *, complete: bool = True) -> dict:
    """Compute strict binary reward and core-gated 0-100 weighted rubric score.

    Passive / free-on-empty checks in ``bench.CORE_GATED_CHECKS`` earn 0.0 points
    unless every check in ``bench.CORE_GATE_CHECKS`` passed, guaranteeing that an
    empty/starter submission scores 0.0. Strict ``reward == 1`` requires every
    atomic check to pass across a complete suite.
    """
    effective_failures = dict(failures)
    if not complete:
        for cid in bench.CHECKS:
            effective_failures.setdefault(
                cid, "Incomplete suite after early core-gate exit"
            )
    core_gate_passed = all(
        cid not in effective_failures for cid in bench.CORE_GATE_CHECKS
    )
    items = []
    total_points = 0.0
    tests_passed = 0
    for cid, weight, is_gated in bench.RUBRIC_SPEC:
        passed = cid not in effective_failures
        if passed:
            tests_passed += 1
        if passed and (not is_gated or core_gate_passed):
            earned = float(weight)
            detail = "All scheduled measurements passed"
        elif passed and is_gated and not core_gate_passed:
            earned = 0.0
            detail = "Passed raw check, but core TX/RX gate failed (0.0 pts)"
        else:
            earned = 0.0
            detail = effective_failures[cid]
        total_points += earned
        items.append(
            {
                "id": cid,
                "weight": float(weight),
                "passed": passed,
                "core_gated": bool(is_gated),
                "earned_points": round(earned, 2),
                "detail": detail,
            }
        )
    tests_total = len(bench.CHECKS)
    score_100 = round(total_points, 2)
    partial = round(score_100 / 100.0, 4)
    reward = int(complete and tests_passed == tests_total)
    return {
        "reward": reward,
        "tests_total": tests_total,
        "tests_passed": tests_passed,
        "partial": partial,
        "score_100": score_100,
        "core_gate_passed": core_gate_passed,
        "core_gate_checks": list(bench.CORE_GATE_CHECKS),
        "items": items,
    }


def _finite_float(val):
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
        return float(val)
    return None


def build_power_metrics(
    reports: list[dict],
    failures: dict[str, str],
    *,
    suite_complete: bool = True,
    execution_error: str | None = None,
) -> dict:
    """Build schema v1.0 power_metrics.json with unrounded active node power."""
    lim_mw = float(bench.NODE_POWER_MAX_MW)
    non_power = (not suite_complete) or (execution_error is not None) or (not reports)
    best_mw = None
    worst_case = None
    for rep in reports:
        rname = str(rep.get("name") or "")
        if rep.get("error"):
            non_power = True
        rows = rep.get("measurements") or []
        if not rows:
            non_power = True
            continue
        is_fault = rname.startswith("fault_")
        for idx, row in enumerate(rows):
            val = _finite_float(row.get("power_mw") if isinstance(row, dict) else None)
            if val is None or val < 0.0:
                non_power = True
                continue
            if is_fault:
                continue
            if best_mw is None or val > best_mw:
                best_mw = val
                worst_case = f"{rname}[{idx}]" if len(rows) > 1 else rname
    if best_mw is None:
        non_power = True
    passed = ("active_node_power" not in failures) and (not non_power) and (best_mw is not None) and (best_mw <= lim_mw)
    return {
        "schema_version": "1.0",
        "primary_power_value": best_mw,
        "primary_power_unit": "mW",
        "checks": [
            {
                "check": "active_node_power",
                "subcheck": "pvt_mc",
                "measured": best_mw,
                "limit": lim_mw,
                "mode": "lower_ratio",
                "ceiling": None,
                "unit": "mW",
                "passed": bool(passed),
                "worst_case": worst_case,
                "non_power_failure": bool(non_power),
            }
        ],
    }


def main():
    start = time.monotonic()
    reports = []
    failures = {}
    direct_failures = {}
    execution_error = None

    def run(item):
        if time.monotonic() - start > DEADLINE_S:
            raise TimeoutError("Time budget depleted")
        label, case = item
        try:
            result = bench.grade(CIRCUIT, case)
        except (bench.so.RunError, ValueError) as exc:
            err = f"{type(exc).__name__}: {str(exc)[:400]}"
            result = {
                "checks": {
                    cid: err for cid in bench.expected_checks_for_case(case)
                },
                "measurements": [],
                "error": err,
            }
        if not result or not result["checks"]:
            raise ValueError(f"Empty measurement for {label}")
        json.dumps(result, allow_nan=False)
        return label, result

    try:
        # Fail cheaply on a fundamentally broken/empty DUT that fails core TX/RX at TT,
        # while allowing near-miss functional designs to complete all PVT and MC corners.
        for group_idx, items in enumerate(GROUPS):
            with ThreadPoolExecutor(max_workers=WORKERS) as pool:
                for name, result in pool.map(run, items):
                    reports.append(dict(name=name, **result))
                    for key, detail in result["checks"].items():
                        if key not in bench.CHECKS:
                            raise ValueError(f"Unknown check {key}")
                        if detail:
                            direct_failures.setdefault(key, f"{name} {detail}")
                            failures.setdefault(key, f"{name} {detail}")
                    print(name, json.dumps(result, allow_nan=False), flush=True)
            if group_idx == 0 and any(
                cid in failures for cid in bench.CORE_GATE_CHECKS
            ):
                break
        complete = len(reports) == sum(map(len, GROUPS))
        seen = {k for r in reports for k in r["checks"]}
        for key in bench.CHECKS:
            if key not in seen or not complete:
                failures.setdefault(
                    key, "Incomplete suite after early core-gate exit"
                )
        suite_complete = complete and seen == set(bench.CHECKS)
    except Exception as exc:  # noqa: BLE001 - any broken simulation must fail closed
        traceback.print_exc()
        execution_error = f"{type(exc).__name__} {str(exc)[:800]}"
        suite_complete = False
        for key in bench.CHECKS:
            failures.setdefault(key, execution_error)
    elapsed = time.monotonic() - start
    rubric = score_rubric(failures, complete=suite_complete)
    reward = rubric["reward"]
    passed = rubric["tests_passed"]
    tests = [
        {
            "name": item["id"],
            "status": "passed" if item["passed"] else "failed",
            "message": item["detail"],
            "extra": {
                "weight": item["weight"],
                "core_gated": item["core_gated"],
                "earned_points": item["earned_points"],
            },
        }
        for item in rubric["items"]
    ]
    summary = {"tests": len(tests), "passed": passed, "failed": len(tests) - passed}
    power_metrics = build_power_metrics(
        reports,
        failures,
        suite_complete=suite_complete,
        execution_error=execution_error,
    )
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for name, result in [
        ("report", {
            "wall_seconds": elapsed,
            "runs": reports,
            "fixtures_scheduled": sum(map(len, GROUPS)),
            "direct_failures": direct_failures,
            "execution_error": execution_error,
            "failures": failures,
            "core_gate_passed": rubric["core_gate_passed"],
            "score_100": rubric["score_100"],
        }),
        ("rubric", rubric),
        ("new-ctrf", {"results": {"summary": summary, "tests": tests}}),
        ("power_metrics", power_metrics),
        (
            "reward",
            {
                "reward": reward,
                "tests_total": rubric["tests_total"],
                "tests_passed": passed,
                "partial": rubric["partial"],
                "score_100": rubric["score_100"],
            },
        ),
    ]:
        (OUTPUT / (name + ".json")).write_text(
            json.dumps(result, indent=2, allow_nan=False) + "\n"
        )
    (OUTPUT / "reward.txt").write_text(str(reward) + "\n")
    print(
        f"Reward {reward}, score {rubric['score_100']:.2f}/100 "
        f"({passed}/{rubric['tests_total']}), elapsed {elapsed:.1f} s",
        flush=True,
    )


if __name__ == "__main__":
    main()
