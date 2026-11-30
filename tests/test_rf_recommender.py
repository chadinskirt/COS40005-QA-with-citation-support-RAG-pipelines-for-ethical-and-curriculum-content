import tempfile
import unittest
from pathlib import Path

from service.evaluate_cold_start import run_cold_start_evaluation
from service.rf_recommender import (
    COHORT_MEDIAN_GPA,
    FEATURE_NAMES,
    extract_candidate_features,
    score_candidates,
    train_rf_model,
)


class RandomForestRecommenderTests(unittest.TestCase):
    def test_extract_candidate_features_cold_start_imputation(self):
        student = {
            "major": "artificial-intelligence",
            "gpa": None,
            "passed_units": [],
            "failed_units": [],
            "past_performance": [],
        }
        candidate = {
            "unit_code": "COS10009",
            "unit_name": "Introduction to Programming",
            "category": "core",
            "unlocks_count": 4,
            "prerequisites_met": [],
            "description": "Structured programming and algorithms fundamentals.",
        }
        feats = extract_candidate_features(student, candidate)
        self.assertEqual(set(feats.keys()), set(FEATURE_NAMES))
        self.assertEqual(feats["is_cold_start"], 1.0)
        self.assertEqual(feats["completed_unit_count"], 0.0)
        self.assertEqual(feats["student_gpa"], COHORT_MEDIAN_GPA)
        self.assertEqual(feats["prereq_avg_grade"], COHORT_MEDIAN_GPA)
        self.assertEqual(feats["category_id"], 2.0)
        self.assertEqual(feats["unit_level"], 1000.0)
        self.assertGreaterEqual(feats["major_syllabus_similarity"], 0.0)

    def test_train_and_score_candidates_persists_and_ranks(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            model_path = Path(tmp_dir) / "rf_test.joblib"
            bundle = train_rf_model(artifact_path=model_path, save=True)
            self.assertTrue(model_path.is_file())
            self.assertIn("model", bundle)

            student = {
                "major": "artificial-intelligence",
                "gpa": None,
                "passed_units": [],
                "failed_units": [],
                "past_performance": [],
            }
            pool = [
                {
                    "unit_code": "STA10003",
                    "unit_name": "Foundations of Statistics",
                    "category": "elective",
                    "unlocks_count": 1,
                    "prerequisites_met": [],
                    "heuristic_score": 15.0,
                },
                {
                    "unit_code": "COS10009",
                    "unit_name": "Introduction to Programming",
                    "category": "core",
                    "unlocks_count": 5,
                    "prerequisites_met": [],
                    "heuristic_score": 70.0,
                },
            ]
            result = score_candidates(student, pool, model_path=model_path)
            self.assertTrue(result["cold_start_mode"])
            ranked = result["ranked_candidates"]
            self.assertEqual(len(ranked), 2)
            self.assertEqual(ranked[0]["unit_code"], "COS10009")
            self.assertGreaterEqual(ranked[0]["rf_score"], 0.0)
            self.assertLessEqual(ranked[0]["rf_score"], 1.0)
            self.assertEqual(len(ranked[0]["top_features"]), 3)

    def test_cold_start_benchmark_zero_violations_and_beats_baselines(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            bench_path = Path(tmp_dir) / "bench.json"
            report = run_cold_start_evaluation(
                benchmark_path=bench_path,
                regenerate=True,
                save_model=False,
            )
            self.assertTrue(bench_path.is_file())
            overall = report["overall"]
            self.assertEqual(overall["DAG+RF+Agent"]["violation_rate_pct"], 0.0)
            self.assertEqual(overall["DAG-Only"]["violation_rate_pct"], 0.0)
            self.assertGreater(overall["Random"]["violation_rate_pct"], 0.0)
            self.assertGreater(
                overall["DAG+RF+Agent"]["ndcg_at_3"],
                overall["Random"]["ndcg_at_3"],
            )
            self.assertGreaterEqual(
                overall["DAG+RF+Agent"]["ndcg_at_3"],
                overall["DAG-Only"]["ndcg_at_3"],
            )


if __name__ == "__main__":
    unittest.main()
