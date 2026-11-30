from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from service.generate_benchmarks import RAG_EVAL_PATH, generate_rag_eval_set
from service.recommender_agent import get_archive_dir, tool_lookup_unit_syllabus
from service.rf_recommender import SWINBURNE_PREREQS, SWINBURNE_UNIT_CATALOG


def compute_hit_rate_at_k(ranks: Sequence[Optional[int]], k: int) -> float:
    """Fraction of non-abstention queries where the target chunk appears in top-K."""
    if not ranks:
        return 0.0
    hits = sum(1 for r in ranks if r is not None and 1 <= r <= k)
    return round(hits / len(ranks), 4)


def compute_mrr(ranks: Sequence[Optional[int]]) -> float:
    """Mean Reciprocal Rank across non-abstention queries."""
    if not ranks:
        return 0.0
    total = sum((1.0 / r) if (r is not None and r >= 1) else 0.0 for r in ranks)
    return round(total / len(ranks), 4)


def compute_key_fact_recall(expected_facts: Sequence[str], text: str) -> float:
    """Fraction of expected factual tokens/codes present (case-insensitive) in text."""
    if not expected_facts:
        return 1.0
    haystack = (text or "").lower()
    matched = sum(1 for fact in expected_facts if str(fact).lower() in haystack)
    return matched / len(expected_facts)


def compute_citation_validity_rate(
    answer: Optional[str],
    citations: Sequence[Dict[str, Any]],
) -> Optional[float]:
    """
    Percentage of inline [n] citations in answer that resolve cleanly to returned citations
    (1 <= n <= len(citations)). Returns None when answer is None (abstained).
    """
    if answer is None:
        return None
    markers = [int(m) for m in re.findall(r"\[(\d+)\]", answer)]
    if not markers:
        return 0.0
    max_idx = len(citations)
    valid = sum(1 for n in markers if 1 <= n <= max_idx)
    return round(valid / len(markers), 4)


def compute_abstention_f1(
    predictions: Sequence[bool],
    ground_truth: Sequence[bool],
) -> Dict[str, float]:
    """Computes Precision, Recall, and F1 for abstention detection."""
    tp = sum(1 for p, g in zip(predictions, ground_truth) if p and g)
    fp = sum(1 for p, g in zip(predictions, ground_truth) if p and not g)
    fn = sum(1 for p, g in zip(predictions, ground_truth) if not p and g)
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


def _build_offline_archive_index() -> Dict[str, Dict[str, str]]:
    """Extracts unit sections directly from doc/Archive PDFs for offline retrieval benchmarking."""
    from service import seed_db

    archive_dir = get_archive_dir()
    index: Dict[str, Dict[str, str]] = {}
    if archive_dir.is_dir():
        for pdf_path in sorted(archive_dir.glob("*.pdf")):
            try:
                code, sections = seed_db._extract_pdf_unit_data(pdf_path)
                if code:
                    index[code.upper()] = {
                        str(k).lower(): str(v) for k, v in sections.items() if v
                    }
            except Exception:
                continue

    # Merge prerequisite edges from curriculum DAG so requisite lookups match DB seeding
    prereqs_by_unit: Dict[str, List[str]] = {}
    for pre, dep, rule in SWINBURNE_PREREQS:
        prereqs_by_unit.setdefault(dep, []).append(f"{pre} ({rule})")
    for code, secs in index.items():
        if code in prereqs_by_unit and "prerequisites" not in secs:
            secs["prerequisites"] = "Prerequisites: " + ", ".join(prereqs_by_unit[code])
        elif code in prereqs_by_unit:
            secs["prerequisites"] = f"{secs['prerequisites']} | DAG: {', '.join(prereqs_by_unit[code])}"

    return index


def _offline_retrieve(
    question: str,
    archive_index: Dict[str, Dict[str, str]],
    top_k: int = 5,
) -> Dict[str, Any]:
    """Offline retrieval mimicking tool_lookup_unit_syllabus + section prioritization."""
    match = re.search(r"\b([A-Za-z]{3}\d{5})\b", question or "")
    target = match.group(1).upper() if match else None
    q_lower = (question or "").lower()
    wants_prereq = any(w in q_lower for w in ("prereq", "requisite", "before", "enrol", "enroll"))
    wants_assess = any(w in q_lower for w in ("assess", "exam", "hurdle", "assignment"))

    if not target or target not in archive_index:
        return {"abstained": True, "citations": [], "answer": None}

    sections = archive_index[target]
    if wants_prereq:
        order = ["prerequisites", "requisites", "overview", "summary", "aims", "assessments"]
    elif wants_assess:
        order = ["assessments", "hurdles", "overview", "summary", "aims", "prerequisites"]
    else:
        order = ["overview", "summary", "aims", "topics", "assessments", "prerequisites"]

    ordered_keys = sorted(
        sections.keys(),
        key=lambda s: (order.index(s) if s in order else 99, s),
    )[:top_k]

    unit_name = SWINBURNE_UNIT_CATALOG.get(target, {}).get("name", target)
    citations = [
        {
            "index": idx,
            "unit_code": target,
            "unit_name": unit_name,
            "section": sec,
            "content": f"{target} {unit_name} ({sec}): {sections[sec]}",
        }
        for idx, sec in enumerate(ordered_keys, start=1)
    ]
    return {"abstained": False, "citations": citations, "answer": None}


def _try_db_retrieve(question: str, top_k: int = 5) -> Optional[Dict[str, Any]]:
    """Attempts live DB retrieval via tool_lookup_unit_syllabus; returns None if DB is unreachable."""
    try:
        from service.models import SessionLocal

        db = SessionLocal()
        try:
            match = re.search(r"\b([A-Za-z]{3}\d{5})\b", question or "")
            target = match.group(1).upper() if match else ""
            if not target:
                return {"abstained": True, "citations": [], "answer": None}
            wants_prereq = any(
                w in (question or "").lower()
                for w in ("prereq", "requisite", "before", "enrol", "enroll")
            )
            res = tool_lookup_unit_syllabus(
                db,
                unit_code=target,
                top_k=top_k,
                prioritize_prerequisites=wants_prereq,
            )
            if not res.get("found"):
                return {"abstained": True, "citations": [], "answer": None}
            return {
                "abstained": False,
                "citations": res.get("citations") or [],
                "answer": None,
            }
        finally:
            db.close()
    except Exception:
        return None


def _find_first_relevant_rank(
    citations: Sequence[Dict[str, Any]],
    expected_unit: str,
    expected_sections: Sequence[str],
) -> Optional[int]:
    exp_u = (expected_unit or "").upper()
    exp_secs = {s.lower() for s in expected_sections}
    for idx, cit in enumerate(citations, start=1):
        u = str(cit.get("unit_code") or "").upper()
        sec = str(cit.get("section") or "").lower()
        if u == exp_u and (not exp_secs or sec in exp_secs or any(s in sec for s in exp_secs)):
            return idx
    return None


def run_rag_evaluation(
    eval_path: Optional[str | Path] = None,
    full_mode: bool = False,
) -> Dict[str, Any]:
    """Runs the RAG accuracy benchmark in --retrieval-only or --full mode."""
    path = Path(eval_path) if eval_path else RAG_EVAL_PATH
    if not path.is_file():
        dataset = generate_rag_eval_set(output_path=path, save=True)
    else:
        dataset = json.loads(path.read_text(encoding="utf-8"))

    cases: List[Dict[str, Any]] = dataset["cases"]
    archive_index = None if full_mode else _build_offline_archive_index()

    ranks: List[Optional[int]] = []
    fact_recalls: List[float] = []
    citation_validities: List[float] = []
    pred_abstain: List[bool] = []
    true_abstain: List[bool] = []
    case_results: List[Dict[str, Any]] = []
    cat_buckets: Dict[str, List[Dict[str, Any]]] = {}

    if full_mode:
        from backend.rag_engine import get_chat_response

    for case in cases:
        question = case["question"]
        should_abstain = bool(case["should_abstain"])
        true_abstain.append(should_abstain)
        raw_cat = str(case.get("category") or "syllabus").lower()
        secs = [s.lower() for s in (case.get("expected_sections") or [])]
        if should_abstain or raw_cat == "abstention":
            ui_cat = "Unindexed Abstention"
        elif raw_cat == "prerequisites":
            ui_cat = "Prerequisites"
        elif "assessments" in secs or "hurdles" in secs:
            ui_cat = "Assessments"
        else:
            ui_cat = "Syllabus Details"

        if full_mode:
            res = get_chat_response(question)
        else:
            res = _try_db_retrieve(question, top_k=5)
            if res is None:
                res = _offline_retrieve(question, archive_index or {}, top_k=5)

        abstained = bool(res.get("abstained"))
        pred_abstain.append(abstained)
        citations = res.get("citations") or []

        if not should_abstain:
            rank = _find_first_relevant_rank(
                citations,
                case["expected_unit_code"],
                case.get("expected_sections") or [],
            )
            ranks.append(rank)
            context_text = " ".join(str(c.get("content") or c.get("snippet") or "") for c in citations)
            if full_mode and res.get("answer"):
                context_text = f"{res['answer']} {context_text}"
            f_recall = compute_key_fact_recall(case.get("expected_facts") or [], context_text)
            fact_recalls.append(f_recall)
            if full_mode:
                val = compute_citation_validity_rate(res.get("answer"), citations)
                if val is not None:
                    citation_validities.append(val)
            else:
                if citations:
                    valid_c = sum(
                        1
                        for idx, c in enumerate(citations, start=1)
                        if c.get("index") == idx and str(c.get("content") or "").strip()
                    )
                    citation_validities.append(valid_c / len(citations))
                else:
                    citation_validities.append(0.0)
            passed = (not abstained) and (rank is not None and rank <= 3)
        else:
            rank = None
            f_recall = 1.0 if abstained else 0.0
            passed = abstained

        row_res = {
            "case_id": case.get("case_id"),
            "category": ui_cat,
            "unit_code": case.get("expected_unit_code"),
            "question": question,
            "passed": passed,
            "hit_rank": rank,
            "key_fact_recall": round(f_recall, 4),
            "abstained": abstained,
            "should_abstain": should_abstain,
        }
        case_results.append(row_res)
        cat_buckets.setdefault(ui_cat, []).append(row_res)

    by_category: List[Dict[str, Any]] = []
    for cat_name in ("Prerequisites", "Assessments", "Syllabus Details", "Unindexed Abstention"):
        rows = cat_buckets.get(cat_name, [])
        if not rows:
            continue
        passed_cnt = sum(1 for r in rows if r["passed"])
        non_abs = [r for r in rows if not r["should_abstain"]]
        by_category.append(
            {
                "category": cat_name,
                "total": len(rows),
                "passed": passed_cnt,
                "pass_rate": round(passed_cnt / len(rows), 4),
                "hit_rate_3": compute_hit_rate_at_k([r["hit_rank"] for r in non_abs], 3) if non_abs else None,
                "mrr": compute_mrr([r["hit_rank"] for r in non_abs]) if non_abs else None,
                "key_fact_recall": round(sum(r["key_fact_recall"] for r in rows) / len(rows), 4),
            }
        )

    abstention = compute_abstention_f1(pred_abstain, true_abstain)
    return {
        "mode": "full" if full_mode else "retrieval_only",
        "num_cases": len(cases),
        "hit_rate_at_1": compute_hit_rate_at_k(ranks, 1),
        "hit_rate_at_3": compute_hit_rate_at_k(ranks, 3),
        "hit_rate_at_5": compute_hit_rate_at_k(ranks, 5),
        "mrr": compute_mrr(ranks),
        "key_fact_recall": round(sum(fact_recalls) / len(fact_recalls), 4) if fact_recalls else 0.0,
        "citation_validity_rate": (
            round(sum(citation_validities) / len(citation_validities), 4)
            if citation_validities
            else 0.0
        ),
        "abstention_precision": abstention["precision"],
        "abstention_recall": abstention["recall"],
        "abstention_f1": abstention["f1"],
        "by_category": by_category,
        "case_results": case_results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate RAG retrieval and citation accuracy.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--retrieval-only", action="store_true", help="Fast retrieval-only evaluation (default).")
    group.add_argument("--full", action="store_true", help="Full end-to-end Ollama generation + citation evaluation.")
    args = parser.parse_args()

    metrics = run_rag_evaluation(full_mode=bool(args.full))
    print(f"RAG Benchmark ({metrics['mode']}, {metrics['num_cases']} cases)")
    print(f"  Hit@1: {metrics['hit_rate_at_1']:.4f} | Hit@3: {metrics['hit_rate_at_3']:.4f} | Hit@5: {metrics['hit_rate_at_5']:.4f}")
    print(f"  MRR:   {metrics['mrr']:.4f} | Key-Fact Recall: {metrics['key_fact_recall']:.4f}")
    print(f"  Citation Validity: {metrics['citation_validity_rate']:.4f} | Abstention F1: {metrics['abstention_f1']:.4f}")


if __name__ == "__main__":
    main()
