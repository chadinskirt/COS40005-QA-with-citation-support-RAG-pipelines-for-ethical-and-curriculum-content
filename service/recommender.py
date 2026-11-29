import re
import networkx as nx
from typing import List, Dict, Any, Optional, Set
from service.models import SessionLocal, Course, Prerequisite, CatalogueMapping, SyllabusChunk


class CurriculumCycleError(Exception):
    def __init__(self, cycle_nodes):
        self.cycle_nodes = cycle_nodes


CANONICAL_MAJORS = [
    {"id": "artificial-intelligence", "name": "Artificial Intelligence"},
    {"id": "data-science", "name": "Data Science"},
    {"id": "software-development", "name": "Software Development"},
    {"id": "internet-of-things", "name": "Internet of Things"},
    {"id": "cyber-security", "name": "Cybersecurity"},
]

MAJOR_DISPLAY_NAMES = {m["id"]: m["name"] for m in CANONICAL_MAJORS}

MAJOR_TO_CATALOGUE_IDS = {
    "artificial-intelligence": ["CS_AI", "CS_AI_ENGINEERING", "CS_PROGRAMMING"],
    "data-science": ["CS_DATA_SCIENCE", "CS_PROGRAMMING"],
    "software-development": ["CS_SOFTWARE_ARCH", "CS_CLOUD", "CS_PROGRAMMING"],
    "internet-of-things": ["CS_NETWORK", "CS_CLOUD", "CS_PROGRAMMING"],
    "cyber-security": ["CS_NETWORK", "CS_PROGRAMMING"],
    "cybersecurity": ["CS_NETWORK", "CS_PROGRAMMING"],
}

CS_CORE_CODES = {
    "COS10004",
    "COS10009",
    "COS10025",
    "COS10026",
    "TNE10006",
    "COS20007",
    "COS40005",
    "COS40006",
}

MAJOR_UNIT_CODES = {
    "artificial-intelligence": {
        "COS20019",
        "COS20031",
        "COS30018",
        "COS30019",
        "COS30049",
        "COS30082",
        "SWE30003",
        "COS40007",
    },
    "mj-aiv": {
        "COS20019",
        "COS20031",
        "COS30018",
        "COS30019",
        "COS30049",
        "COS30082",
        "SWE30003",
        "COS40007",
    },
    "data-science": {"COS10022", "COS30082"},
    "software-development": {"COS20019", "SWE30003"},
    "internet-of-things": {"TNE10006", "TNE30009", "COS20019"},
    "cyber-security": {"TNE10006", "TNE10003", "TNE30009"},
    "cybersecurity": {"TNE10006", "TNE10003", "TNE30009"},
}

ELECTIVE_UNIT_CODES = {
    "LAW20019",
    "COS40003",
    "MDA10018",
    "STA10003",
    "COS10022",
    "MTH10013",
}


def get_ingested_unit_codes(db) -> Set[str]:
    """Returns the exact set of unit codes having at least 1 indexed SyllabusChunk row in PostgreSQL."""
    rows = db.query(SyllabusChunk.course_code).distinct().all()
    codes: Set[str] = set()
    for r in rows:
        val = r[0] if isinstance(r, (tuple, list)) else getattr(r, "course_code", r)
        if isinstance(val, str) and val.strip():
            codes.add(val.strip().upper())
    return codes


def build_curriculum_graph(db, ingested_codes: Optional[Set[str]] = None) -> nx.DiGraph:
    """Builds the prerequisite DAG dynamically from PostgreSQL, pruning uningested external units."""
    G = nx.DiGraph()
    prereqs = db.query(Prerequisite).all()
    for p in prereqs:
        prereq_code = (p.prerequisite_code or "").strip().upper()
        dep_code = (p.dependent_code or "").strip().upper()
        if ingested_codes is not None and (
            prereq_code not in ingested_codes or dep_code not in ingested_codes
        ):
            continue
        G.add_edge(p.prerequisite_code, p.dependent_code, rule_type=p.rule_type)
    return G


def _get_major_specific_codes(db, major_id: str, catalog_keys: Set[str]) -> Set[str]:
    """Returns explicit major and catalogue-mapped unit codes present in the ingested catalog."""
    catalogue_ids = MAJOR_TO_CATALOGUE_IDS.get(major_id, [major_id])
    mapped_rows = (
        db.query(CatalogueMapping)
        .filter(CatalogueMapping.catalogue_id.in_(catalogue_ids))
        .all()
    )
    major_key = major_id.lower() if isinstance(major_id, str) else major_id
    explicit_major = MAJOR_UNIT_CODES.get(major_key, set())
    mapped_codes = {row.course_code for row in mapped_rows if row.course_code in catalog_keys}
    return (explicit_major | mapped_codes) & catalog_keys


# 1. Fetch live data from PostgreSQL and build DAG
def load_curriculum(db, major_id: str):
    """Builds the prerequisite DAG and filters curriculum units strictly to ingested syllabi."""
    ingested_codes = get_ingested_unit_codes(db)
    G = build_curriculum_graph(db, ingested_codes=ingested_codes)

    all_courses = db.query(Course).all()
    catalog = {
        c.code: {
            "name": c.name,
            "credit_points": c.credit_points,
        }
        for c in all_courses
        if c.code and c.code.strip().upper() in ingested_codes
    }

    # Ensure standalone courses without prerequisite edges exist as nodes in the graph
    G.add_nodes_from(catalog.keys())

    # Filter using Core + Major + Elective + CatalogueMapping (strictly closed-world against seeded catalog)
    major_specific = _get_major_specific_codes(db, major_id, set(catalog.keys()))

    if major_specific:
        major_curriculum = (CS_CORE_CODES | major_specific | ELECTIVE_UNIT_CODES) & set(catalog.keys())
        # Include any upstream prerequisites required to unlock units in this curriculum
        ancestors: Set[str] = set()
        for unit in major_curriculum:
            if unit in G:
                ancestors.update(nx.ancestors(G, unit))
        major_curriculum.update(ancestors & set(catalog.keys()))
    else:
        major_curriculum = set(catalog.keys())

    return G, catalog, major_curriculum


# 2. Cycle Detection (Risk 4 mitigation)
def validate_curriculum(G: nx.DiGraph, catalog: Dict[str, Any]):
    try:
        cycle = nx.find_cycle(G)
        raise CurriculumCycleError([u for u, v in cycle])
    except nx.NetworkXNoCycle:
        pass

    missing_metadata = set(G.nodes) - set(catalog)
    if missing_metadata:
        raise ValueError(f"Missing course metadata: {missing_metadata}")


# 3. Iterative Semester Scheduling (supports AND, OR, and ASSUMED rules)
def generate_candidates(G: nx.DiGraph, remaining: Set[str], scheduled: Set[str]) -> List[str]:
    eligible = []

    for unit in remaining:
        prereqs = list(G.predecessors(unit))
        if not prereqs:
            eligible.append(unit)
            continue

        and_prereqs = [
            p for p in prereqs
            if (G[p][unit].get("rule_type") or "AND").upper() == "AND"
        ]
        or_prereqs = [
            p for p in prereqs
            if (G[p][unit].get("rule_type") or "AND").upper() == "OR"
        ]

        and_ok = all(p in scheduled for p in and_prereqs)
        or_ok = any(p in scheduled for p in or_prereqs) if or_prereqs else True

        if and_ok and or_ok:
            eligible.append(unit)

    return eligible


# Rule 1: Priority retakes (failed units) -> Rule 2: Unlocked descendants -> Rule 3: Alphabetical code
def rank_candidates(
    G: nx.DiGraph,
    candidates: List[str],
    remaining: Set[str],
    failed_set: Optional[Set[str]] = None,
):
    failed_set = failed_set or set()
    scores = {
        u: len(nx.descendants(G, u) & remaining)
        for u in candidates
    }

    ranked = sorted(
        candidates,
        key=lambda u: (0 if u in failed_set else 1, -scores[u], u),
    )

    return ranked, scores


SECTION_PRIORITY = ["overview", "aims", "description", "summary", "learning_outcomes", "content"]


def _is_table_or_json_chunk(section: str, content: str) -> bool:
    """Returns True for raw table/JSON chunks that must never be used as unit card descriptions."""
    if (section or "").strip().lower() in {"tables", "table"}:
        return True
    stripped = (content or "").lstrip()
    if stripped.startswith(("{", "[")):
        return True
    if any(tok in stripped for tok in ('{"id":', '"bbox":', '"rows":', '"cells":', '"headers":')):
        return True
    return False


def _default_unit_description(unit_name: str) -> str:
    return f"Covers core concepts, practical techniques, and applied problem-solving in {unit_name}."


def _summarize_chunk_text(raw_text: str, unit_code: str = "", unit_name: str = "") -> str:
    """Strips ingestion headers, JSON, and table markup to extract 1-2 clean English sentences."""
    if not raw_text:
        return ""
    text = raw_text
    # Remove markdown table lines and embedded JSON objects (including nested)
    text = re.sub(r"(?m)^\s*\|.*\|\s*$", " ", text)
    for _ in range(3):
        updated = re.sub(r"\{[^{}]*(?:\"id\"|\"bbox\"|\"rows\"|\"cells\"|\"headers\"|\":)[^{}]*\}", " ", text)
        if updated == text:
            break
        text = updated

    # Strip ingestion prefixes & PDF page/outline boilerplate
    boilerplate_patterns = [
        r"^\s*(?:Unit\s+)?[A-Z]{3,4}\d{4,5}\s*[-–—]\s*[^:\n(]+(?:\([^)]+\))?\s*:?\s*",
        r"\[Page\s+\d+\]",
        r"\bPage\s+\d+(?:\s+of\s+\d+)?\b",
        r"\bSchool\s+of\s+Science,\s*Computing\s+and\s+Engineering\s+Technologies\b",
        r"\bSwinburne\s+University\s+of\s+Technology\b",
        r"\bUnit\s+Outline\b[^\n.!?]*(?:Semester|Term|20\d{2})[^\n.!?]*",
        r"Please\s+read\s+this\s+Unit\s+Outline\s+carefully\.\s*It\s+includes:\s*PART\s+[A-Z]\b[^.]*\.?",
        r"^\s*(?:#+\s*)?(?:unit\s+summary|unit\s+overview|unit\s+description|overview|aims|description|summary)\s*:?\s*",
    ]
    for pat in boilerplate_patterns:
        text = re.sub(pat, " ", text, flags=re.IGNORECASE)

    text = re.sub(r"[*_`#]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""

    # Jump to descriptive prose marker if residual header text precedes it
    marker = re.search(r"\b(?:Unit\s+Overview|Unit\s+Description|Unit\s+Summary|Aims)\s*:?\s*", text, flags=re.IGNORECASE)
    if marker and marker.start() < len(text) // 2:
        text = text[marker.end():].strip()
    else:
        prose_start = re.search(r"\b(This\s+unit|Students\s+will)\b", text)
        if prose_start and prose_start.start() > 0 and "." not in text[:prose_start.start()]:
            text = text[prose_start.start():].strip()

    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+", text)
        if len(s.strip()) >= 20
        and not re.search(r"\bPART\s+[A-Z]\b|Unit\s+Outline\b", s, flags=re.IGNORECASE)
    ]
    if not sentences:
        return ""

    first = sentences[0]
    if not first.endswith((".", "!", "?")):
        first = first.rstrip(".,;:") + "."
    if len(first) > 220:
        return first[:217].rsplit(" ", 1)[0].rstrip(".,;:") + "."

    if len(sentences) > 1:
        second = sentences[1]
        if not second.endswith((".", "!", "?")):
            second = second.rstrip(".,;:") + "."
        combined = f"{first} {second}"
        if len(combined) <= 220:
            return combined

    return first


def _load_unit_descriptions(db, unit_codes: List[str], catalog: Dict[str, Any]) -> Dict[str, str]:
    """Loads brief 1-2 sentence descriptions for recommended units from SyllabusChunk with catalog fallback."""
    if not unit_codes:
        return {}
    priority_map = {sec: idx for idx, sec in enumerate(SECTION_PRIORITY)}
    chunks = (
        db.query(SyllabusChunk)
        .filter(SyllabusChunk.course_code.in_(unit_codes))
        .order_by(SyllabusChunk.course_code, SyllabusChunk.chunk_index)
        .all()
    )
    grouped: Dict[str, List[Any]] = {code: [] for code in unit_codes}
    for chunk in chunks:
        if chunk.course_code in grouped and not _is_table_or_json_chunk(chunk.section or "", chunk.content or ""):
            grouped[chunk.course_code].append(chunk)

    descriptions: Dict[str, str] = {}
    for code in unit_codes:
        unit_name = catalog.get(code, {}).get("name", code)
        candidates = sorted(
            grouped.get(code, []),
            key=lambda c: (priority_map.get((c.section or "").strip().lower(), len(SECTION_PRIORITY)), c.chunk_index),
        )
        summary = ""
        for chunk in candidates:
            summary = _summarize_chunk_text(chunk.content or "", unit_code=code, unit_name=unit_name)
            if summary:
                break
        descriptions[code] = summary or _default_unit_description(unit_name)
    return descriptions


# Rule 4: Allocate up to max_units_per_semester (default 3)
def allocate_semester(
    ranked: List[str],
    catalog: Dict[str, Any],
    scores: Dict[str, int],
    semester_index: int,
    max_units: int = 3,
    failed_set: Optional[Set[str]] = None,
    descriptions: Optional[Dict[str, str]] = None,
):
    failed_set = failed_set or set()
    descriptions = descriptions or {}
    selected = ranked[:max_units]
    units = []

    for rank, unit in enumerate(selected, start=1):
        details = catalog[unit]
        score = scores[unit]
        is_retake = unit in failed_set

        if is_retake:
            reason = (
                f"mandatory retake (unlocks {score} downstream units)"
                if score > 0
                else "mandatory retake of previously failed unit"
            )
        else:
            reason = (
                f"has {score} remaining downstream units"
                if score > 0
                else "no remaining downstream dependencies"
            )

        units.append({
            "code": unit,
            "name": details["name"],
            "credit_points": details["credit_points"],
            "description": descriptions.get(unit, f"{details['name']} ({details['credit_points']} credit points)."),
            "rank": rank,
            "is_top_3": rank <= 3,
            "is_retake": is_retake,
            "status": "Retake Required" if is_retake else "Recommended",
            "reason": reason,
        })

    return {
        "index": semester_index,
        "name": "Current Semester Recommendations" if semester_index == 1 else f"Semester {semester_index}",
        "credit_points": sum(catalog[u]["credit_points"] for u in selected),
        "units": units,
    }, selected


# Coverage for potential deadlock of remaining missing candidates
def get_blocked_units(
    G: nx.DiGraph,
    remaining: Set[str],
    scheduled: Set[str],
    catalog: Dict[str, Any],
):
    blocked = []

    for unit in sorted(remaining):
        prereqs = list(G.predecessors(unit))
        and_missing = [
            p for p in prereqs
            if (G[p][unit].get("rule_type") or "AND").upper() == "AND" and p not in scheduled
        ]
        or_prereqs = [
            p for p in prereqs
            if (G[p][unit].get("rule_type") or "AND").upper() == "OR"
        ]
        or_missing = or_prereqs if (or_prereqs and not any(p in scheduled for p in or_prereqs)) else []

        missing = and_missing + or_missing
        details = catalog[unit]

        blocked.append({
            "code": unit,
            "name": details["name"],
            "credit_points": details["credit_points"],
            "missing_prereqs": missing,
            "available_after": None,
        })

    return blocked


def _serialize_dag_graph(
    G: nx.DiGraph,
    major_curriculum: Set[str],
    catalog: Dict[str, Any],
    passed_set: Set[str],
    enrolled_set: Set[str],
    failed_set: Set[str],
    blocked_codes: Set[str],
) -> Dict[str, Any]:
    """Exports nodes and edges for the student's active curriculum DAG visualization."""
    relevant_nodes = sorted(major_curriculum | passed_set | enrolled_set | failed_set)
    nodes = []
    for code in relevant_nodes:
        if code in passed_set:
            node_status = "passed"
        elif code in enrolled_set:
            node_status = "enrolled"
        elif code in failed_set:
            node_status = "retake"
        elif code in blocked_codes:
            node_status = "blocked"
        else:
            node_status = "planned"

        nodes.append({
            "id": code,
            "label": f"{code}: {catalog.get(code, {}).get('name', code)}",
            "status": node_status,
        })

    node_set = set(relevant_nodes)
    edges = [
        {
            "source": u,
            "target": v,
            "rule_type": (data.get("rule_type") or "AND").upper(),
        }
        for u, v, data in G.edges(data=True)
        if u in node_set and v in node_set
    ]
    return {"nodes": nodes, "edges": edges}


def finalize_plan_reporting(
    G: nx.DiGraph,
    major_curriculum: Set[str],
    catalog: Dict[str, Any],
    remaining_before_selection: Set[str],
    selected_codes: Set[str],
    already_satisfied: Set[str],
    completed: Set[str],
    enrolled_set: Set[str],
    failed_set: Set[str],
) -> Dict[str, Any]:
    """Computes blocked_units and dag_graph relative to the actual selected semester units."""
    remaining_after = remaining_before_selection - selected_codes
    blocked = get_blocked_units(G, remaining_after, already_satisfied, catalog)
    blocked_codes = {b["code"] for b in blocked}
    dag_graph = _serialize_dag_graph(
        G=G,
        major_curriculum=major_curriculum,
        catalog=catalog,
        passed_set=completed,
        enrolled_set=enrolled_set,
        failed_set=failed_set,
        blocked_codes=blocked_codes,
    )
    return {"blocked_units": blocked, "dag_graph": dag_graph}


CATEGORY_PRIORITY_WEIGHT = {
    "retake": 1000.0,
    "core": 300.0,
    "major": 200.0,
    "elective": 100.0,
}

GRADE_STRENGTH_DELTA = {
    "HD": 15.0,
    "D": 10.0,
    "C": 4.0,
    "P": -5.0,
    "N": -15.0,
}


def compute_heuristic_score(
    category: str,
    unlocks_count: int,
    prerequisites_met: List[str],
    grade_map: Optional[Dict[str, Optional[str]]] = None,
) -> float:
    """Deterministic Stage 2 heuristic prior combining retake, critical-path, category, and prereq grades."""
    score = CATEGORY_PRIORITY_WEIGHT.get(category, 100.0) + (unlocks_count * 50.0)
    if grade_map and prerequisites_met:
        deltas = [
            GRADE_STRENGTH_DELTA[str(grade_map[p]).strip().upper()]
            for p in prerequisites_met
            if grade_map.get(p) and str(grade_map[p]).strip().upper() in GRADE_STRENGTH_DELTA
        ]
        if deltas:
            score += sum(deltas) / len(deltas)
    return round(score, 2)


def build_eligible_pool_and_plan(
    db,
    major_id: str,
    completed_codes: List[str],
    failed_codes: Optional[List[str]] = None,
    enrolled_codes: Optional[List[str]] = None,
    units_per_semester: int = 3,
    past_performance: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Stage 1 & 2 DAG + Heuristic planner: computes all prerequisite-eligible candidate units
    with structured critical-path and heuristic_score metadata, plus deterministic fallback plan.
    """
    G, catalog, major_curriculum = load_curriculum(db, major_id)
    validate_curriculum(G, catalog)

    normalized_completed = list(dict.fromkeys(c.strip().upper() for c in completed_codes if c.strip()))
    completed = set(normalized_completed)

    if not completed.issubset(catalog):
        unknown = sorted(completed - set(catalog.keys()))
        raise ValueError(f"Unknown completed course codes: {unknown}")

    normalized_failed = list(
        dict.fromkeys(
            c.strip().upper()
            for c in (failed_codes or [])
            if c.strip() and c.strip().upper() in catalog and c.strip().upper() not in completed
        )
    )
    failed_set = set(normalized_failed)

    normalized_enrolled = list(
        dict.fromkeys(
            c.strip().upper()
            for c in (enrolled_codes or [])
            if c.strip() and c.strip().upper() in catalog and c.strip().upper() not in completed
        )
    )
    enrolled_set = set(normalized_enrolled)

    grade_map: Dict[str, Optional[str]] = {}
    for item in (past_performance or []):
        code = str(item.get("unit_code") or "").strip().upper()
        if code:
            grade_map[code] = item.get("grade")

    # Both passed and currently enrolled units satisfy prerequisites for upcoming semesters
    already_satisfied = completed | enrolled_set
    remaining_before = (major_curriculum | failed_set) - already_satisfied
    scheduled = already_satisfied.copy()

    semesters = []
    eligible_pool: List[Dict[str, Any]] = []
    selected_codes: Set[str] = set()

    if remaining_before:
        candidates = generate_candidates(G, remaining_before, scheduled)
        if candidates:
            ranked, scores = rank_candidates(G, candidates, remaining_before, failed_set=failed_set)
            max_units = max(1, units_per_semester)
            descriptions = _load_unit_descriptions(db, ranked, catalog)
            major_specific = _get_major_specific_codes(db, major_id, set(catalog.keys()))

            for code in ranked:
                if code in failed_set:
                    category = "retake"
                elif code in CS_CORE_CODES:
                    category = "core"
                elif code in major_specific:
                    category = "major"
                else:
                    category = "elective"
                unlocks_units = sorted(nx.descendants(G, code) & remaining_before)
                prerequisites_met = sorted(p for p in G.predecessors(code) if p in scheduled)
                h_score = compute_heuristic_score(
                    category=category,
                    unlocks_count=len(unlocks_units),
                    prerequisites_met=prerequisites_met,
                    grade_map=grade_map,
                )
                eligible_pool.append({
                    "unit_code": code,
                    "unit_name": catalog[code]["name"],
                    "credit_points": catalog[code]["credit_points"],
                    "category": category,
                    "unlocks_count": len(unlocks_units),
                    "unlocks_units": unlocks_units,
                    "prerequisites_met": prerequisites_met,
                    "heuristic_score": h_score,
                    "description": descriptions.get(code, _default_unit_description(catalog[code]["name"])),
                })

            eligible_pool.sort(key=lambda u: (-u["heuristic_score"], u["unit_code"]))
            heuristic_ranked = [u["unit_code"] for u in eligible_pool]

            semester, selected = allocate_semester(
                heuristic_ranked,
                catalog,
                scores,
                1,
                max_units=max_units,
                failed_set=failed_set,
                descriptions=descriptions,
            )
            semesters.append(semester)
            selected_codes = set(selected)

    reporting = finalize_plan_reporting(
        G=G,
        major_curriculum=major_curriculum,
        catalog=catalog,
        remaining_before_selection=remaining_before,
        selected_codes=selected_codes,
        already_satisfied=already_satisfied,
        completed=completed,
        enrolled_set=enrolled_set,
        failed_set=failed_set,
    )
    display_name = MAJOR_DISPLAY_NAMES.get(major_id, major_id.replace("-", " ").title())

    plan = {
        "major": {
            "id": major_id,
            "name": display_name,
        },
        "semesters": semesters,
        "blocked_units": reporting["blocked_units"],
        "violations": 0,
        "completed_units": normalized_completed,
        "failed_units": normalized_failed,
        "enrolled_units": normalized_enrolled,
        "dag_graph": reporting["dag_graph"],
    }
    return {
        "eligible_pool": eligible_pool,
        "plan": plan,
        "catalog": catalog,
        "reporting_ctx": {
            "G": G,
            "major_curriculum": major_curriculum,
            "remaining_before": remaining_before,
            "already_satisfied": already_satisfied,
            "completed": completed,
            "enrolled_set": enrolled_set,
            "failed_set": failed_set,
        },
    }


def generate_study_plan(
    major_id: str,
    completed_codes: List[str],
    failed_codes: Optional[List[str]] = None,
    enrolled_codes: Optional[List[str]] = None,
    units_per_semester: int = 3,
) -> Dict[str, Any]:
    db = SessionLocal()
    try:
        return build_eligible_pool_and_plan(
            db=db,
            major_id=major_id,
            completed_codes=completed_codes,
            failed_codes=failed_codes,
            enrolled_codes=enrolled_codes,
            units_per_semester=units_per_semester,
        )["plan"]
    finally:
        db.close()
