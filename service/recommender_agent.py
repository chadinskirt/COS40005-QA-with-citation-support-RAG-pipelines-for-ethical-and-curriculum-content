import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import requests
from sqlalchemy import select

from service.models import Course, Prerequisite, SessionLocal, Student, SyllabusChunk
from service.recommender import (
    build_eligible_pool_and_plan,
    finalize_plan_reporting,
    generate_study_plan,
    get_ingested_unit_codes,
)

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")

RECOMMENDATION_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "selected_units": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "unit_code": {"type": "string"},
                    "rank": {"type": "integer"},
                    "is_top_3": {"type": "boolean"},
                    "reason": {"type": "string"},
                },
                "required": ["unit_code", "rank", "is_top_3", "reason"],
            },
        },
        "workload_note": {"type": "string"},
    },
    "required": ["selected_units", "workload_note"],
}


def get_archive_dir() -> Path:
    """Returns the approved syllabus archive root directory."""
    env_dir = os.getenv("ARCHIVE_DIR")
    if env_dir:
        return Path(env_dir)
    repo_root = Path(__file__).resolve().parent.parent
    for candidate in (repo_root / "doc" / "Archive", repo_root / "doc" / "archive"):
        if candidate.is_dir():
            return candidate
    return repo_root / "doc" / "Archive"


def find_archive_document(unit_code: str, archive_dir: Optional[Path] = None) -> Optional[str]:
    """Finds the relative filename in ARCHIVE_DIR matching unit_code, or None if missing."""
    code = (unit_code or "").strip().upper()
    if not code:
        return None
    root = archive_dir or get_archive_dir()
    if not root.is_dir():
        return None
    for entry in sorted(root.iterdir()):
        if entry.is_file() and entry.suffix.lower() in {".pdf", ".md", ".txt"}:
            if code in entry.name.upper():
                return entry.name
    return None


def build_document_url(source_file: Optional[str]) -> Optional[str]:
    if not source_file:
        return None
    return f"/api/documents/{quote(source_file)}"

RECOMMEND_KEYWORDS = (
    "recommend",
    "this semester",
    "next semester",
    "next unit",
    "eligible",
    "retake",
    "enroll",
    "enrol",
    "study plan",
    "what units",
    "which units",
    "take next",
)

PREFERRED_SECTION_ORDER = {
    "overview": 0,
    "summary": 1,
    "aims": 2,
    "assessments": 3,
    "hurdles": 4,
    "contact_hours": 5,
    "topics": 6,
    "prerequisites": 7,
}

AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "tool_get_current_semester_recommendations",
            "description": (
                "Get the student's academic profile and current-semester recommended units "
                "(prioritizing mandatory retakes) from PostgreSQL and the prerequisite DAG."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "student_id": {"type": ["integer", "null"], "description": "Numeric Student ID if known."},
                    "major_code": {"type": ["string", "null"], "description": "Canonical major ID."},
                    "units_per_semester": {"type": "integer", "default": 4},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_lookup_unit_syllabus",
            "description": (
                "Look up official course metadata, prerequisites, and syllabus sections "
                "(overview, assessments, contact_hours, topics) for a specific unit code."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "unit_code": {"type": "string", "description": "Exact Swinburne unit code, e.g. COS30082."},
                    "top_k": {"type": "integer", "default": 6},
                },
                "required": ["unit_code"],
            },
        },
    },
]


def detect_tool_intents(
    question: str,
    student_id: Optional[int] = None,
    major_code: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Deterministic fallback intent/entity detector for reliable tool execution on small models."""
    calls: List[Dict[str, Any]] = []
    q_lower = (question or "").lower()

    if any(kw in q_lower for kw in RECOMMEND_KEYWORDS):
        calls.append(
            {
                "name": "tool_get_current_semester_recommendations",
                "arguments": {
                    "student_id": student_id,
                    "major_code": major_code,
                    "units_per_semester": 4,
                },
            }
        )

    unit_codes = re.findall(r"\b([A-Za-z]{3}\d{5})\b", question or "")
    seen_codes = set()
    for raw_code in unit_codes:
        code = raw_code.upper()
        if code not in seen_codes:
            seen_codes.add(code)
            calls.append(
                {
                    "name": "tool_lookup_unit_syllabus",
                    "arguments": {"unit_code": code, "top_k": 6},
                }
            )

    return calls


def tool_get_current_semester_recommendations(
    db,
    student_id: Optional[int] = None,
    major_code: Optional[str] = None,
    units_per_semester: int = 4,
) -> Dict[str, Any]:
    """
    Course Recommender Sub-Agent tool: loads student history (if student_id exists),
    runs the prerequisite-aware DAG planner for the current semester, and returns structured JSON.
    """
    passed: List[str] = []
    failed: List[str] = []
    enrolled: List[str] = []
    resolved_major = major_code or "artificial-intelligence"
    resolved_student_id: Optional[int] = None

    if student_id is not None:
        student = db.execute(select(Student).where(Student.student_id == student_id)).scalar_one_or_none()
        if student:
            resolved_student_id = student.student_id
            resolved_major = major_code or student.major_code or resolved_major
            passed = list(student.passed_units or [])
            failed = list(student.failed_units or [])
            enrolled = list(student.enrolled_units or [])

    plan = generate_study_plan(
        major_id=resolved_major,
        completed_codes=passed,
        failed_codes=failed,
        enrolled_codes=enrolled,
        units_per_semester=units_per_semester,
    )

    semesters = plan.get("semesters") or []
    rec_units_raw = semesters[0].get("units", []) if semesters else []
    rec_codes = [u["code"] for u in rec_units_raw]

    prereqs_by_unit: Dict[str, List[Dict[str, str]]] = {c: [] for c in rec_codes}
    if rec_codes:
        ingested_codes = get_ingested_unit_codes(db)
        prereq_rows = (
            db.execute(select(Prerequisite).where(Prerequisite.dependent_code.in_(rec_codes)))
            .scalars()
            .all()
        )
        for p in prereq_rows:
            if p.prerequisite_code and p.prerequisite_code.upper() in ingested_codes:
                prereqs_by_unit.setdefault(p.dependent_code, []).append(
                    {
                        "code": p.prerequisite_code,
                        "rule_type": (p.rule_type or "AND").upper(),
                    }
                )

    recommendations = [
        {
            "code": u["code"],
            "name": u["name"],
            "credit_points": u["credit_points"],
            "status": "retake" if u.get("is_retake") else "recommended",
            "description": u.get("description", ""),
            "prerequisites": prereqs_by_unit.get(u["code"], []),
        }
        for u in rec_units_raw
    ]

    return {
        "student_profile": {
            "student_id": resolved_student_id,
            "major": plan.get("major", {"id": resolved_major, "name": resolved_major}),
            "passed_units": plan.get("completed_units", passed),
            "enrolled_units": plan.get("enrolled_units", enrolled),
            "failed_units": plan.get("failed_units", failed),
        },
        "current_semester_recommendations": recommendations,
    }


def tool_lookup_unit_syllabus(
    db,
    unit_code: str,
    embedder=None,
    top_k: int = 6,
    prioritize_prerequisites: bool = False,
) -> Dict[str, Any]:
    """
    Syllabus Retriever tool: queries SyllabusChunk rows strictly for units in
    get_ingested_unit_codes(db). Returns found=False if no syllabus chunks exist.
    """
    code = (unit_code or "").strip().upper()
    if not code:
        return {"found": False, "unit_code": "", "unit_name": "", "prerequisites": [], "citations": []}

    ingested_codes = get_ingested_unit_codes(db)
    if code not in ingested_codes:
        return {
            "found": False,
            "unit_code": code,
            "unit_name": code,
            "credit_points": None,
            "prerequisites": [],
            "citations": [],
        }

    course = db.execute(select(Course).where(Course.code == code)).scalar_one_or_none()
    prereq_rows = (
        db.execute(select(Prerequisite).where(Prerequisite.dependent_code == code))
        .scalars()
        .all()
    )
    chunks = (
        db.execute(
            select(SyllabusChunk)
            .where(SyllabusChunk.course_code == code)
            .order_by(SyllabusChunk.chunk_index)
        )
        .scalars()
        .all()
    )

    if not chunks:
        return {
            "found": False,
            "unit_code": code,
            "unit_name": course.name if course else code,
            "credit_points": None,
            "prerequisites": [],
            "citations": [],
        }

    unit_name = course.name if course else code
    if prioritize_prerequisites:
        section_order = {
            "prerequisites": 0,
            "requisites": 0,
            "summary": 1,
            "overview": 2,
            "aims": 3,
            "assessments": 4,
            "hurdles": 5,
            "contact_hours": 6,
            "topics": 7,
        }
    else:
        section_order = PREFERRED_SECTION_ORDER

    sorted_chunks = sorted(
        chunks,
        key=lambda c: (
            section_order.get((c.section or "").lower(), 99),
            c.chunk_index,
        ),
    )[:top_k]

    archive_file = find_archive_document(code)
    document_url = build_document_url(archive_file)

    citations = []
    for idx, chunk in enumerate(sorted_chunks, start=1):
        source_file = archive_file or f"{code} ({chunk.section})"
        citations.append(
            {
                "id": f"c{idx}",
                "index": idx,
                "unit_code": code,
                "unit_name": unit_name,
                "section": chunk.section,
                "doc": f"{code} Unit Outline",
                "source_file": source_file,
                "document_url": document_url,
                "page_number": None,
                "similarity": 1.0,
                "similarity_score": 1.0,
                "snippet": chunk.content,
                "text_snippet": chunk.content,
                "content": chunk.content,
            }
        )

    prereq_list = [
        {"code": p.prerequisite_code, "rule_type": (p.rule_type or "AND").upper()}
        for p in prereq_rows
        if p.prerequisite_code and p.prerequisite_code.upper() in ingested_codes
    ]
    cp = course.credit_points if course else 12.5

    return {
        "found": True,
        "unit_code": code,
        "unit_name": unit_name,
        "credit_points": cp,
        "prerequisites": prereq_list,
        "citations": citations,
    }


def _normalize_past_performance(
    past_performance: Optional[List[Dict[str, Any]]],
    completed_units: List[str],
    failed_units: List[str],
    enrolled_units: List[str],
    catalog: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Normalizes explicit past_performance records or synthesizes them from unit status lists."""
    if past_performance:
        normalized = []
        for item in past_performance:
            code = str(item.get("unit_code") or "").strip().upper()
            if not code:
                continue
            normalized.append({
                "unit_code": code,
                "unit_name": item.get("unit_name") or catalog.get(code, {}).get("name", code),
                "status": item.get("status") or "passed",
                "grade": item.get("grade"),
            })
        return normalized

    records: List[Dict[str, Any]] = []
    for status_label, codes in (
        ("passed", completed_units),
        ("retake", failed_units),
        ("enrolled", enrolled_units),
    ):
        for raw_code in codes:
            code = str(raw_code).strip().upper()
            if not code:
                continue
            records.append({
                "unit_code": code,
                "unit_name": catalog.get(code, {}).get("name", code),
                "status": status_label,
                "grade": None,
            })
    return records


def _deterministic_reason(candidate: Dict[str, Any]) -> str:
    """Fallback plain-English reason derived from DAG metadata."""
    unlocks = candidate.get("unlocks_count", 0)
    if candidate.get("category") == "retake":
        return (
            f"Mandatory retake that unlocks {unlocks} downstream units."
            if unlocks > 0
            else "Mandatory retake of a previously failed unit."
        )
    if unlocks > 0:
        return f"Critical-path {candidate.get('category', 'curriculum')} unit unlocking {unlocks} downstream units."
    return f"Eligible {candidate.get('category', 'curriculum')} unit with all prerequisites met."


def recommend_semester_hybrid(
    major: str,
    completed_units: Optional[List[str]] = None,
    failed_units: Optional[List[str]] = None,
    enrolled_units: Optional[List[str]] = None,
    units_per_semester: int = 3,
    student_id: Optional[int] = None,
    wam: Optional[float] = None,
    target_semester: Optional[str] = None,
    past_performance: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Two-stage hybrid semester recommender:
      Stage 1: Prerequisite DAG eligibility & critical-path metadata (service/recommender.py).
      Stage 2: Performance-aware LLM selection constrained strictly to the Stage 1 eligible pool,
               with deterministic DAG fallback on out-of-pool codes or LLM errors.
    """
    db = SessionLocal()
    try:
        resolved_major = major
        resolved_completed = list(completed_units) if completed_units is not None else None
        resolved_failed = list(failed_units) if failed_units is not None else None
        resolved_enrolled = list(enrolled_units) if enrolled_units is not None else None

        if student_id is not None:
            student = db.execute(
                select(Student).where(Student.student_id == student_id)
            ).scalar_one_or_none()
            if student:
                resolved_major = resolved_major or student.major_code or "artificial-intelligence"
                if resolved_completed is None:
                    resolved_completed = list(student.passed_units or [])
                if resolved_failed is None:
                    resolved_failed = list(student.failed_units or [])
                if resolved_enrolled is None:
                    resolved_enrolled = list(student.enrolled_units or [])

        stage1 = build_eligible_pool_and_plan(
            db=db,
            major_id=resolved_major,
            completed_codes=resolved_completed or [],
            failed_codes=resolved_failed or [],
            enrolled_codes=resolved_enrolled or [],
            units_per_semester=units_per_semester,
            past_performance=past_performance,
        )
        eligible_pool: List[Dict[str, Any]] = stage1["eligible_pool"]
        plan: Dict[str, Any] = stage1["plan"]
        catalog: Dict[str, Any] = stage1["catalog"]

        if not eligible_pool:
            return plan

        target_count = min(max(1, units_per_semester), len(eligible_pool))
        eligible_by_code = {item["unit_code"]: item for item in eligible_pool}

        perf_records = _normalize_past_performance(
            past_performance=past_performance,
            completed_units=plan.get("completed_units", []),
            failed_units=plan.get("failed_units", []),
            enrolled_units=plan.get("enrolled_units", []),
            catalog=catalog,
        )

        student_profile_payload = {
            "major": resolved_major,
            "wam": wam,
            "target_semester": target_semester,
            "unit_load": target_count,
            "past_performance": perf_records,
        }

        system_prompt = (
            "You are an academic advising planner. Select exactly the requested number of units "
            "EXCLUSIVELY from the provided DAG-eligible candidate pool. Never invent or select any "
            "unit_code outside the eligible pool. Use each candidate's heuristic_score, category, "
            "and unlocks_count as your academic prior: always prioritize 'retake' units and high "
            "'unlocks_count' critical-path core/major units so graduation is not delayed. Assign an "
            "explicit integer rank (1..N) to every selected unit ordered by academic priority "
            "(retakes -> critical-path core/major units -> complementary workload pairing). Set "
            "is_top_3 to true for ranks 1, 2, and 3, and false for rank 4 when unit_load is 4. "
            "Tailor unit pairing and workload advice to the student's major, WAM, and past_performance "
            "grades (avoid stacking multiple heavy programming/math units if they had C, P, or N "
            "grades in prerequisites, and highlight strengths when they earned HD or D). Return a "
            "personalized, plain-English reason per unit and a concise semester workload_note."
        )
        user_prompt = (
            f"Select {target_count} unit(s) for this semester.\n\n"
            f"Student Profile & Performance:\n{json.dumps(student_profile_payload, indent=2)}\n\n"
            f"Closed-World DAG Eligible Pool:\n{json.dumps(eligible_pool, indent=2)}"
        )

        selected_items: List[Dict[str, Any]] = []
        seen_codes = set()
        workload_note: Optional[str] = None

        try:
            resp = requests.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json={
                    "model": OLLAMA_MODEL,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "stream": False,
                    "format": RECOMMENDATION_JSON_SCHEMA,
                    "options": {"temperature": 0.1},
                },
                timeout=25,
            )
            resp.raise_for_status()
            raw_content = resp.json().get("message", {}).get("content", "")
            parsed = json.loads(raw_content) if isinstance(raw_content, str) else raw_content
            if isinstance(parsed, dict):
                workload_note = str(parsed.get("workload_note") or "").strip() or None
                valid_entries: List[Dict[str, Any]] = []
                for idx, entry in enumerate(parsed.get("selected_units") or []):
                    if not isinstance(entry, dict):
                        continue
                    code = str(entry.get("unit_code") or "").strip().upper()
                    if code in eligible_by_code and code not in seen_codes:
                        seen_codes.add(code)
                        raw_rank = entry.get("rank")
                        sort_rank = raw_rank if isinstance(raw_rank, int) and not isinstance(raw_rank, bool) else (idx + 1)
                        reason = str(entry.get("reason") or "").strip() or _deterministic_reason(eligible_by_code[code])
                        valid_entries.append({"unit_code": code, "reason": reason, "_sort_rank": sort_rank, "_idx": idx})
                valid_entries.sort(key=lambda x: (x["_sort_rank"], x["_idx"]))
                selected_items = [{"unit_code": e["unit_code"], "reason": e["reason"]} for e in valid_entries[:target_count]]
        except Exception:
            # Deterministic DAG + heuristic fallback below guarantees valid closed-world recommendations
            pass

        # Backfill any missing slots from deterministic heuristic_score ranking
        for candidate in eligible_pool:
            if len(selected_items) >= target_count:
                break
            code = candidate["unit_code"]
            if code not in seen_codes:
                seen_codes.add(code)
                selected_items.append({
                    "unit_code": code,
                    "reason": _deterministic_reason(candidate),
                })

        final_units = []
        for rank, item in enumerate(selected_items, start=1):
            meta = eligible_by_code[item["unit_code"]]
            is_retake = meta["category"] == "retake"
            final_units.append({
                "code": meta["unit_code"],
                "name": meta["unit_name"],
                "credit_points": meta["credit_points"],
                "description": meta["description"],
                "rank": rank,
                "is_top_3": rank <= 3,
                "is_retake": is_retake,
                "status": "Retake Required" if is_retake else "Recommended",
                "reason": item["reason"],
            })

        ctx = stage1["reporting_ctx"]
        reporting = finalize_plan_reporting(
            G=ctx["G"],
            major_curriculum=ctx["major_curriculum"],
            catalog=catalog,
            remaining_before_selection=ctx["remaining_before"],
            selected_codes={u["code"] for u in final_units},
            already_satisfied=ctx["already_satisfied"],
            completed=ctx["completed"],
            enrolled_set=ctx["enrolled_set"],
            failed_set=ctx["failed_set"],
        )
        plan["blocked_units"] = reporting["blocked_units"]
        plan["dag_graph"] = reporting["dag_graph"]
        plan["semesters"] = [
            {
                "index": 1,
                "name": "Current Semester Recommendations",
                "credit_points": sum(u["credit_points"] for u in final_units),
                "units": final_units,
                **({"workload_note": workload_note} if workload_note else {}),
            }
        ]
        if workload_note:
            plan["workload_note"] = workload_note

        return plan
    finally:
        db.close()
