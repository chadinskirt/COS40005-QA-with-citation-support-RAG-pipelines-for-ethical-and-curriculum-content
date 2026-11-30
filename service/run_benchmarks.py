from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from service.evaluate_rag import run_rag_evaluation
from service.evaluate_recommender import run_recommender_evaluation

BENCHMARKS_OUT_DIR = Path(__file__).resolve().parent.parent / "benchmarks"
LATEST_METRICS_PATH = BENCHMARKS_OUT_DIR / "latest_metrics.json"
BENCHMARK_REPORT_PATH = BENCHMARKS_OUT_DIR / "BENCHMARK_REPORT.md"


def _render_markdown_report(metrics: Dict[str, Any]) -> str:
    rag = metrics["rag"]
    rec = metrics["recommender"]
    lines = [
        "# Academic Advising Portal — Unified Benchmark Report",
        "",
        f"- **Generated (UTC):** {metrics['timestamp_utc']}",
        f"- **RAG Mode:** `{rag['mode']}` ({rag['num_cases']} cases)",
        f"- **Recommender Cases:** {rec['num_cases']}",
        "",
        "## 1. RAG Accuracy Benchmark",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| Hit Rate@1 | {rag['hit_rate_at_1']:.4f} |",
        f"| Hit Rate@3 | {rag['hit_rate_at_3']:.4f} |",
        f"| Hit Rate@5 | {rag['hit_rate_at_5']:.4f} |",
        f"| MRR | {rag['mrr']:.4f} |",
        f"| Key-Fact Recall | {rag['key_fact_recall']:.4f} |",
        f"| Citation Validity Rate | {rag['citation_validity_rate']:.4f} |",
        f"| Abstention Precision | {rag['abstention_precision']:.4f} |",
        f"| Abstention Recall | {rag['abstention_recall']:.4f} |",
        f"| Abstention F1 | {rag['abstention_f1']:.4f} |",
        "",
        "## 2. Recommendation Logic Benchmark (Overall)",
        "",
        "| Method | PVR % | Precision@3 | Recall@3 | NDCG@3 | Hit Rate@3 | Retake Priority | 4-Unit Top-3 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for method, m in rec["overall"].items():
        ov = f"{m['overload_top3_alignment']:.4f}" if m["overload_top3_alignment"] is not None else "n/a"
        rt = f"{m['retake_priority_rate']:.4f}" if m["retake_priority_rate"] is not None else "n/a"
        lines.append(
            f"| {method} | {m['pvr_pct']:.2f}% | {m['precision_at_3']:.4f} | "
            f"{m['recall_at_3']:.4f} | {m['ndcg_at_3']:.4f} | {m['hit_rate_at_3']:.4f} | "
            f"{rt} | {ov} |"
        )

    lines.extend(["", "## 3. Cold-Start & Unseen-Unit Splits (DAG+RF+Agent vs DAG-Only)", ""])
    lines.append("| Split | Method | PVR % | Precision@3 | Recall@3 | NDCG@3 |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: |")
    for split in ("cold_start", "unseen_unit"):
        for method in ("DAG-Only", "DAG+RF+Agent"):
            m = rec[split][method]
            lines.append(
                f"| {split} | {method} | {m['pvr_pct']:.2f}% | "
                f"{m['precision_at_3']:.4f} | {m['recall_at_3']:.4f} | {m['ndcg_at_3']:.4f} |"
            )
    lines.append("")
    return "\n".join(lines)


def run_all_benchmarks(
    full_rag: bool = False,
    output_dir: Optional[str | Path] = None,
    export: bool = True,
    rag_eval_path: Optional[str | Path] = None,
    rec_eval_path: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """Runs both RAG and Recommender benchmarks, enforces PVR == 0%, and exports reports."""
    rag_metrics = run_rag_evaluation(eval_path=rag_eval_path, full_mode=full_rag)
    rec_metrics = run_recommender_evaluation(eval_path=rec_eval_path, save_model=False)

    if rec_metrics["overall"]["DAG+RF+Agent"]["pvr_pct"] != 0.0:
        raise AssertionError("DAG+RF+Agent Prerequisite Violation Rate must be 0.0%.")

    combined = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "rag": rag_metrics,
        "recommender": rec_metrics,
    }

    if export:
        out_dir = Path(output_dir) if output_dir else BENCHMARKS_OUT_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "latest_metrics.json").write_text(
            json.dumps(combined, indent=2), encoding="utf-8"
        )
        (out_dir / "BENCHMARK_REPORT.md").write_text(
            _render_markdown_report(combined), encoding="utf-8"
        )
    return combined


_MODEL_LABELS = (
    ("DAG+RF+Agent", "DAG + Random Forest + Agent"),
    ("DAG-Only", "DAG-Only Heuristic"),
    ("Random", "Random"),
)


def _normalize_model_row(display_name: str, row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "name": display_name,
        "num_cases": row.get("num_cases", 0),
        "pvr": row.get("pvr_pct", 0.0),
        "precision_3": row.get("precision_at_3", 0.0),
        "recall_3": row.get("recall_at_3", 0.0),
        "ndcg_3": row.get("ndcg_at_3", 0.0),
        "hit_rate_3": row.get("hit_rate_at_3", 0.0),
        "retake_priority_rate": row.get("retake_priority_rate"),
        "top_3_alignment": row.get("overload_top3_alignment"),
    }


def format_benchmarks_payload(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Normalizes raw benchmark metrics into the /api/benchmarks JSON contract."""
    rag = raw.get("rag") or {}
    rec = raw.get("recommender") or {}
    overall = rec.get("overall") or {}

    def _split_rows(split_key: str) -> list[Dict[str, Any]]:
        split_data = rec.get(split_key) or {}
        return [
            _normalize_model_row(label, split_data[key])
            for key, label in _MODEL_LABELS
            if key in split_data
        ]

    return {
        "generated_at": raw.get("timestamp_utc"),
        "mode": rag.get("mode", "retrieval_only"),
        "rag_metrics": {
            "num_cases": rag.get("num_cases", 0),
            "hit_rate_1": rag.get("hit_rate_at_1", 0.0),
            "hit_rate_3": rag.get("hit_rate_at_3", 0.0),
            "hit_rate_5": rag.get("hit_rate_at_5", 0.0),
            "mrr": rag.get("mrr", 0.0),
            "key_fact_recall": rag.get("key_fact_recall", 0.0),
            "citation_validity": rag.get("citation_validity_rate", 0.0),
            "abstention_f1": rag.get("abstention_f1", 0.0),
            "by_category": rag.get("by_category") or [],
            "case_results": rag.get("case_results") or [],
        },
        "recommender_metrics": {
            "num_cases": rec.get("num_cases", 0),
            "models": [
                _normalize_model_row(label, overall[key])
                for key, label in _MODEL_LABELS
                if key in overall
            ],
            "cold_start_splits": {
                "zero_history": _split_rows("zero_history"),
                "sparse_history": _split_rows("sparse_history"),
                "unseen_units": _split_rows("unseen_unit"),
            },
        },
    }


def load_or_run_benchmarks(metrics_path: Optional[str | Path] = None) -> Dict[str, Any]:
    """Loads benchmarks/latest_metrics.json, auto-running retrieval-only if missing or incomplete."""
    path = Path(metrics_path) if metrics_path else LATEST_METRICS_PATH
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if "rag" in raw and "recommender" in raw and "by_category" in raw["rag"]:
                return format_benchmarks_payload(raw)
        except Exception:
            pass
    raw = run_all_benchmarks(full_rag=False, output_dir=path.parent, export=True)
    return format_benchmarks_payload(raw)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run unified RAG + Recommender benchmark suite.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--retrieval-only", action="store_true", help="Fast retrieval-only RAG evaluation (default).")
    group.add_argument("--full", action="store_true", help="Full end-to-end Ollama RAG evaluation.")
    args = parser.parse_args()

    metrics = run_all_benchmarks(full_rag=bool(args.full), export=True)
    rag = metrics["rag"]
    rec = metrics["recommender"]

    print(f"\n=== RAG Benchmark ({rag['mode']}, {rag['num_cases']} cases) ===")
    print(
        f"Hit@1={rag['hit_rate_at_1']:.4f} | Hit@3={rag['hit_rate_at_3']:.4f} | "
        f"Hit@5={rag['hit_rate_at_5']:.4f} | MRR={rag['mrr']:.4f} | "
        f"FactRecall={rag['key_fact_recall']:.4f} | CitValid={rag['citation_validity_rate']:.4f} | "
        f"AbstainF1={rag['abstention_f1']:.4f}"
    )

    print(f"\n=== Recommender Benchmark ({rec['num_cases']} cases) ===")
    print(f"{'Method':<14} | {'PVR %':>6} | {'P@3':>6} | {'R@3':>6} | {'NDCG@3':>6} | {'Hit@3':>6} | {'Retake':>6}")
    print("-" * 68)
    for method, m in rec["overall"].items():
        rt = f"{m['retake_priority_rate']:.4f}" if m["retake_priority_rate"] is not None else "n/a"
        print(
            f"{method:<14} | {m['pvr_pct']:>5.2f}% | {m['precision_at_3']:>6.4f} | "
            f"{m['recall_at_3']:>6.4f} | {m['ndcg_at_3']:>6.4f} | {m['hit_rate_at_3']:>6.4f} | "
            f"{rt:>6}"
        )
    print(f"\nExported -> {LATEST_METRICS_PATH} and {BENCHMARK_REPORT_PATH}")


if __name__ == "__main__":
    main()
