# Academic Advising Portal — Unified Benchmark Report

- **Generated (UTC):** 2026-11-30T15:14:13.410283+00:00
- **RAG Mode:** `retrieval_only` (28 cases)
- **Recommender Cases:** 25

## 1. RAG Accuracy Benchmark

| Metric | Value |
| --- | ---: |
| Hit Rate@1 | 0.9565 |
| Hit Rate@3 | 1.0000 |
| Hit Rate@5 | 1.0000 |
| MRR | 0.9710 |
| Key-Fact Recall | 1.0000 |
| Citation Validity Rate | 1.0000 |
| Abstention Precision | 1.0000 |
| Abstention Recall | 1.0000 |
| Abstention F1 | 1.0000 |

## 2. Recommendation Logic Benchmark (Overall)

| Method | PVR % | Precision@3 | Recall@3 | NDCG@3 | Hit Rate@3 | Retake Priority | 4-Unit Top-3 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Random | 53.33% | 0.1333 | 0.1333 | 0.1318 | 0.3600 | 0.2000 | 0.0000 |
| DAG-Only | 0.00% | 0.7333 | 0.7333 | 0.7812 | 1.0000 | 1.0000 | 0.6667 |
| DAG+RF+Agent | 0.00% | 0.8933 | 0.8933 | 0.9057 | 1.0000 | 1.0000 | 0.8333 |

## 3. Cold-Start & Unseen-Unit Splits (DAG+RF+Agent vs DAG-Only)

| Split | Method | PVR % | Precision@3 | Recall@3 | NDCG@3 |
| --- | --- | ---: | ---: | ---: | ---: |
| cold_start | DAG-Only | 0.00% | 0.7963 | 0.7963 | 0.8498 |
| cold_start | DAG+RF+Agent | 0.00% | 0.9259 | 0.9259 | 0.9314 |
| unseen_unit | DAG-Only | 0.00% | 0.8333 | 0.8333 | 0.8673 |
| unseen_unit | DAG+RF+Agent | 0.00% | 0.9167 | 0.9167 | 0.9260 |
