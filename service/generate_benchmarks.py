from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from service.evaluate_cold_start import _get_offline_eligible_pool, _oracle_relevant_units
from service.recommender import CANONICAL_MAJORS

BENCHMARK_DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "benchmarks"
RAG_EVAL_PATH = BENCHMARK_DATA_DIR / "rag_eval_set.json"
RECOMMENDER_EVAL_PATH = BENCHMARK_DATA_DIR / "recommender_eval_set.json"


def generate_rag_eval_set(
    output_path: Optional[str | Path] = None,
    save: bool = True,
) -> Dict[str, Any]:
    """Generates 28 grounded RAG evaluation cases from Swinburne unit outlines & DAG."""
    cases: List[Dict[str, Any]] = [
        # --- 1. Prerequisite & Requisite Queries (10 cases) ---
        {
            "case_id": "rag_prereq_swe30003",
            "category": "prerequisites",
            "question": "What are the prerequisites for SWE30003?",
            "expected_unit_code": "SWE30003",
            "expected_sections": ["prerequisites", "requisites"],
            "expected_facts": ["COS20007", "150 Credit Points"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_prereq_cos20007",
            "category": "prerequisites",
            "question": "What unit do I need to pass before taking COS20007 Object Oriented Programming?",
            "expected_unit_code": "COS20007",
            "expected_sections": ["prerequisites", "requisites"],
            "expected_facts": ["COS10009"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_prereq_cos30019",
            "category": "prerequisites",
            "question": "What are the prerequisites for COS30019 Introduction to Artificial Intelligence?",
            "expected_unit_code": "COS30019",
            "expected_sections": ["prerequisites", "requisites"],
            "expected_facts": ["COS10009", "COS20007"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_prereq_cos30082",
            "category": "prerequisites",
            "question": "Which prerequisite options satisfy COS30082 Applied Machine Learning?",
            "expected_unit_code": "COS30082",
            "expected_sections": ["prerequisites", "requisites"],
            "expected_facts": ["COS20007", "COS10022", "STA10003"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_prereq_cos20019",
            "category": "prerequisites",
            "question": "What are the prerequisites for COS20019 Cloud Computing Architecture?",
            "expected_unit_code": "COS20019",
            "expected_sections": ["prerequisites", "requisites"],
            "expected_facts": ["COS10009"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_prereq_tne30009",
            "category": "prerequisites",
            "question": "What prerequisite is required for TNE30009 Network Security and Resilience?",
            "expected_unit_code": "TNE30009",
            "expected_sections": ["prerequisites", "requisites"],
            "expected_facts": ["TNE10006"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_prereq_cos40003",
            "category": "prerequisites",
            "question": "What are the prerequisites for COS40003 Concurrent Programming?",
            "expected_unit_code": "COS40003",
            "expected_sections": ["prerequisites", "requisites"],
            "expected_facts": ["COS20007"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_prereq_cos40005",
            "category": "prerequisites",
            "question": "What are the prerequisites for COS40005 Computing Technology Project A?",
            "expected_unit_code": "COS40005",
            "expected_sections": ["prerequisites", "requisites"],
            "expected_facts": ["COS20031"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_prereq_cos40007",
            "category": "prerequisites",
            "question": "Can I take COS40007 Artificial Intelligence Engineering after COS30019 or COS30082?",
            "expected_unit_code": "COS40007",
            "expected_sections": ["prerequisites", "requisites"],
            "expected_facts": ["COS30019", "COS30082"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_prereq_cos30018",
            "category": "prerequisites",
            "question": "What do I need before enrolling in COS30018 Intelligent Systems?",
            "expected_unit_code": "COS30018",
            "expected_sections": ["prerequisites", "requisites"],
            "expected_facts": ["COS20007"],
            "should_abstain": False,
        },
        # --- 2. Assessment & Syllabus Detail Queries (13 cases) ---
        {
            "case_id": "rag_syl_cos10009",
            "category": "syllabus",
            "question": "What is COS10009 Introduction to Programming about and how is it assessed?",
            "expected_unit_code": "COS10009",
            "expected_sections": ["overview", "summary", "assessments"],
            "expected_facts": ["COS10009", "programming"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_syl_cos10004",
            "category": "syllabus",
            "question": "Summarize the topics and assessments for COS10004 Computer Systems.",
            "expected_unit_code": "COS10004",
            "expected_sections": ["overview", "summary", "assessments"],
            "expected_facts": ["COS10004", "systems"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_syl_cos10022",
            "category": "syllabus",
            "question": "What does COS10022 Data Science Principles cover?",
            "expected_unit_code": "COS10022",
            "expected_sections": ["overview", "summary", "aims"],
            "expected_facts": ["COS10022", "data"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_syl_cos10026",
            "category": "syllabus",
            "question": "What are the learning outcomes and assessments in COS10026 Computing Technology Inquiry Project?",
            "expected_unit_code": "COS10026",
            "expected_sections": ["overview", "summary", "assessments"],
            "expected_facts": ["COS10026", "project"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_syl_cos20007",
            "category": "syllabus",
            "question": "What are the assessment requirements and hurdle for COS20007?",
            "expected_unit_code": "COS20007",
            "expected_sections": ["assessments", "hurdles", "overview"],
            "expected_facts": ["COS20007", "object"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_syl_cos20019",
            "category": "syllabus",
            "question": "Describe the cloud topics and assessments in COS20019.",
            "expected_unit_code": "COS20019",
            "expected_sections": ["overview", "summary", "assessments"],
            "expected_facts": ["COS20019", "cloud"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_syl_cos20031",
            "category": "syllabus",
            "question": "What does COS20031 Database Design Project teach?",
            "expected_unit_code": "COS20031",
            "expected_sections": ["overview", "summary", "aims"],
            "expected_facts": ["COS20031", "database"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_syl_cos30082",
            "category": "syllabus",
            "question": "What machine learning methods and assessments are in COS30082?",
            "expected_unit_code": "COS30082",
            "expected_sections": ["overview", "summary", "assessments"],
            "expected_facts": ["COS30082", "learning"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_syl_swe30003",
            "category": "syllabus",
            "question": "Give me an overview of SWE30003 Software Architectures and Design.",
            "expected_unit_code": "SWE30003",
            "expected_sections": ["overview", "summary", "aims"],
            "expected_facts": ["SWE30003", "architecture"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_syl_tne10006",
            "category": "syllabus",
            "question": "What networking skills and assessments are covered in TNE10006?",
            "expected_unit_code": "TNE10006",
            "expected_sections": ["overview", "summary", "assessments"],
            "expected_facts": ["TNE10006", "network"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_syl_tne30009",
            "category": "syllabus",
            "question": "What security topics are in TNE30009 Network Security and Resilience?",
            "expected_unit_code": "TNE30009",
            "expected_sections": ["overview", "summary", "topics"],
            "expected_facts": ["TNE30009", "security"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_syl_sta10003",
            "category": "syllabus",
            "question": "What statistical concepts are taught in STA10003 Foundations of Statistics?",
            "expected_unit_code": "STA10003",
            "expected_sections": ["overview", "summary", "aims"],
            "expected_facts": ["STA10003", "statistics"],
            "should_abstain": False,
        },
        {
            "case_id": "rag_syl_mth10013",
            "category": "syllabus",
            "question": "What topics does MTH10013 Linear Algebra and Applications cover?",
            "expected_unit_code": "MTH10013",
            "expected_sections": ["overview", "summary", "topics"],
            "expected_facts": ["MTH10013", "algebra"],
            "should_abstain": False,
        },
        # --- 3. Negative / Unindexed Unit Abstention Queries (5 cases) ---
        {
            "case_id": "rag_abs_swe20004",
            "category": "abstention",
            "question": "What are the prerequisites and assessments for SWE20004?",
            "expected_unit_code": "SWE20004",
            "expected_sections": [],
            "expected_facts": [],
            "should_abstain": True,
        },
        {
            "case_id": "rag_abs_cos99999",
            "category": "abstention",
            "question": "Summarize the syllabus for COS99999 Quantum Blockchain.",
            "expected_unit_code": "COS99999",
            "expected_sections": [],
            "expected_facts": [],
            "should_abstain": True,
        },
        {
            "case_id": "rag_abs_engr10007",
            "category": "abstention",
            "question": "What are the prerequisites for ENGR10007?",
            "expected_unit_code": "ENGR10007",
            "expected_sections": [],
            "expected_facts": [],
            "should_abstain": True,
        },
        {
            "case_id": "rag_abs_inf30012",
            "category": "abstention",
            "question": "Tell me about the hurdle requirements for INF30012.",
            "expected_unit_code": "INF30012",
            "expected_sections": [],
            "expected_facts": [],
            "should_abstain": True,
        },
        {
            "case_id": "rag_abs_cos10099",
            "category": "abstention",
            "question": "Does COS10099 have an exam?",
            "expected_unit_code": "COS10099",
            "expected_sections": [],
            "expected_facts": [],
            "should_abstain": True,
        },
    ]

    payload = {"version": "1.0", "num_cases": len(cases), "cases": cases}
    if save:
        target = Path(output_path) if output_path else RAG_EVAL_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def generate_recommender_eval_set(
    output_path: Optional[str | Path] = None,
    save: bool = True,
) -> Dict[str, Any]:
    """Generates grounded recommender evaluation cases across standard, cold-start, LOUO, and 4-unit overload cohorts."""
    cases: List[Dict[str, Any]] = []

    # 1. Cold-Start Zero-History across all 5 majors
    for m in CANONICAL_MAJORS:
        major_id = m["id"]
        pool, _ = _get_offline_eligible_pool(major_id, passed_units=[], failed_units=[])
        cases.append(
            {
                "case_id": f"rec_zero_{major_id}",
                "cohort": "cold_start_zero",
                "major": major_id,
                "gpa": None,
                "unit_load": 3,
                "passed_units": [],
                "failed_units": [],
                "past_performance": [],
                "relevant_units": _oracle_relevant_units(major_id, pool, passed_units=[], top_k=3),
                "holdout_unit": None,
            }
        )

    # 2. Cold-Start Sparse-History (1-2 passed units, varied GPA & retakes)
    sparse_specs = [
        ("artificial-intelligence", ["COS10009"], [], 3.8, [{"unit_code": "COS10009", "status": "passed", "grade": "HD"}]),
        ("artificial-intelligence", ["COS10009"], ["COS20007"], 1.0, [{"unit_code": "COS10009", "status": "passed", "grade": "P"}, {"unit_code": "COS20007", "status": "retake", "grade": "N"}]),
        ("data-science", ["COS10009", "STA10003"], [], 3.5, [{"unit_code": "COS10009", "status": "passed", "grade": "HD"}, {"unit_code": "STA10003", "status": "passed", "grade": "D"}]),
        ("software-development", ["COS10009", "COS10026"], [], 3.5, [{"unit_code": "COS10009", "status": "passed", "grade": "HD"}, {"unit_code": "COS10026", "status": "passed", "grade": "D"}]),
        ("internet-of-things", ["TNE10006"], [], 1.2, [{"unit_code": "TNE10006", "status": "passed", "grade": "P"}]),
        ("cyber-security", ["TNE10006"], ["COS10004"], 1.0, [{"unit_code": "TNE10006", "status": "passed", "grade": "P"}, {"unit_code": "COS10004", "status": "retake", "grade": "N"}]),
    ]
    for idx, (major_id, passed, failed, gpa, perf) in enumerate(sparse_specs, start=1):
        pool, _ = _get_offline_eligible_pool(major_id, passed_units=passed, failed_units=failed)
        cases.append(
            {
                "case_id": f"rec_sparse_{idx}_{major_id}",
                "cohort": "cold_start_sparse",
                "major": major_id,
                "gpa": gpa,
                "unit_load": 3,
                "passed_units": passed,
                "failed_units": failed,
                "past_performance": perf,
                "relevant_units": _oracle_relevant_units(major_id, pool, passed_units=passed, top_k=3),
                "holdout_unit": None,
            }
        )

    # 3. Standard Progression Cohorts (3+ passed units across all 5 majors, including retakes)
    standard_specs = [
        ("artificial-intelligence", ["COS10009", "COS10004", "COS10026", "COS20007"], [], 3.6),
        ("artificial-intelligence", ["COS10009", "COS10004", "COS10026"], ["COS20007"], 1.6),
        ("data-science", ["COS10009", "COS10022", "STA10003", "COS20007"], [], 3.2),
        ("software-development", ["COS10009", "COS10026", "COS20007", "COS20019"], [], 3.4),
        ("internet-of-things", ["COS10009", "TNE10006", "COS10004", "COS20019"], ["TNE30009"], 1.8),
        ("cyber-security", ["COS10009", "TNE10006", "COS10004", "COS10026"], [], 3.0),
    ]
    for idx, (major_id, passed, failed, gpa) in enumerate(standard_specs, start=1):
        pool, _ = _get_offline_eligible_pool(major_id, passed_units=passed, failed_units=failed)
        perf = [{"unit_code": u, "status": "passed", "grade": gpa} for u in passed] + [
            {"unit_code": u, "status": "retake", "grade": "N"} for u in failed
        ]
        cases.append(
            {
                "case_id": f"rec_std_{idx}_{major_id}",
                "cohort": "standard_progression",
                "major": major_id,
                "gpa": gpa,
                "unit_load": 3,
                "passed_units": passed,
                "failed_units": failed,
                "past_performance": perf,
                "relevant_units": _oracle_relevant_units(major_id, pool, passed_units=passed, top_k=3),
                "holdout_unit": None,
            }
        )

    # 4. Leave-One-Unit-Out Unseen Unit Generalization
    louo_specs = [
        ("artificial-intelligence", ["COS10009"], [], 3.5, "COS20007"),
        ("software-development", ["COS10009"], [], 3.3, "COS20019"),
        ("internet-of-things", ["TNE10006", "COS10009"], [], 3.4, "TNE30009"),
        ("data-science", ["COS10009", "COS20007", "STA10003"], [], 3.7, "COS30082"),
    ]
    for idx, (major_id, passed, failed, gpa, holdout) in enumerate(louo_specs, start=1):
        pool, _ = _get_offline_eligible_pool(major_id, passed_units=passed, failed_units=failed)
        cases.append(
            {
                "case_id": f"rec_louo_{idx}_{holdout}",
                "cohort": "unseen_unit_louo",
                "major": major_id,
                "gpa": gpa,
                "unit_load": 3,
                "passed_units": passed,
                "failed_units": failed,
                "past_performance": [{"unit_code": u, "status": "passed", "grade": gpa} for u in passed],
                "relevant_units": _oracle_relevant_units(major_id, pool, passed_units=passed, top_k=3),
                "holdout_unit": holdout,
            }
        )

    # 5. 4-Unit Overload Top-3 Ground Truth
    overload_specs = [
        ("artificial-intelligence", [], [], None),
        ("artificial-intelligence", ["COS10009", "COS10026"], ["COS20007"], 1.8),
        ("data-science", ["COS10009"], [], 3.4),
        ("cyber-security", ["TNE10006"], [], 3.1),
    ]
    for idx, (major_id, passed, failed, gpa) in enumerate(overload_specs, start=1):
        pool, _ = _get_offline_eligible_pool(major_id, passed_units=passed, failed_units=failed)
        perf = [{"unit_code": u, "status": "passed", "grade": 3.0 if gpa is None else gpa} for u in passed] + [
            {"unit_code": u, "status": "retake", "grade": "N"} for u in failed
        ]
        cases.append(
            {
                "case_id": f"rec_overload_{idx}_{major_id}",
                "cohort": "overload_4_unit",
                "major": major_id,
                "gpa": gpa,
                "unit_load": 4,
                "passed_units": passed,
                "failed_units": failed,
                "past_performance": perf,
                "relevant_units": _oracle_relevant_units(major_id, pool, passed_units=passed, top_k=3),
                "holdout_unit": None,
            }
        )

    payload = {"version": "1.0", "num_cases": len(cases), "cases": cases}
    if save:
        target = Path(output_path) if output_path else RECOMMENDER_EVAL_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def main() -> None:
    rag = generate_rag_eval_set(save=True)
    rec = generate_recommender_eval_set(save=True)
    print(f"Generated {rag['num_cases']} RAG cases -> {RAG_EVAL_PATH}")
    print(f"Generated {rec['num_cases']} Recommender cases -> {RECOMMENDER_EVAL_PATH}")


if __name__ == "__main__":
    main()
