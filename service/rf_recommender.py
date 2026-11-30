from __future__ import annotations

import csv
import json
import logging
import math
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import joblib
import networkx as nx
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from service.recommender import (
    CANONICAL_MAJORS,
    CS_CORE_CODES,
    ELECTIVE_UNIT_CODES,
    MAJOR_DISPLAY_NAMES,
    MAJOR_UNIT_CODES,
    generate_candidates,
)

DEFAULT_MODEL_PATH = Path(__file__).resolve().parent.parent / "models" / "rf_recommender.joblib"
COHORT_MEDIAN_GPA = 2.5

CATEGORY_TO_ID = {
    "elective": 0,
    "major": 1,
    "core": 2,
    "retake": 3,
}

GRADE_TO_NUMERIC = {
    "HD": 4.0,
    "D": 3.0,
    "C": 2.0,
    "P": 1.0,
    "N": 0.0,
    "F": 0.0,
    "FAIL": 0.0,
}

FEATURE_NAMES = [
    "is_retake",
    "category_id",
    "unlocks_count",
    "prereq_count",
    "prereq_avg_grade",
    "student_gpa",
    "completed_unit_count",
    "is_cold_start",
    "major_syllabus_similarity",
    "unit_level",
]

# Built-in Swinburne Bachelor of Computer Science offline curriculum metadata
# Used for trajectory training and standalone cold-start evaluation when DB is offline.
SWINBURNE_UNIT_CATALOG: Dict[str, Dict[str, Any]] = {
    "COS10004": {"name": "Computer Systems", "credit_points": 12.5, "text": "Digital logic, assembly, CPU architecture, memory, operating systems, hardware systems."},
    "COS10009": {"name": "Introduction to Programming", "credit_points": 12.5, "text": "Structured programming, variables, control flow, functions, arrays, algorithms, software fundamentals."},
    "COS10022": {"name": "Data Science Principles", "credit_points": 12.5, "text": "Data wrangling, exploratory data analysis, statistics, visualization, Python data science pipelines."},
    "COS10025": {"name": "Technology in an Indigenous Context Project", "credit_points": 12.5, "text": "Team project, ethical computing, Indigenous perspectives, human-centered technology design."},
    "COS10026": {"name": "Computing Technology Inquiry Project", "credit_points": 12.5, "text": "Web development, databases, agile teamwork, software project inquiry and deployment."},
    "TNE10006": {"name": "Networks and Switching", "credit_points": 12.5, "text": "TCP/IP networking, routing, switching, subnetting, Cisco network protocols and IoT connectivity."},
    "STA10003": {"name": "Foundations of Statistics", "credit_points": 12.5, "text": "Probability, hypothesis testing, regression, statistical inference, data distributions."},
    "MTH10013": {"name": "Linear Algebra and Applications", "credit_points": 12.5, "text": "Matrices, eigenvalues, vector spaces, linear transformations for machine learning and graphics."},
    "COS20007": {"name": "Object Oriented Programming", "credit_points": 12.5, "text": "Classes, inheritance, polymorphism, design patterns, unit testing, software engineering."},
    "COS20019": {"name": "Cloud Computing Architecture", "credit_points": 12.5, "text": "Cloud infrastructure, AWS, virtualization, containers, distributed microservices, DevOps."},
    "COS20031": {"name": "Database Design Project", "credit_points": 12.5, "text": "Relational database design, SQL, normalization, ER modeling, data persistence and project delivery."},
    "LAW20019": {"name": "Law of Commerce", "credit_points": 12.5, "text": "Commercial law, contracts, business regulation, intellectual property, legal compliance."},
    "MDA10018": {"name": "Content Creator Lab", "credit_points": 12.5, "text": "Digital content creation, media production, interactive storytelling, audience engagement."},
    "COS30018": {"name": "Intelligent Systems", "credit_points": 12.5, "text": "Artificial intelligence, search, knowledge representation, reasoning, neural networks, agents."},
    "COS30019": {"name": "Introduction to Artificial Intelligence", "credit_points": 12.5, "text": "AI problem solving, heuristic search, machine learning, logic, planning, intelligent agents."},
    "COS30049": {"name": "Computing Technology Innovation Project", "credit_points": 12.5, "text": "AI innovation project, full-stack prototyping, research-led engineering, deployment."},
    "COS30082": {"name": "Applied Machine Learning", "credit_points": 12.5, "text": "Supervised and unsupervised learning, deep learning, feature engineering, model evaluation."},
    "SWE30003": {"name": "Software Architectures and Design", "credit_points": 12.5, "text": "Architectural styles, microservices, modularity, quality attributes, scalable software design."},
    "TNE30009": {"name": "Network Security and Resilience", "credit_points": 12.5, "text": "Cryptography, firewalls, intrusion detection, penetration testing, secure IoT and network resilience."},
    "COS40003": {"name": "Concurrent Programming", "credit_points": 12.5, "text": "Threads, synchronization, parallel algorithms, distributed concurrency, lock-free programming."},
    "COS40005": {"name": "Computing Technology Project A", "credit_points": 12.5, "text": "Capstone engineering project, requirements, architecture, ethics, research and implementation."},
    "COS40006": {"name": "Computing Technology Project B", "credit_points": 12.5, "text": "Capstone delivery, verification, evaluation, final presentation and deployment."},
    "COS40007": {"name": "Artificial Intelligence Engineering", "credit_points": 12.5, "text": "Applied AI systems, computer vision, reinforcement learning, engineering optimization."},
}

SWINBURNE_PREREQS: List[Tuple[str, str, str]] = [
    ("COS10009", "COS20007", "AND"),
    ("COS10009", "COS20019", "AND"),
    ("COS10026", "COS20031", "AND"),
    ("COS20007", "COS30018", "AND"),
    ("COS10009", "COS30019", "AND"),
    ("COS20007", "COS30019", "AND"),
    ("COS20031", "COS30049", "AND"),
    ("COS20007", "COS30082", "AND"),
    ("COS10022", "COS30082", "OR"),
    ("STA10003", "COS30082", "OR"),
    ("COS20007", "SWE30003", "AND"),
    ("TNE10006", "TNE30009", "AND"),
    ("COS20007", "COS40003", "AND"),
    ("COS20031", "COS40005", "AND"),
    ("COS40005", "COS40006", "AND"),
    ("COS30019", "COS40007", "AND"),
    ("COS30082", "COS40007", "OR"),
]


def _mark_to_gpa(val: float) -> float:
    """Converts a 0-4 GPA or 0-100 mark to the Swinburne 4.0 GPA scale."""
    if val <= 4.0:
        return float(max(0.0, min(4.0, val)))
    if val >= 80.0:
        return 4.0
    if val >= 70.0:
        return 3.0
    if val >= 60.0:
        return 2.0
    if val >= 50.0:
        return 1.0
    return 0.0


def parse_numeric_grade(grade: Any) -> Optional[float]:
    """Converts letter or numeric grade to a 0.0-4.0 GPA float, or None if unavailable."""
    if grade is None or isinstance(grade, bool):
        return None
    if isinstance(grade, (int, float)):
        val = float(grade)
        return _mark_to_gpa(val) if math.isfinite(val) else None
    text = str(grade).strip().upper()
    if not text:
        return None
    if text in GRADE_TO_NUMERIC:
        return GRADE_TO_NUMERIC[text]
    try:
        val = float(text)
        return _mark_to_gpa(val) if math.isfinite(val) else None
    except ValueError:
        return None


def parse_unit_level(unit_code: str) -> int:
    """Parses unit level (1000, 2000, 3000, 4000) from a Swinburne unit code."""
    match = re.search(r"(\d)\d{4}", (unit_code or "").strip())
    if not match:
        return 1000
    level_digit = int(match.group(1))
    return max(1, min(4, level_digit)) * 1000


def build_offline_curriculum_graph(major_id: str) -> Tuple[nx.DiGraph, Dict[str, Dict[str, Any]], Set[str]]:
    """Builds the Swinburne prerequisite DAG and major curriculum without requiring PostgreSQL."""
    G = nx.DiGraph()
    for code, meta in SWINBURNE_UNIT_CATALOG.items():
        G.add_node(code, **meta)
    for prereq, dep, rule_type in SWINBURNE_PREREQS:
        if prereq in SWINBURNE_UNIT_CATALOG and dep in SWINBURNE_UNIT_CATALOG:
            G.add_edge(prereq, dep, rule_type=rule_type)

    major_key = (major_id or "artificial-intelligence").strip().lower()
    major_specific = MAJOR_UNIT_CODES.get(major_key, set())
    major_curriculum = (CS_CORE_CODES | major_specific | ELECTIVE_UNIT_CODES) & set(SWINBURNE_UNIT_CATALOG.keys())
    ancestors: Set[str] = set()
    for u in major_curriculum:
        if u in G:
            ancestors.update(nx.ancestors(G, u))
    major_curriculum.update(ancestors & set(SWINBURNE_UNIT_CATALOG.keys()))
    return G, SWINBURNE_UNIT_CATALOG, major_curriculum


def _build_grade_lookup(student_profile: Dict[str, Any]) -> Dict[str, float]:
    grades: Dict[str, float] = {}
    for item in student_profile.get("past_performance") or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("unit_code") or "").strip().upper()
        val = parse_numeric_grade(item.get("grade"))
        if code and val is not None:
            grades[code] = val
    return grades


def _compute_tfidf_similarity(
    query_text: str,
    candidate_text: str,
    vectorizer: Optional[TfidfVectorizer] = None,
) -> float:
    q = (query_text or "").strip()
    c = (candidate_text or "").strip()
    if not q or not c:
        return 0.0
    try:
        if vectorizer is not None:
            mat = vectorizer.transform([q, c])
        else:
            local_vec = TfidfVectorizer(stop_words="english")
            mat = local_vec.fit_transform([q, c])
        sim = float(cosine_similarity(mat[0:1], mat[1:2])[0, 0])
        return max(0.0, min(1.0, sim))
    except Exception:
        return 0.0


def extract_candidate_features(
    student_profile: Dict[str, Any],
    candidate: Dict[str, Any],
    syllabus_texts: Optional[Dict[str, str]] = None,
    vectorizer: Optional[TfidfVectorizer] = None,
) -> Dict[str, float]:
    """
    Computes the 10 domain-grounded numeric features for a (student_profile, candidate_unit) pair.
    """
    passed_units = [str(u).strip().upper() for u in (student_profile.get("passed_units") or []) if str(u).strip()]
    failed_units = {str(u).strip().upper() for u in (student_profile.get("failed_units") or []) if str(u).strip()}
    unit_code = str(candidate.get("unit_code") or candidate.get("code") or "").strip().upper()

    category = str(candidate.get("category") or "").strip().lower()
    is_retake = 1.0 if (category == "retake" or unit_code in failed_units) else 0.0
    if is_retake:
        category_id = float(CATEGORY_TO_ID["retake"])
    else:
        category_id = float(CATEGORY_TO_ID.get(category, 0))

    unlocks_count = float(candidate.get("unlocks_count", 0) or 0)
    prereqs_met = [str(p).strip().upper() for p in (candidate.get("prerequisites_met") or []) if str(p).strip()]
    prereq_count = float(candidate.get("prereq_count", len(prereqs_met)) or 0)

    grade_lookup = _build_grade_lookup(student_profile)
    prereq_grades = [grade_lookup[p] for p in prereqs_met if p in grade_lookup]
    prereq_avg_grade = float(np.mean(prereq_grades)) if prereq_grades else COHORT_MEDIAN_GPA

    raw_gpa = parse_numeric_grade(student_profile.get("gpa"))
    if raw_gpa is not None:
        student_gpa = raw_gpa
    elif grade_lookup:
        student_gpa = float(np.mean(list(grade_lookup.values())))
    else:
        student_gpa = COHORT_MEDIAN_GPA

    completed_unit_count = float(len(passed_units))
    is_cold_start = 1.0 if len(passed_units) <= 2 else 0.0

    texts = syllabus_texts or {k: v["text"] for k, v in SWINBURNE_UNIT_CATALOG.items()}
    major_id = str(student_profile.get("major") or student_profile.get("major_code") or "artificial-intelligence")
    major_label = MAJOR_DISPLAY_NAMES.get(major_id, major_id.replace("-", " "))
    high_scoring_codes = [
        c for c in passed_units if grade_lookup.get(c, COHORT_MEDIAN_GPA) >= COHORT_MEDIAN_GPA
    ]
    past_text = " ".join(texts.get(c, SWINBURNE_UNIT_CATALOG.get(c, {}).get("name", c)) for c in high_scoring_codes)
    query_text = f"{major_label} {past_text}".strip()
    cand_text = texts.get(unit_code) or candidate.get("description") or candidate.get("unit_name") or unit_code
    major_syllabus_similarity = _compute_tfidf_similarity(query_text, cand_text, vectorizer=vectorizer)

    unit_level = float(parse_unit_level(unit_code))

    return {
        "is_retake": is_retake,
        "category_id": category_id,
        "unlocks_count": unlocks_count,
        "prereq_count": prereq_count,
        "prereq_avg_grade": round(prereq_avg_grade, 4),
        "student_gpa": round(student_gpa, 4),
        "completed_unit_count": completed_unit_count,
        "is_cold_start": is_cold_start,
        "major_syllabus_similarity": round(major_syllabus_similarity, 6),
        "unit_level": unit_level,
    }


def _load_external_trajectories(external_data_path: Optional[str | Path]) -> List[Dict[str, Any]]:
    """Loads optional external enrollment trajectories (CSV or JSON) mapped to Swinburne schema."""
    if not external_data_path:
        return []
    path = Path(external_data_path)
    if not path.is_file():
        return []
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    if path.suffix.lower() == ".csv":
        rows: List[Dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                rows.append(dict(row))
        return rows
    return []


def _oracle_candidate_utility(
    candidate: Dict[str, Any],
    student_gpa: float,
    sim: float,
) -> float:
    """Domain-grounded ground-truth utility used to label realistic Swinburne trajectories."""
    cat = candidate["category"]
    cat_weight = {"retake": 100.0, "core": 35.0, "major": 25.0, "elective": 8.0}.get(cat, 0.0)
    unlocks = float(candidate.get("unlocks_count", 0)) * 9.0
    level = parse_unit_level(candidate["unit_code"])
    completed = float(candidate.get("_completed_count", 0))
    expected_level = 1000 if completed < 4 else (2000 if completed < 8 else 3000)
    level_penalty = abs(level - expected_level) / 1000.0 * 6.0
    # Students with lower GPA benefit slightly from avoiding heavy level jumps
    gpa_bonus = 4.0 if (student_gpa >= 3.0 and level >= 3000) else 0.0
    return cat_weight + unlocks + sim * 18.0 + gpa_bonus - level_penalty


def _generate_swinburne_training_rows(
    vectorizer: TfidfVectorizer,
    holdout_units: Optional[Set[str]] = None,
    seed: int = 42,
) -> Tuple[np.ndarray, np.ndarray]:
    """Generates realistic Swinburne enrollment trajectories across all 5 CS majors."""
    rng = np.random.default_rng(seed)
    holdout = {u.strip().upper() for u in (holdout_units or set())}
    syllabus_texts = {k: v["text"] for k, v in SWINBURNE_UNIT_CATALOG.items()}

    X_rows: List[List[float]] = []
    y_rows: List[int] = []

    for major_info in CANONICAL_MAJORS:
        major_id = major_info["id"]
        G, catalog, major_curriculum = build_offline_curriculum_graph(major_id)
        major_specific = MAJOR_UNIT_CODES.get(major_id, set())

        # Simulate 35 trajectories per major across cold-start and progressed states
        for _ in range(35):
            # Vary progression stage: ~40% cold-start (0-2 units), ~60% progressed
            stage_roll = float(rng.random())
            if stage_roll < 0.20:
                target_completed = 0
                gpa = None
            elif stage_roll < 0.45:
                target_completed = int(rng.integers(1, 3))
                gpa = float(rng.choice([1.2, 2.0, 3.0, 3.8]))
            else:
                target_completed = int(rng.integers(3, 10))
                gpa = float(rng.uniform(1.0, 4.0))

            completed: List[str] = []
            failed: List[str] = []
            past_perf: List[Dict[str, Any]] = []
            scheduled: Set[str] = set()

            for _step in range(target_completed):
                rem = major_curriculum - scheduled
                cands = generate_candidates(G, rem, scheduled)
                if not cands:
                    break
                # Bias progression toward core/major units
                weights = np.array([
                    3.0 if c in CS_CORE_CODES else (2.0 if c in major_specific else 1.0)
                    for c in cands
                ], dtype=float)
                weights /= weights.sum()
                chosen = str(rng.choice(cands, p=weights))
                scheduled.add(chosen)
                completed.append(chosen)
                grade_val = float(np.clip((gpa if gpa is not None else COHORT_MEDIAN_GPA) + rng.normal(0, 0.5), 0.0, 4.0))
                past_perf.append({"unit_code": chosen, "status": "passed", "grade": grade_val})

            # Occasionally inject a failed unit that is still eligible to retake
            if completed and rng.random() < 0.25:
                fail_cand = str(rng.choice(completed))
                if fail_cand not in failed:
                    completed.remove(fail_cand)
                    scheduled.discard(fail_cand)
                    failed.append(fail_cand)
                    past_perf = [p for p in past_perf if p["unit_code"] != fail_cand]
                    past_perf.append({"unit_code": fail_cand, "status": "retake", "grade": 0.0})

            remaining = (major_curriculum | set(failed)) - set(completed)
            eligible_codes = generate_candidates(G, remaining, set(completed))
            if len(eligible_codes) < 2:
                continue

            student_profile = {
                "major": major_id,
                "gpa": gpa,
                "passed_units": completed,
                "failed_units": failed,
                "past_performance": past_perf,
            }

            scored_cands: List[Tuple[str, Dict[str, float], float]] = []
            for code in eligible_codes:
                if code in holdout:
                    continue
                if code in failed:
                    cat = "retake"
                elif code in CS_CORE_CODES:
                    cat = "core"
                elif code in major_specific:
                    cat = "major"
                else:
                    cat = "elective"
                unlocks = len(nx.descendants(G, code) & remaining)
                prereqs_met = [p for p in G.predecessors(code) if p in scheduled]
                cand_dict = {
                    "unit_code": code,
                    "unit_name": catalog[code]["name"],
                    "category": cat,
                    "unlocks_count": unlocks,
                    "prerequisites_met": prereqs_met,
                    "_completed_count": len(completed),
                }
                feats = extract_candidate_features(
                    student_profile, cand_dict, syllabus_texts=syllabus_texts, vectorizer=vectorizer
                )
                util = _oracle_candidate_utility(
                    cand_dict,
                    feats["student_gpa"],
                    feats["major_syllabus_similarity"],
                )
                scored_cands.append((code, feats, util))

            if len(scored_cands) < 2:
                continue
            scored_cands.sort(key=lambda x: (-x[2], x[0]))
            top_k = min(3, max(1, len(scored_cands) // 2))
            for idx, (_code, feats, _util) in enumerate(scored_cands):
                X_rows.append([feats[name] for name in FEATURE_NAMES])
                y_rows.append(1 if idx < top_k else 0)

    return np.asarray(X_rows, dtype=float), np.asarray(y_rows, dtype=int)


def train_rf_model(
    artifact_path: Optional[str | Path] = None,
    external_data_path: Optional[str | Path] = None,
    holdout_units: Optional[Set[str]] = None,
    save: bool = True,
) -> Dict[str, Any]:
    """
    Trains the RandomForestClassifier + TF-IDF vectorizer on Swinburne enrollment
    trajectories (plus optional external CSV/JSON records) and saves to joblib.
    """
    target_path = Path(artifact_path) if artifact_path else DEFAULT_MODEL_PATH
    corpus = [
        f"{m['name']} {m['id'].replace('-', ' ')}" for m in CANONICAL_MAJORS
    ] + [f"{code} {meta['name']} {meta['text']}" for code, meta in SWINBURNE_UNIT_CATALOG.items()]

    vectorizer = TfidfVectorizer(stop_words="english")
    vectorizer.fit(corpus)

    X, y = _generate_swinburne_training_rows(vectorizer=vectorizer, holdout_units=holdout_units)

    external_rows = _load_external_trajectories(external_data_path)
    if external_rows:
        ext_X: List[List[float]] = []
        ext_y: List[int] = []
        for row in external_rows:
            if all(k in row for k in FEATURE_NAMES) and "label" in row:
                ext_X.append([float(row[k]) for k in FEATURE_NAMES])
                ext_y.append(int(row["label"]))
        if ext_X:
            X = np.vstack([X, np.asarray(ext_X, dtype=float)])
            y = np.concatenate([y, np.asarray(ext_y, dtype=int)])

    clf = RandomForestClassifier(
        n_estimators=200,
        max_depth=8,
        random_state=42,
        class_weight="balanced",
    )
    clf.fit(X, y)

    bundle = {
        "model": clf,
        "vectorizer": vectorizer,
        "feature_names": list(FEATURE_NAMES),
        "cohort_median_gpa": COHORT_MEDIAN_GPA,
    }
    if save:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target_path.with_suffix(f"{target_path.suffix}.tmp.{os.getpid()}")
        joblib.dump(bundle, tmp_path)
        os.replace(tmp_path, target_path)
        _MODEL_CACHE[target_path.resolve()] = bundle
    return bundle


_MODEL_CACHE: Dict[Path, Dict[str, Any]] = {}
logger = logging.getLogger(__name__)


def load_or_train_rf_model(model_path: Optional[str | Path] = None) -> Dict[str, Any]:
    """Loads and caches the persisted RF model artifact, auto-training if missing or corrupt."""
    path = (Path(model_path) if model_path else DEFAULT_MODEL_PATH).resolve()
    cached = _MODEL_CACHE.get(path)
    if cached is not None:
        return cached
    if path.is_file():
        try:
            bundle = joblib.load(path)
            _MODEL_CACHE[path] = bundle
            return bundle
        except Exception as exc:
            logger.warning("Failed to load RF artifact %s (%s); retraining.", path, exc)
    return train_rf_model(artifact_path=path, save=True)


def score_candidates(
    student_profile: Dict[str, Any],
    eligible_pool: Sequence[Dict[str, Any]],
    syllabus_texts: Optional[Dict[str, str]] = None,
    model_path: Optional[str | Path] = None,
    bundle: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Scores DAG-eligible candidates using the trained RandomForestClassifier.
    Returns calibrated rf_score, top_features explanation, and cold_start_mode flag.
    """
    passed_units = student_profile.get("passed_units") or []
    cold_start_mode = len(passed_units) <= 2

    if not eligible_pool:
        return {"ranked_candidates": [], "cold_start_mode": cold_start_mode}

    loaded = bundle or load_or_train_rf_model(model_path=model_path)
    clf: RandomForestClassifier = loaded["model"]
    vectorizer: TfidfVectorizer = loaded["vectorizer"]
    importances = getattr(clf, "feature_importances_", np.ones(len(FEATURE_NAMES)) / len(FEATURE_NAMES))

    feature_dicts: List[Dict[str, float]] = []
    X_list: List[List[float]] = []
    for cand in eligible_pool:
        feats = extract_candidate_features(
            student_profile=student_profile,
            candidate=cand,
            syllabus_texts=syllabus_texts,
            vectorizer=vectorizer,
        )
        feature_dicts.append(feats)
        X_list.append([feats[name] for name in FEATURE_NAMES])

    X = np.asarray(X_list, dtype=float)
    probs = clf.predict_proba(X)
    pos_idx = list(clf.classes_).index(1) if 1 in clf.classes_ else -1
    rf_scores = probs[:, pos_idx] if pos_idx >= 0 else np.zeros(len(eligible_pool))

    # Normalize feature magnitudes across candidates for local contribution ranking
    col_max = np.maximum(np.max(np.abs(X), axis=0), 1e-6)
    norm_X = X / col_max

    ranked_candidates: List[Dict[str, Any]] = []
    for cand, feats, prob, n_row in zip(eligible_pool, feature_dicts, rf_scores, norm_X):
        contrib = n_row * importances
        top_idx = np.argsort(-np.abs(contrib))[:3]
        top_features = [
            {
                "feature": FEATURE_NAMES[i],
                "value": round(float(feats[FEATURE_NAMES[i]]), 4),
                "contribution": round(float(contrib[i]), 4),
            }
            for i in top_idx
        ]
        enriched = dict(cand)
        enriched["rf_score"] = round(float(prob), 4)
        enriched["top_features"] = top_features
        enriched["cold_start_mode"] = cold_start_mode
        ranked_candidates.append(enriched)

    ranked_candidates.sort(
        key=lambda c: (-c["rf_score"], -float(c.get("heuristic_score", 0.0)), c.get("unit_code", ""))
    )
    return {
        "ranked_candidates": ranked_candidates,
        "cold_start_mode": cold_start_mode,
    }
