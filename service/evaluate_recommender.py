from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from service.evaluate_cold_start import _get_offline_eligible_pool, _ndcg_at_k
from service.generate_benchmarks import RECOMMENDER_EVAL_PATH, generate_recommender_eval_set
from service.recommender import rank_candidates
from service.rf_recommender import (
    SWINBURNE_UNIT_CATALOG,
    build_offline_curriculum_graph,
    score_candidates,
    train_rf_model,
)


def compute_pvr(recommended: List[str], eligible_set: Set[str]) -> float:
    """Prerequisite Violation Rate (0.0-1.0) for a single recommendation list."""
    if not recommended:
        return 0.0
    violations = sum(1 for code in recommended if code not in eligible_set)
    return violations / len(recommended)


def compute_hit_rate_at_3(recommended: List[str], relevant_set: Set[str]) -> float:
    """1.0 if at least one relevant unit appears in top 3, else 0.0."""
    return 1.0 if any(c in relevant_set for c in recommended[:3]) else 0.0


def _score_subset(
    cases: List[Dict[str, Any]],
    method: str,
    full_bundle: Dict[str, Any],
    louo_bundles: Dict[str, Dict[str, Any]],
    seed: int = 42,
) -> Dict[str, Any]:
    rng = random.Random(seed)
    all_codes = sorted(SWINBURNE_UNIT_CATALOG.keys())
    syllabus_texts = {k: v["text"] for k, v in SWINBURNE_UNIT_CATALOG.items()}

    total_pvrs: List[float] = []
    precisions: List[float] = []
    recalls: List[float] = []
    ndcgs: List[float] = []
    hits_at_3: List[float] = []

    retake_total = 0
    retake_in_top3 = 0
    overload_checks: List[float] = []

    for case in cases:
        major_id = case["major"]
        passed = case.get("passed_units") or []
        failed = case.get("failed_units") or []
        unit_load = int(case.get("unit_load") or 3)
        pool, _ = _get_offline_eligible_pool(major_id, passed, failed)
        eligible_set = {c["unit_code"] for c in pool}
        relevant_set = set(case.get("relevant_units") or [])

        if method == "Random":
            uncompleted = [c for c in all_codes if c not in set(passed)]
            recs = rng.sample(uncompleted, min(unit_load, len(uncompleted)))
        elif method == "DAG-Only":
            G, _, major_curriculum = build_offline_curriculum_graph(major_id)
            remaining = (major_curriculum | set(failed)) - set(passed)
            ranked, _ = rank_candidates(
                G, [c["unit_code"] for c in pool], remaining, failed_set=set(failed)
            )
            recs = ranked[:unit_load]
        elif method == "DAG+RF+Agent":
            holdout = case.get("holdout_unit")
            bundle = louo_bundles[holdout] if holdout and holdout in louo_bundles else full_bundle
            scored = score_candidates(
                student_profile=case,
                eligible_pool=pool,
                syllabus_texts=syllabus_texts,
                bundle=bundle,
            )
            recs = [c["unit_code"] for c in scored["ranked_candidates"][:unit_load]]
        else:
            raise ValueError(f"Unknown method: {method}")

        total_pvrs.append(compute_pvr(recs, eligible_set))
        top3 = recs[:3]
        hits = sum(1 for code in top3 if code in relevant_set)
        precisions.append(hits / len(top3) if top3 else 0.0)
        recalls.append(hits / len(relevant_set) if relevant_set else 0.0)
        ndcgs.append(_ndcg_at_k(recs, relevant_set, k=3))
        hits_at_3.append(compute_hit_rate_at_3(recs, relevant_set))

        for f_code in failed:
            if f_code in eligible_set:
                retake_total += 1
                if f_code in top3:
                    retake_in_top3 += 1

        if unit_load == 4 and len(recs) == 4 and relevant_set:
            # Fraction of ground-truth priority units captured in the top-3 slots (ranks 1-3)
            overload_checks.append(hits / min(3, len(relevant_set)))

    return {
        "num_cases": len(cases),
        "pvr_pct": round((sum(total_pvrs) / len(total_pvrs) * 100.0) if total_pvrs else 0.0, 2),
        "precision_at_3": round(sum(precisions) / len(precisions), 4) if precisions else 0.0,
        "recall_at_3": round(sum(recalls) / len(recalls), 4) if recalls else 0.0,
        "ndcg_at_3": round(sum(ndcgs) / len(ndcgs), 4) if ndcgs else 0.0,
        "hit_rate_at_3": round(sum(hits_at_3) / len(hits_at_3), 4) if hits_at_3 else 0.0,
        "retake_priority_rate": round(retake_in_top3 / retake_total, 4) if retake_total else None,
        "overload_top3_alignment": (
            round(sum(overload_checks) / len(overload_checks), 4) if overload_checks else None
        ),
    }


def run_recommender_evaluation(
    eval_path: Optional[str | Path] = None,
    save_model: bool = False,
) -> Dict[str, Any]:
    """Runs the unified recommender benchmark across overall, cold-start, and unseen-unit splits."""
    path = Path(eval_path) if eval_path else RECOMMENDER_EVAL_PATH
    if not path.is_file():
        dataset = generate_recommender_eval_set(output_path=path, save=True)
    else:
        dataset = json.loads(path.read_text(encoding="utf-8"))

    cases: List[Dict[str, Any]] = dataset["cases"]
    full_bundle = train_rf_model(save=save_model)
    holdout_units = sorted({c["holdout_unit"] for c in cases if c.get("holdout_unit")})
    louo_bundles = {
        unit: train_rf_model(holdout_units={unit}, save=False)
        for unit in holdout_units
    }

    cold_start_cases = [c for c in cases if len(c.get("passed_units") or []) <= 2]
    zero_cases = [c for c in cases if c.get("cohort") == "cold_start_zero"]
    sparse_cases = [c for c in cases if c.get("cohort") == "cold_start_sparse"]
    unseen_cases = [c for c in cases if c.get("cohort") == "unseen_unit_louo"]
    methods = ["Random", "DAG-Only", "DAG+RF+Agent"]

    return {
        "num_cases": len(cases),
        "overall": {m: _score_subset(cases, m, full_bundle, louo_bundles) for m in methods},
        "cold_start": {
            m: _score_subset(cold_start_cases, m, full_bundle, louo_bundles) for m in methods
        },
        "zero_history": {
            m: _score_subset(zero_cases, m, full_bundle, louo_bundles) for m in methods
        },
        "sparse_history": {
            m: _score_subset(sparse_cases, m, full_bundle, louo_bundles) for m in methods
        },
        "unseen_unit": {
            m: _score_subset(unseen_cases, m, full_bundle, louo_bundles) for m in methods
        },
    }


def main() -> None:
    report = run_recommender_evaluation(save_model=False)
    print(f"Recommender Benchmark ({report['num_cases']} cases)")
    print(
        f"{'Method':<14} | {'PVR %':>6} | {'P@3':>6} | {'R@3':>6} | "
        f"{'NDCG@3':>6} | {'Hit@3':>6} | {'Retake':>6} | {'Top3-4U':>7}"
    )
    print("-" * 77)
    for method, m in report["overall"].items():
        ov = f"{m['overload_top3_alignment']:.4f}" if m["overload_top3_alignment"] is not None else "n/a"
        rt = f"{m['retake_priority_rate']:.4f}" if m["retake_priority_rate"] is not None else "n/a"
        print(
            f"{method:<14} | {m['pvr_pct']:>5.2f}% | {m['precision_at_3']:>6.4f} | "
            f"{m['recall_at_3']:>6.4f} | {m['ndcg_at_3']:>6.4f} | {m['hit_rate_at_3']:>6.4f} | "
            f"{rt:>6} | {ov:>7}"
        )


if __name__ == "__main__":
    main()
