import { useEffect, useState } from 'react';
import Badge from '../components/Badge.jsx';
import Button from '../components/Button.jsx';
import { ServiceError } from '../components/States.jsx';
import { TopBar } from '../components/Shell.jsx';
import { api } from '../api/client.js';

const pct = (v) => (v == null ? '—' : `${(v * 100).toFixed(1)}%`);
const dec = (v) => (v == null ? '—' : v.toFixed(4));

function MetricBar({ value, tone = 'brand' }) {
  const width = Math.max(0, Math.min(100, (value ?? 0) * 100));
  return (
    <span className="bench-bar">
      <span className="bench-bar__track" aria-hidden="true">
        <span
          className={`bench-bar__fill ${tone === 'success' ? 'bench-bar__fill--success' : ''}`}
          style={{ width: `${width}%` }}
        />
      </span>
      <span>{dec(value)}</span>
    </span>
  );
}

const SPLIT_TABS = [
  { id: 'overall', label: 'Overall' },
  { id: 'zero_history', label: 'Zero-History (0 units)' },
  { id: 'sparse_history', label: 'Sparse-History (1–2 units)' },
  { id: 'unseen_units', label: 'Unseen Units (LOUO)' },
];

export default function BenchmarksPage() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [lastAction, setLastAction] = useState('load');
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [split, setSplit] = useState('overall');
  const [showCases, setShowCases] = useState(false);

  const load = async () => {
    setLastAction('load');
    setLoading(true);
    setError(null);
    try {
      const res = await api.fetchBenchmarks();
      setData(res);
    } catch (e) {
      setError(e);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleRerun = async () => {
    setLastAction('run');
    setRunning(true);
    setError(null);
    try {
      const res = await api.runBenchmarks(false);
      setData(res);
    } catch (e) {
      setError(e);
    } finally {
      setRunning(false);
    }
  };

  const rag = data?.rag_metrics;
  const rec = data?.recommender_metrics;
  const rfOverall = rec?.models?.find((m) => m.name.includes('Random Forest')) ?? rec?.models?.[0];
  const coldStartRows = rec?.cold_start_splits?.zero_history ?? [];
  const rfCold = coldStartRows.find((m) => m.name.includes('Random Forest')) ?? coldStartRows[0];
  const activeModels =
    split === 'overall' ? rec?.models ?? [] : rec?.cold_start_splits?.[split] ?? [];
  const edgeCases = (rag?.case_results ?? []).filter((c) => !c.passed || c.should_abstain);
  const pvrZero = rfOverall?.pvr === 0;

  return (
    <>
      <TopBar>Benchmarks</TopBar>
      <div className="content content--plan" style={{ display: 'flex', flexDirection: 'column', gap: 24 }}>
        <div className="row wrap gap-16" style={{ justifyContent: 'space-between' }}>
          <div>
            <h1 className="t-display-s">System Evaluation &amp; Benchmarks</h1>
            <div className="row wrap gap-8" style={{ marginTop: 6 }}>
              {data?.mode && (
                <Badge tone="brand">
                  {data.mode === 'full' ? 'Full LLM + RAG' : 'Retrieval-Only + RF'}
                </Badge>
              )}
              {data?.generated_at && (
                <span className="t-caption c-muted">
                  Updated {new Date(data.generated_at).toLocaleString()}
                </span>
              )}
            </div>
          </div>
          <Button variant="primary" size="m" onClick={handleRerun} disabled={running || loading}>
            {running ? 'Running Evaluation…' : 'Re-run Evaluation'}
          </Button>
        </div>

        {error && (
          <ServiceError
            error={error}
            onRetry={lastAction === 'run' ? handleRerun : load}
            what="The benchmark suite"
          />
        )}

        {loading && !data ? (
          <div className="card">
            <p className="t-body c-muted">Loading benchmark metrics…</p>
          </div>
        ) : (
          data && (
            <>
              <section className="stats" aria-label="Core benchmark KPIs">
                <div className="stat">
                  <span className="stat__label">RAG Hit Rate@3</span>
                  <strong className="stat__value">{pct(rag?.hit_rate_3)}</strong>
                  <span className="stat__sub">
                    MRR {dec(rag?.mrr)} · Hit@1 {pct(rag?.hit_rate_1)}
                  </span>
                </div>
                <div className="stat">
                  <span className="stat__label">Citation Validity</span>
                  <strong className="stat__value">{pct(rag?.citation_validity)}</strong>
                  <span className="stat__sub">
                    Key-Fact Recall {pct(rag?.key_fact_recall)} · Abstention F1 {pct(rag?.abstention_f1)}
                  </span>
                </div>
                <div className="stat">
                  <span className="stat__label">Prereq Violation Rate</span>
                  <strong className="stat__value">
                    {rfOverall ? `${rfOverall.pvr.toFixed(1)}%` : '—'}
                  </strong>
                  <span className="stat__sub">
                    {rfOverall ? (
                      <Badge tone={pvrZero ? 'success' : 'danger'}>
                        {pvrZero ? '0.0% Closed-World DAG' : 'Violations detected'}
                      </Badge>
                    ) : (
                      '—'
                    )}
                  </span>
                </div>
                <div className="stat">
                  <span className="stat__label">Cold-Start NDCG@3</span>
                  <strong className="stat__value">{dec(rfCold?.ndcg_3)}</strong>
                  <span className="stat__sub">
                    Zero-history Precision@3 {pct(rfCold?.precision_3)}
                  </span>
                </div>
              </section>

              <section className="card card--flush">
                <div className="card__head row wrap gap-8" style={{ justifyContent: 'space-between' }}>
                  <div>
                    <h2 className="t-h2">RAG Accuracy by Category</h2>
                    <p className="t-caption c-muted">
                      {rag?.num_cases ?? 0} golden queries across outlines, requisites, and unindexed abstention.
                    </p>
                  </div>
                  {edgeCases.length > 0 && (
                    <Button
                      variant="ghost"
                      size="s"
                      onClick={() => setShowCases((s) => !s)}
                      aria-expanded={showCases}
                    >
                      {showCases ? 'Hide edge cases' : `Inspect ${edgeCases.length} edge/abstention cases`}
                    </Button>
                  )}
                </div>
                <div className="bench-table-wrap">
                  <table className="bench-table">
                    <thead>
                      <tr>
                        <th>Category</th>
                        <th className="num">Passed</th>
                        <th className="num">Hit@3</th>
                        <th className="num">MRR</th>
                        <th className="num">Key-Fact Recall</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(rag?.by_category ?? []).map((row) => (
                        <tr key={row.category}>
                          <td>{row.category}</td>
                          <td className="num">
                            {row.passed}/{row.total}
                          </td>
                          <td className="num">{row.hit_rate_3 == null ? '—' : pct(row.hit_rate_3)}</td>
                          <td className="num">{row.mrr == null ? '—' : dec(row.mrr)}</td>
                          <td className="num">{pct(row.key_fact_recall)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {showCases && edgeCases.length > 0 && (
                  <div style={{ padding: '12px 16px', borderTop: '1px solid var(--color-border-default)' }}>
                    <p className="t-caption c-muted" style={{ marginBottom: 8 }}>
                      Failed &amp; Abstention Cases
                    </p>
                    <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
                      {edgeCases.map((c) => (
                        <li key={c.case_id} style={{ marginBottom: 4 }}>
                          <strong>{c.unit_code}</strong> ({c.category}) —{' '}
                          <Badge tone={c.passed ? 'success' : 'danger'}>
                            {c.passed ? 'Passed' : 'Failed'}
                          </Badge>{' '}
                          {c.question}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </section>

              <section className="card card--flush">
                <div className="card__head row wrap gap-16" style={{ justifyContent: 'space-between' }}>
                  <div>
                    <h2 className="t-h2">Recommender &amp; Cold-Start Comparison</h2>
                    <p className="t-caption c-muted">
                      DAG + Random Forest + Agent vs. DAG-Only Heuristic vs. Random ({rec?.num_cases ?? 0} cohorts).
                    </p>
                  </div>
                  <div className="row wrap gap-6" role="tablist" aria-label="Evaluation cohort">
                    {SPLIT_TABS.map((t) => (
                      <Button
                        key={t.id}
                        id={`bench-tab-${t.id}`}
                        role="tab"
                        aria-selected={split === t.id}
                        aria-controls="bench-cohort-panel"
                        variant={split === t.id ? 'primary' : 'ghost'}
                        size="s"
                        onClick={() => setSplit(t.id)}
                      >
                        {t.label}
                      </Button>
                    ))}
                  </div>
                </div>
                <div
                  id="bench-cohort-panel"
                  role="tabpanel"
                  aria-labelledby={`bench-tab-${split}`}
                  className="bench-table-wrap"
                >
                  <table className="bench-table">
                    <thead>
                      <tr>
                        <th>Model</th>
                        <th className="num">Prereq Violation</th>
                        <th className="num">Precision@3</th>
                        <th className="num">Recall@3</th>
                        <th>NDCG@3</th>
                        {split === 'overall' && <th className="num">Retake Priority</th>}
                      </tr>
                    </thead>
                    <tbody>
                      {activeModels.map((m) => (
                        <tr key={m.name}>
                          <td>
                            <strong>{m.name}</strong>
                          </td>
                          <td className="num">
                            <Badge tone={m.pvr === 0 ? 'success' : 'danger'}>
                              {m.pvr.toFixed(1)}%
                            </Badge>
                          </td>
                          <td className="num">{pct(m.precision_3)}</td>
                          <td className="num">{pct(m.recall_3)}</td>
                          <td>
                            <MetricBar
                              value={m.ndcg_3}
                              tone={m.name.includes('Random Forest') ? 'success' : 'brand'}
                            />
                          </td>
                          {split === 'overall' && (
                            <td className="num">
                              {m.retake_priority_rate == null ? '—' : pct(m.retake_priority_rate)}
                            </td>
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </>
          )
        )}
      </div>
    </>
  );
}
