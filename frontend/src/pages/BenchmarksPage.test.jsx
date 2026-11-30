import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import BenchmarksPage from './BenchmarksPage.jsx';
import { api } from '../api/client.js';

vi.mock('../api/client.js', async (orig) => ({
  ...(await orig()),
  api: {
    fetchBenchmarks: vi.fn(),
    runBenchmarks: vi.fn(),
  },
}));

const SAMPLE_DATA = {
  generated_at: '2026-11-30T15:00:00+00:00',
  mode: 'retrieval_only',
  rag_metrics: {
    num_cases: 28,
    hit_rate_1: 0.9565,
    hit_rate_3: 1.0,
    hit_rate_5: 1.0,
    mrr: 0.971,
    key_fact_recall: 1.0,
    citation_validity: 1.0,
    abstention_f1: 1.0,
    by_category: [
      { category: 'Prerequisites', total: 10, passed: 10, pass_rate: 1.0, hit_rate_3: 1.0, mrr: 1.0, key_fact_recall: 1.0 },
      { category: 'Assessments', total: 5, passed: 5, pass_rate: 1.0, hit_rate_3: 1.0, mrr: 0.9333, key_fact_recall: 1.0 },
      { category: 'Unindexed Abstention', total: 5, passed: 5, pass_rate: 1.0, hit_rate_3: null, mrr: null, key_fact_recall: 1.0 },
    ],
    case_results: [
      { case_id: 'rag_abs_swe20004', category: 'Unindexed Abstention', unit_code: 'SWE20004', question: 'What are the prerequisites for SWE20004?', passed: true, should_abstain: true },
    ],
  },
  recommender_metrics: {
    num_cases: 25,
    models: [
      { name: 'DAG + Random Forest + Agent', num_cases: 25, pvr: 0.0, precision_3: 0.88, recall_3: 0.88, ndcg_3: 0.882, hit_rate_3: 1.0, retake_priority_rate: 1.0 },
      { name: 'DAG-Only Heuristic', num_cases: 25, pvr: 0.0, precision_3: 0.7333, recall_3: 0.7333, ndcg_3: 0.7812, hit_rate_3: 1.0, retake_priority_rate: 1.0 },
      { name: 'Random', num_cases: 25, pvr: 53.33, precision_3: 0.1333, recall_3: 0.1333, ndcg_3: 0.1318, hit_rate_3: 0.36, retake_priority_rate: 0.2 },
    ],
    cold_start_splits: {
      zero_history: [
        { name: 'DAG + Random Forest + Agent', num_cases: 5, pvr: 0.0, precision_3: 0.9333, recall_3: 0.9333, ndcg_3: 0.9531 },
      ],
      sparse_history: [
        { name: 'DAG + Random Forest + Agent', num_cases: 6, pvr: 0.0, precision_3: 0.9444, recall_3: 0.9444, ndcg_3: 0.9704 },
      ],
      unseen_units: [
        { name: 'DAG + Random Forest + Agent', num_cases: 4, pvr: 0.0, precision_3: 0.8333, recall_3: 0.8333, ndcg_3: 0.8816 },
      ],
    },
  },
};

describe('BenchmarksPage', () => {
  beforeEach(() => {
    api.fetchBenchmarks.mockResolvedValue(SAMPLE_DATA);
    api.runBenchmarks.mockResolvedValue({ ...SAMPLE_DATA, generated_at: '2026-11-30T15:05:00+00:00' });
  });

  afterEach(() => {
    vi.resetAllMocks();
  });

  it('renders KPI cards, RAG category table, and recommender model comparison', async () => {
    render(<BenchmarksPage />);
    expect(await screen.findByRole('heading', { name: /System Evaluation & Benchmarks/i })).toBeInTheDocument();
    expect(screen.getByText('RAG Hit Rate@3')).toBeInTheDocument();
    expect(screen.getByText('Citation Validity')).toBeInTheDocument();
    expect(screen.getByText('Prereq Violation Rate')).toBeInTheDocument();
    expect(screen.getByText('Cold-Start NDCG@3')).toBeInTheDocument();
    expect(screen.getByText('0.9531')).toBeInTheDocument();

    expect(screen.getByText('Prerequisites')).toBeInTheDocument();
    expect(screen.getByText('Assessments')).toBeInTheDocument();
    expect(screen.getByText('DAG + Random Forest + Agent')).toBeInTheDocument();
    expect(screen.getByText('DAG-Only Heuristic')).toBeInTheDocument();
  });

  it('switches cold-start cohort tabs and triggers Re-run Evaluation', async () => {
    const user = userEvent.setup();
    render(<BenchmarksPage />);
    await screen.findByText('DAG + Random Forest + Agent');

    await user.click(screen.getByRole('tab', { name: /Sparse-History/i }));
    expect(screen.getByText('0.9704')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Re-run Evaluation' }));
    expect(api.runBenchmarks).toHaveBeenCalledWith(false);

    await user.click(screen.getByRole('button', { name: /Inspect 1 edge\/abstention cases/i }));
    expect(screen.getByText(/What are the prerequisites for SWE20004\?/)).toBeInTheDocument();
  });

  it('shows service error and retries failed fetch', async () => {
    api.fetchBenchmarks.mockRejectedValueOnce({ status: 503, message: 'Unavailable' });
    const user = userEvent.setup();
    render(<BenchmarksPage />);
    expect(await screen.findByRole('alert')).toBeInTheDocument();

    api.fetchBenchmarks.mockResolvedValueOnce(SAMPLE_DATA);
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('DAG + Random Forest + Agent')).toBeInTheDocument();
  });
});
