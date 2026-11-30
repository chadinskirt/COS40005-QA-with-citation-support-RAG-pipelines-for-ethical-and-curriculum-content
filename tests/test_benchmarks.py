import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

if "pgvector.sqlalchemy" not in sys.modules:
    from sqlalchemy.types import UserDefinedType
    from sqlalchemy import literal

    class _FakeVector(UserDefinedType):
        def __init__(self, *args, **kwargs):
            pass

        class comparator_factory(UserDefinedType.Comparator):
            def l2_distance(self, other):
                return literal(0.5)

    pgvector_mod = types.ModuleType("pgvector")
    pgvector_sa = types.ModuleType("pgvector.sqlalchemy")
    pgvector_sa.Vector = _FakeVector
    sys.modules.setdefault("pgvector", pgvector_mod)
    sys.modules.setdefault("pgvector.sqlalchemy", pgvector_sa)

if "sentence_transformers" not in sys.modules:
    st_mod = types.ModuleType("sentence_transformers")
    st_mod.SentenceTransformer = MagicMock
    sys.modules["sentence_transformers"] = st_mod

from fastapi.testclient import TestClient

from backend.main import BenchmarkRunRequest, app
from service.evaluate_cold_start import _ndcg_at_k
from service.evaluate_rag import (
    compute_abstention_f1,
    compute_citation_validity_rate,
    compute_hit_rate_at_k,
    compute_key_fact_recall,
    compute_mrr,
)
from service.evaluate_recommender import compute_hit_rate_at_3, compute_pvr
from service.run_benchmarks import run_all_benchmarks


class BenchmarkSuiteTests(unittest.TestCase):
    def test_rag_metric_formulas(self):
        ranks = [1, 3, None, 2]
        self.assertEqual(compute_hit_rate_at_k(ranks, 1), 0.25)
        self.assertEqual(compute_hit_rate_at_k(ranks, 3), 0.75)
        self.assertAlmostEqual(compute_mrr(ranks), (1.0 + 1 / 3 + 0.0 + 0.5) / 4, places=4)

        self.assertEqual(
            compute_key_fact_recall(["COS20007", "150 Credit Points"], "Requires COS20007 and 150 Credit Points."),
            1.0,
        )
        self.assertEqual(
            compute_key_fact_recall(["COS20007", "MISSING"], "Requires COS20007."),
            0.5,
        )

        cits = [{"index": 1, "content": "A"}, {"index": 2, "content": "B"}]
        self.assertEqual(compute_citation_validity_rate("See [1] and [2].", cits), 1.0)
        self.assertEqual(compute_citation_validity_rate("See [1] and [3].", cits), 0.5)
        self.assertEqual(compute_citation_validity_rate("Uncited answer.", cits), 0.0)
        self.assertIsNone(compute_citation_validity_rate(None, []))

        abs_f1 = compute_abstention_f1([True, False, True, False], [True, False, False, False])
        self.assertEqual(abs_f1["recall"], 1.0)
        self.assertEqual(abs_f1["precision"], 0.5)

    def test_recommender_metric_formulas(self):
        self.assertEqual(compute_pvr(["COS10009", "COS20007"], {"COS10009"}), 0.5)
        self.assertEqual(compute_pvr(["COS10009"], {"COS10009"}), 0.0)
        self.assertEqual(compute_hit_rate_at_3(["STA10003", "COS10009", "COS10004"], {"COS10009"}), 1.0)
        self.assertAlmostEqual(_ndcg_at_k(["COS10009", "COS10004", "STA10003"], {"COS10009", "COS10004", "STA10003"}, 3), 1.0)

    def test_run_all_benchmarks_retrieval_only_exports_reports(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            out_dir = Path(tmp_dir)
            metrics = run_all_benchmarks(
                full_rag=False,
                output_dir=out_dir,
                export=True,
                rag_eval_path=out_dir / "rag_eval_set.json",
                rec_eval_path=out_dir / "recommender_eval_set.json",
            )

            self.assertEqual(metrics["recommender"]["overall"]["DAG+RF+Agent"]["pvr_pct"], 0.0)
            self.assertGreaterEqual(metrics["rag"]["hit_rate_at_3"], 0.9)
            self.assertEqual(metrics["rag"]["abstention_f1"], 1.0)

            json_path = out_dir / "latest_metrics.json"
            md_path = out_dir / "BENCHMARK_REPORT.md"
            self.assertTrue(json_path.is_file())
            self.assertTrue(md_path.is_file())
            loaded = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertIn("rag", loaded)
            self.assertIn("recommender", loaded)

    def test_benchmark_api_endpoints_get_and_post(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            out_dir = Path(tmp_dir)
            raw = run_all_benchmarks(
                full_rag=False,
                output_dir=out_dir,
                export=True,
                rag_eval_path=out_dir / "rag_eval_set.json",
                rec_eval_path=out_dir / "recommender_eval_set.json",
            )
            client = TestClient(app)

            with patch("backend.main.load_or_run_benchmarks") as mock_load:
                from service.run_benchmarks import format_benchmarks_payload

                mock_load.return_value = format_benchmarks_payload(raw)
                resp = client.get("/api/benchmarks")
                self.assertEqual(resp.status_code, 200)
                body = resp.json()
                self.assertIn("rag_metrics", body)
                self.assertIn("recommender_metrics", body)
                self.assertGreaterEqual(len(body["rag_metrics"]["by_category"]), 3)
                self.assertEqual(body["recommender_metrics"]["models"][0]["pvr"], 0.0)

            with patch("backend.main.run_all_benchmarks", return_value=raw) as mock_run:
                resp = client.post("/api/benchmarks/run", json={"full_llm": False})
                self.assertEqual(resp.status_code, 200)
                mock_run.assert_called_once_with(full_rag=False, export=True)
                self.assertEqual(resp.json()["mode"], "retrieval_only")


if __name__ == "__main__":
    unittest.main()
