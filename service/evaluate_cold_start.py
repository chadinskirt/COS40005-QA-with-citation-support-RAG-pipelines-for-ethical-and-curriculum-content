from __future__ import annotations

import json
import math
import random
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

import networkx as nx

from service.recommender import (
    CANONICAL_MAJORS,
    CS_CORE_CODES,
    MAJOR_UNIT_CODES,
    generate_candidates,
    rank_candidates,
)
from service.rf_recommender import (
    SWINBURNE_UNIT_CATALOG,
    build_offline_curriculum_graph,
    parse_unit_level,
    score_candidates,
    train_rf_model,
)

DEFAULT_BENCHMARK_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "cold_start_benchmark.json"
)


def _get_offline_eligible_pool(
    major_id: str,
    passed_units: List[str],
    failed_units: List[str],
) -> tuple[List[Dict[str, Any]], Set[str]]:
    G, catalog, major_curriculum = build_offline_curriculum_graph(major_id)
    major_specific = MAJOR_UNIT_CODES.get(major_id, set())
    completed = {u.strip().upper() for u in passed_units if u.strip()}
    failed = {u.strip().upper() for u in failed_units if u.strip()} - completed
    remaining = (major_curriculum | failed) - completed
    eligible_codes = generate_candidates(G, remaining, completed)

    pool: List[Dict[str, Any]] = []
    for code in eligible_codes:
        if code in failed:
            cat = "retake"
        elif code in CS_CORE_CODES:
            cat = "core"
        elif code in major_specific:
            cat = "major"
        else:
            cat = "elective"
        unlocks = sorted(nx.descendants(G, code) & remaining)
        prereqs_met = sorted(p for p in G.predecessors(code) if p in completed)
        pool.append(
            {
                "unit_code": code,
                "unit_name": catalog[code]["name"],
                "credit_points": catalog[code]["credit_points"],
                "category": cat,
                "unlocks_count": len(unlocks),
                "unlocks_units": unlocks,
                "prerequisites_met": prereqs_met,
                "description": catalog[code]["text"],
            }
        )
    return pool, set(catalog.keys())


def _oracle_relevant_units(
    major_id: str,
    pool: List[Dict[str, Any]],
    passed_units: List[str],
    top_k: int = 3,
) -> List[str]:
    """Ground-truth relevant next-semester units for benchmark labeling."""
    major_specific = MAJOR_UNIT_CODES.get(major_id, set())
    completed_count = len(passed_units)
    expected_level = 1000 if completed_count < 4 else (2000 if completed_count < 8 else 3000)

    def _key(c: Dict[str, Any]):
        cat_rank = {"retake": 0, "core": 1, "major": 2, "elective": 3}.get(c["category"], 4)
        is_major_aligned = 0 if (c["unit_code"] in major_specific or c["category"] in {"retake", "core"}) else 1
        level_diff = abs(parse_unit_level(c["unit_code"]) - expected_level)
        return (cat_rank, -c["unlocks_count"], is_major_aligned, level_diff, c["unit_code"])

    ordered = sorted(pool, key=_key)
    return [c["unit_code"] for c in ordered[:top_k]]


def generate_cold_start_benchmark(
    output_path: Optional[str | Path] = None,
    save: bool = True,
) -> Dict[str, Any]:
    """Generates a reproducible 3-regime cold-start evaluation benchmark."""
    cases: List[Dict[str, Any]] = []

    # Regime 1: Zero-History Students (0 passed units, gpa=None) across all 5 majors
    for m in CANONICAL_MAJORS:
        major_id = m["id"]
        pool, _ = _get_offline_eligible_pool(major_id, passed_units=[], failed_units=[])
        relevant = _oracle_relevant_units(major_id, pool, passed_units=[], top_k=3)
        cases.append(
            {
                "case_id": f"zero_{major_id}",
                "regime": "zero_history",
                "major": major_id,
                "gpa": None,
                "passed_units": [],
                "failed_units": [],
                "past_performance": [],
                "relevant_units": relevant,
                "holdout_unit": None,
            }
        )

    # Regime 2: Sparse-History Students (1-2 passed units) with varied grade profiles (HD vs P/N)
    sparse_specs = [
        ("artificial-intelligence", ["COS10009"], [], 3.8, [{"unit_code": "COS10009", "status": "passed", "grade": "HD"}]),
        ("artificial-intelligence", ["COS10009"], ["COS20007"], 1.0, [{"unit_code": "COS10009", "status": "passed", "grade": "P"}, {"unit_code": "COS20007", "status": "retake", "grade": "N"}]),
        ("data-science", ["COS10009", "STA10003"], [], 3.5, [{"unit_code": "COS10009", "status": "passed", "grade": "HD"}, {"unit_code": "STA10003", "status": "passed", "grade": "D"}]),
        ("data-science", ["COS10022"], ["COS10009"], 1.0, [{"unit_code": "COS10022", "status": "passed", "grade": "P"}, {"unit_code": "COS10009", "status": "retake", "grade": "N"}]),
        ("software-development", ["COS10009", "COS10026"], [], 3.5, [{"unit_code": "COS10009", "status": "passed", "grade": "HD"}, {"unit_code": "COS10026", "status": "passed", "grade": "D"}]),
        ("software-development", ["COS10009"], ["COS10026"], 1.0, [{"unit_code": "COS10009", "status": "passed", "grade": "P"}, {"unit_code": "COS10026", "status": "retake", "grade": "N"}]),
        ("internet-of-things", ["TNE10006", "COS10009"], [], 4.0, [{"unit_code": "TNE10006", "status": "passed", "grade": "HD"}, {"unit_code": "COS10009", "status": "passed", "grade": "HD"}]),
        ("internet-of-things", ["TNE10006"], [], 1.2, [{"unit_code": "TNE10006", "status": "passed", "grade": "P"}]),
        ("cyber-security", ["TNE10006", "COS10009"], [], 4.0, [{"unit_code": "TNE10006", "status": "passed", "grade": "HD"}, {"unit_code": "COS10009", "status": "passed", "grade": "HD"}]),
        ("cyber-security", ["TNE10006"], ["COS10004"], 1.0, [{"unit_code": "TNE10006", "status": "passed", "grade": "P"}, {"unit_code": "COS10004", "status": "retake", "grade": "N"}]),
    ]
    for idx, (major_id, passed, failed, gpa, perf) in enumerate(sparse_specs, start=1):
        pool, _ = _get_offline_eligible_pool(major_id, passed_units=passed, failed_units=failed)
        relevant = _oracle_relevant_units(major_id, pool, passed_units=passed, top_k=3)
        cases.append(
            {
                "case_id": f"sparse_{idx}_{major_id}",
                "regime": "sparse_history",
                "major": major_id,
                "gpa": gpa,
                "passed_units": passed,
                "failed_units": failed,
                "past_performance": perf,
                "relevant_units": relevant,
                "holdout_unit": None,
            }
        )

    # Regime 3: Unseen Unit Generalization (Leave-One-Unit-Out)
    louo_specs = [
        ("artificial-intelligence", ["COS10009"], [], 3.5, "COS20007"),
        ("software-development", ["COS10009"], [], 3.3, "COS20019"),
        ("internet-of-things", ["TNE10006", "COS10009"], [], 3.4, "TNE30009"),
        ("data-science", ["COS10009", "COS20007", "STA10003"], [], 3.7, "COS30082"),
        ("artificial-intelligence", ["COS10009", "COS20007"], [], 3.6, "COS30019"),
    ]
    for idx, (major_id, passed, failed, gpa, holdout) in enumerate(louo_specs, start=1):
        pool, _ = _get_offline_eligible_pool(major_id, passed_units=passed, failed_units=failed)
        relevant = _oracle_relevant_units(major_id, pool, passed_units=passed, top_k=3)
        cases.append(
            {
                "case_id": f"louo_{idx}_{holdout}",
                "regime": "leave_one_unit_out",
                "major": major_id,
                "gpa": gpa,
                "passed_units": passed,
                "failed_units": failed,
                "past_performance": [{"unit_code": u, "status": "passed", "grade": gpa} for u in passed],
                "relevant_units": relevant,
                "holdout_unit": holdout,
            }
        )

    payload = {"version": "1.0", "cases": cases}
    if save:
        target = Path(output_path) if output_path else DEFAULT_BENCHMARK_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def _ndcg_at_k(recommended: Sequence[str], relevant: Set[str], k: int = 3) -> float:
    recs = list(recommended[:k])
    if not recs or not relevant:
        return 0.0
    dcg = sum(
        (1.0 / math.log2(i + 2))
        for i, code in enumerate(recs)
        if code in relevant
    )
    ideal_hits = min(k, len(relevant))
    idcg = sum(1.0 / math.log2(i + 2) for i in range(ideal_hits))
    return dcg / idcg if idcg > 0 else 0.0


def _evaluate_method(
    cases: List[Dict[str, Any]],
    method: str,
    full_bundle: Dict[str, Any],
    louo_bundles: Dict[str, Dict[str, Any]],
    seed: int = 42,
) -> Dict[str, float]:
    rng = random.Random(seed)
    all_codes = sorted(SWINBURNE_UNIT_CATALOG.keys())
    syllabus_texts = {k: v["text"] for k, v in SWINBURNE_UNIT_CATALOG.items()}

    total_recs = 0
    violations = 0
    precisions: List[float] = []
    recalls: List[float] = []
    ndcgs: List[float] = []

    for case in cases:
        major_id = case["major"]
        passed = case["passed_units"]
        failed = case["failed_units"]
        pool, _ = _get_offline_eligible_pool(major_id, passed, failed)
        eligible_set = {c["unit_code"] for c in pool}
        relevant_set = set(case["relevant_units"])

        if method == "Random":
            uncompleted = [c for c in all_codes if c not in set(passed)]
            recs = rng.sample(uncompleted, min(3, len(uncompleted)))
        elif method == "DAG-Only":
            G, _, major_curriculum = build_offline_curriculum_graph(major_id)
            remaining = (major_curriculum | set(failed)) - set(passed)
            ranked, _ = rank_candidates(
                G, [c["unit_code"] for c in pool], remaining, failed_set=set(failed)
            )
            recs = ranked[:3]
        elif method == "DAG+RF+Agent":
            holdout = case.get("holdout_unit")
            bundle = louo_bundles[holdout] if holdout and holdout in louo_bundles else full_bundle
            scored = score_candidates(
                student_profile=case,
                eligible_pool=pool,
                syllabus_texts=syllabus_texts,
                bundle=bundle,
            )
            recs = [c["unit_code"] for c in scored["ranked_candidates"][:3]]
        else:
            raise ValueError(f"Unknown method: {method}")

        total_recs += len(recs)
        violations += sum(1 for code in recs if code not in eligible_set)
        hits = sum(1 for code in recs[:3] if code in relevant_set)
        precisions.append(hits / min(3, len(recs)) if recs else 0.0)
        recalls.append(hits / min(3, len(relevant_set)) if relevant_set else 0.0)
        ndcgs.append(_ndcg_at_k(recs, relevant_set, k=3))

    return {
        "violation_rate_pct": round((violations / total_recs * 100.0) if total_recs else 0.0, 2),
        "precision_at_3": round(sum(precisions) / len(precisions), 4) if precisions else 0.0,
        "recall_at_3": round(sum(recalls) / len(recalls), 4) if recalls else 0.0,
        "ndcg_at_3": round(sum(ndcgs) / len(ndcgs), 4) if ndcgs else 0.0,
    }


def run_cold_start_evaluation(
    benchmark_path: Optional[str | Path] = None,
    regenerate: bool = True,
    save_model: bool = True,
) -> Dict[str, Any]:
    """Runs the full cold-start benchmark across all 3 regimes and returns metrics."""
    path = Path(benchmark_path) if benchmark_path else DEFAULT_BENCHMARK_PATH
    if regenerate or not path.is_file():
        benchmark = generate_cold_start_benchmark(output_path=path, save=True)
    else:
        benchmark = json.loads(path.read_text(encoding="utf-8"))

    cases: List[Dict[str, Any]] = benchmark["cases"]
    full_bundle = train_rf_model(save=save_model)

    holdout_units = sorted({c["holdout_unit"] for c in cases if c.get("holdout_unit")})
    louo_bundles = {
        unit: train_rf_model(holdout_units={unit}, save=False)
        for unit in holdout_units
    }

    methods = ["Random", "DAG-Only", "DAG+RF+Agent"]
    overall = {
        m: _evaluate_method(cases, m, full_bundle, louo_bundles)
        for m in methods
    }

    by_regime: Dict[str, Dict[str, Dict[str, float]]] = {}
    for regime in ("zero_history", "sparse_history", "leave_one_unit_out"):
        subset = [c for c in cases if c["regime"] == regime]
        by_regime[regime] = {
            m: _evaluate_method(subset, m, full_bundle, louo_bundles)
            for m in methods
        }

    return {
        "num_cases": len(cases),
        "overall": overall,
        "by_regime": by_regime,
    }


def main() -> None:
    report = run_cold_start_evaluation(regenerate=True)
    print(f"Cold-Start Benchmark ({report['num_cases']} cases)")
    print(f"{'Method':<16} | {'Prereq Viol %':>13} | {'Precision@3':>11} | {'Recall@3':>8} | {'NDCG@3':>8}")
    print("-" * 68)
    for method, m in report["overall"].items():
        print(
            f"{method:<16} | {m['violation_rate_pct']:>12.2f}% | "
            f"{m['precision_at_3']:>11.4f} | {m['recall_at_3']:>8.4f} | {m['ndcg_at_3']:>8.4f}"
        )
    print("\nPer-Regime Breakdown (DAG+RF+Agent vs DAG-Only):")
    for regime, res in report["by_regime"].items():
        rf_m = res["DAG+RF+Agent"]
        dag_m = res["DAG-Only"]
        print(
            f"  {regime:<20} -> DAG+RF+Agent NDCG@3={rf_m['ndcg_at_3']:.4f} "
            f"(Viol={rf_m['violation_rate_pct']:.1f}%) | "
            f"DAG-Only NDCG@3={dag_m['ndcg_at_3']:.4f} (Viol={dag_m['violation_rate_pct']:.1f}%)"
        )


if __name__ == "__main__":
    main()
