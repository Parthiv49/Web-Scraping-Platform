/**
 * ScrapingProgress.jsx  (v2 — depth-aware progress reporting)
 */

import React, { useState } from 'react';

// ─── Depth color palette (matches MultiDepthWizard) ──────────────────────────
const DEPTH_COLORS = ['#6366f1', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6'];
const DEPTH_LABELS = ['List Page', 'Detail Page', 'Sub-detail', 'Level 4', 'Level 5'];

// ─── Helper: compute per-depth breakdown from results ─────────────────────────
function buildDepthBreakdown(results) {
  if (!results || !results.data) return [];

  const byDepth = {};
  for (const item of results.data) {
    const d = item.depth ?? 0;
    byDepth[d] = (byDepth[d] || 0) + 1;
  }

  return Object.entries(byDepth)
    .sort(([a], [b]) => Number(a) - Number(b))
    .map(([depth, count]) => ({ depth: Number(depth), count }));
}

// ─── Sub-component: Per-depth progress bar ─────────────────────────────────────
function DepthBreakdown({ results, currentDepth, totalItems }) {
  const breakdown = buildDepthBreakdown(results);
  if (breakdown.length === 0) return null;

  return (
    <div style={{ marginTop: 20 }}>
      <div style={{
        fontSize: 12, fontWeight: 700, textTransform: 'uppercase',
        letterSpacing: '0.06em', color: '#64748b', marginBottom: 10
      }}>
        Depth Breakdown
      </div>
      {breakdown.map(({ depth, count }) => {
        const pct = totalItems > 0 ? Math.round((count / totalItems) * 100) : 0;
        const color = DEPTH_COLORS[depth] || '#94a3b8';
        const label = DEPTH_LABELS[depth] || `Depth ${depth}`;
        const isActive = depth === currentDepth;

        return (
          <div key={depth} style={{ marginBottom: 10 }}>
            <div style={{
              display: 'flex', justifyContent: 'space-between',
              alignItems: 'center', marginBottom: 4
            }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{
                  width: 8, height: 8, borderRadius: '50%',
                  background: color, display: 'inline-block',
                  boxShadow: isActive ? `0 0 8px ${color}` : 'none',
                  animation: isActive ? 'pulse-dot 1.4s infinite' : 'none',
                }} />
                <span style={{
                  fontSize: 13, color: isActive ? '#f1f5f9' : '#94a3b8',
                  fontWeight: isActive ? 600 : 400
                }}>
                  {label}
                  {isActive && <span style={{
                    marginLeft: 6, fontSize: 10,
                    background: color, color: '#fff', padding: '1px 6px',
                    borderRadius: 4
                  }}>active</span>}
                </span>
              </div>
              <span style={{ fontSize: 12, color: '#64748b' }}>
                {count} item{count !== 1 ? 's' : ''} ({pct}%)
              </span>
            </div>
            <div style={{ height: 5, background: '#1e293b', borderRadius: 3, overflow: 'hidden' }}>
              <div style={{
                height: '100%',
                width: `${pct}%`,
                background: color,
                borderRadius: 3,
                transition: 'width 0.6s ease',
              }} />
            </div>
          </div>
        );
      })}
    </div>
  );
}

// ─── Sub-component: Live stats grid ───────────────────────────────────────────
function StatsGrid({ job }) {
  const meta = job.results?.metadata || {};

  const stats = [
    {
      value: job.total_items || meta.total_items || 0,
      label: 'Items Scraped',
      color: '#6366f1',
    },
    {
      value: job.results?.pages_processed || meta.pages_processed || '-',
      label: 'Pages Processed',
      color: '#10b981',
    },
    {
      value: job.results?.dedup_skipped ?? meta.dedup_skipped ?? '-',
      label: 'Duplicates Skipped',
      color: '#f59e0b',
    },
    {
      value: job.results?.retry_count ?? meta.retry_count ?? '-',
      label: 'Items Retried',
      color: '#ef4444',
    },
  ];

  return (
    <div style={{
      display: 'grid',
      gridTemplateColumns: 'repeat(auto-fit, minmax(120px, 1fr))',
      gap: 12,
      marginTop: 20,
    }}>
      {stats.map((s) => (
        <div key={s.label} className="stat-card" style={{
          background: '#1e293b',
          border: '1px solid #334155',
          borderRadius: 10,
          padding: '12px 14px',
          textAlign: 'center',
        }}>
          <div style={{ fontSize: 22, fontWeight: 700, color: s.color }}>
            {s.value}
          </div>
          <div style={{ fontSize: 11, color: '#64748b', marginTop: 4, fontWeight: 500 }}>
            {s.label}
          </div>
        </div>
      ))}
    </div>
  );
}

// ─── Sub-component: Error list ─────────────────────────────────────────────────
function ErrorList({ errors }) {
  const [open, setOpen] = useState(false);
  if (!errors || errors.length === 0) return null;

  return (
    <div style={{
      marginTop: 16,
      background: 'rgba(239, 68, 68, 0.05)',
      border: '1px solid rgba(239, 68, 68, 0.2)',
      borderRadius: 12,
      overflow: 'hidden',
      animation: 'fadeIn 0.3s ease-out'
    }}>
      <button
        onClick={() => setOpen(!open)}
        style={{
          width: '100%', textAlign: 'left',
          padding: '12px 16px',
          background: 'transparent',
          border: 'none',
          color: '#f87171',
          cursor: 'pointer',
          fontSize: '13px',
          fontWeight: 600,
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
        }}
      >
        <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span>⚠️</span>
          <span>{errors.length} ISSUE{errors.length !== 1 ? 'S' : ''} DETECTED</span>
        </span>
        <span style={{ fontSize: 10 }}>{open ? 'CLOSE' : 'VIEW'}</span>
      </button>
      {open && (
        <div style={{
          padding: '0 16px 16px',
          maxHeight: 180,
          overflowY: 'auto',
          background: 'rgba(0, 0, 0, 0.2)'
        }}>
          {errors.slice(0, 50).map((e, i) => (
            <div key={i} style={{
              fontSize: '12px',
              color: '#fca5a5',
              padding: '8px 0',
              borderBottom: '1px solid rgba(239, 68, 68, 0.05)',
              fontFamily: "monospace",
            }}>
              [{i + 1}] {e}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ─── Sub-component: Current depth badge ───────────────────────────────────────
function CurrentDepthBadge({ depth }) {
  if (depth === undefined || depth === null) return null;
  const color = DEPTH_COLORS[depth] || '#94a3b8';
  const label = DEPTH_LABELS[depth] || `Depth ${depth}`;

  return (
    <div style={{
      display: 'inline-flex', alignItems: 'center', gap: 8,
      background: `${color}22`,
      border: `1px solid ${color}55`,
      borderRadius: 20,
      padding: '4px 14px',
      fontSize: 12,
      fontWeight: 600,
      color,
    }}>
      <span style={{
        width: 7, height: 7, borderRadius: '50%',
        background: color,
        animation: 'pulse-dot 1.4s infinite',
      }} />
      Scraping: {label}
    </div>
  );
}

// ─── Sub-component: Performance stats ─────────────────────────────────────────
function PerformanceStats({ results }) {
  if (!results?.execution_time) return null;

  return (
    <div style={{
      marginTop: 20,
      padding: '14px 18px',
      background: 'linear-gradient(135deg, #064e3b 0%, #065f46 100%)',
      borderRadius: 12,
      border: '1px solid #10b981',
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 12 }}>
        <span style={{ fontSize: 20 }}>⚡</span>
        <strong style={{ color: '#6ee7b7', fontSize: 13 }}>Execution Performance</strong>
      </div>
      <div style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))',
        gap: 12,
      }}>
        {[
          { label: 'Execution Time', value: `${results.execution_time.toFixed(2)}s` },
          { label: 'Pages/Second', value: results.pages_per_second?.toFixed(2) ?? '-' },
          { label: 'Strategy', value: results.strategy ?? 'sequential' },
          results.errors > 0
            ? { label: 'Errors', value: results.errors, color: '#fca5a5' }
            : null,
        ].filter(Boolean).map((s) => (
          <div key={s.label}>
            <div style={{ fontSize: 11, color: '#6ee7b7', opacity: 0.7 }}>{s.label}</div>
            <div style={{ fontSize: 18, fontWeight: 700, color: s.color ?? '#6ee7b7' }}>
              {s.value}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

// ─── Sub-component: Data preview table ────────────────────────────────────────
const thStyle = {
  padding: '16px 20px',
  textAlign: 'left',
  fontWeight: 800,
  fontSize: '11px',
  textTransform: 'uppercase',
  letterSpacing: '0.1em',
  color: '#94a3b8',
  borderBottom: '1px solid rgba(255, 255, 255, 0.1)',
  whiteSpace: 'nowrap',
  background: 'rgba(15, 23, 42, 0.8)',
  backdropFilter: 'blur(10px)',
  position: 'sticky',
  top: 0,
  zIndex: 10,
};

const tdStyle = (idx, field) => ({
  padding: '16px 20px',
  color: '#e2e8f0',
  fontSize: '13px',
  borderBottom: '1px solid rgba(255, 255, 255, 0.03)',
  background: idx % 2 === 0 ? 'rgba(30, 41, 59, 0.2)' : 'transparent',
  transition: 'all 0.2s ease',
  verticalAlign: 'top',
  maxWidth: field === 'Source URL' ? '140px' : field === 'Address' ? '350px' : '200px',
  minWidth: field === 'Name' ? '220px' : 'auto',
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: field === 'Address' || field === 'Name' ? 'normal' : 'nowrap',
  fontWeight: field === 'Name' ? 700 : 400,
});

function DataPreviewTable({ results }) {
  if (!results?.data?.length) return null;

  const internalKeys = ['_index', '_id', '_score', '_retry_failed', 'depth'];
  const fields = Object.keys(results.data[0]).filter((k) => !internalKeys.includes(k));

  return (
    <div style={{ marginTop: 24, animation: 'fadeIn 0.6s ease-out' }}>
      <div style={{
        display: 'flex', justifyContent: 'space-between', alignItems: 'center',
        marginBottom: 16,
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <h3 style={{ margin: 0, fontSize: '1.2rem', color: '#f1f5f9', fontWeight: 600 }}>
            📦 Extracted Data
          </h3>
          <span style={{
            fontSize: 11, background: '#334155', color: '#94a3b8',
            padding: '2px 8px', borderRadius: 12, fontWeight: 700
          }}>
            {results.data.length} ITEMS
          </span>
        </div>
      </div>

      <div style={{
        maxHeight: 500,
        overflowX: 'auto',
        overflowY: 'auto',
        border: '1px solid #334155',
        borderRadius: 12,
        boxShadow: '0 10px 30px rgba(0,0,0,0.3)',
        background: '#0f172a',
      }}>
        <table style={{ width: '100%', borderCollapse: 'separate', borderSpacing: 0 }}>
          <thead>
            <tr>
              <th style={{ ...thStyle, width: '40px', textAlign: 'center' }}>#</th>
              {fields.map((f) => (
                <th key={f} style={thStyle}>{f}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {results.data.map((item, idx) => (
              <tr key={idx} className="data-row">
                <td style={{ ...tdStyle(idx, '#'), textAlign: 'center', color: '#64748b' }}>
                  {idx + 1}
                </td>
                {fields.map((f) => {
                  const val = item[f];
                  const display = Array.isArray(val) ? val.join(', ') : val;
                  const isUrl = String(display || '').startsWith('http');

                  return (
                    <td key={f} style={tdStyle(idx, f)} title={String(display ?? '')}>
                      {isUrl ? (
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                          <a href={display} target="_blank" rel="noreferrer" style={{
                            color: '#6366f1', textDecoration: 'none', fontSize: 11,
                            overflow: 'hidden', textOverflow: 'ellipsis'
                          }}>
                            {String(display).replace(/^https?:\/\//, '').slice(0, 20)}...
                          </a>
                          <button
                            onClick={() => navigator.clipboard.writeText(display)}
                            style={{ background: 'transparent', border: 'none', cursor: 'pointer', fontSize: 10 }}
                          >
                            📋
                          </button>
                        </div>
                      ) : (
                        display !== null && display !== undefined && display !== ""
                          ? String(display)
                          : <span style={{ color: '#475569', fontStyle: 'italic', fontSize: 11 }}>—</span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <details style={{ marginTop: 20, border: '1px solid #1e293b', borderRadius: 8, overflow: 'hidden' }}>
        <summary style={{
          fontSize: 12, color: '#94a3b8', cursor: 'pointer',
          padding: '10px 16px', background: '#1e293b', fontWeight: 600
        }}>
          🔍 View raw JSON output (latest 3)
        </summary>
        <div style={{ padding: 12, background: '#020617' }}>
          <pre style={{
            margin: 0, fontSize: 11, color: '#a5b4fc', overflow: 'auto',
            maxHeight: 200, fontFamily: "monospace"
          }}>
            {JSON.stringify(results.data.slice(-3), null, 2)}
          </pre>
        </div>
      </details>

      <style>{`
        .data-row:hover td {
          background: rgba(99, 102, 241, 0.05) !important;
        }
      `}</style>
    </div>
  );
}

// ─── Main component ────────────────────────────────────────────────────────────
function ScrapingProgress({ job, onDownload, onReset, onStop, exportFormat, onGoBack }) {
  if (!job) return null;

  const isRunning = job.status === 'running';
  const isCompleted = job.status === 'completed';
  const isFailed = job.status === 'failed';
  const isStopped = job.status === 'stopped';

  const currentDepth = job.progress_detail?.current_depth ?? job.current_depth;
  const currentPage = job.progress_detail?.current_page ?? job.current_page ?? 1;
  const totalPages = job.progress_detail?.total_pages ?? job.total_pages;
  const errors = job.progress_detail?.errors ?? job.errors ?? [];
  const processedItems = job.progress_detail?.processed_items ?? job.processed_items ?? job.total_items ?? 0;
  const totalItems = job.progress_detail?.total_items ?? job.total_items ?? 0;

  const copyToClipboard = () => {
    if (job.results?.data) {
      navigator.clipboard.writeText(JSON.stringify(job.results.data, null, 2))
        .then(() => alert('Results copied!'))
        .catch(() => alert('Failed!'));
    }
  };

  return (
    <div style={{
      padding: '24px',
      background: 'radial-gradient(circle at top right, #1e1b4b 0%, #0f172a 100%)',
      minHeight: '100vh',
      color: '#f8fafc',
      fontFamily: "'Inter', system-ui, -apple-system, sans-serif",
    }}>
      <div style={{ maxWidth: '1400px', margin: '0 auto' }}>
        {/* Header */}
        <div style={{
          display: 'flex', justifyContent: 'space-between', alignItems: 'center',
          marginBottom: '32px',
          background: 'rgba(30, 41, 59, 0.5)',
          backdropFilter: 'blur(16px)',
          padding: '24px 32px',
          borderRadius: '24px',
          border: '1px solid rgba(255, 255, 255, 0.1)',
          boxShadow: '0 20px 50px rgba(0,0,0,0.3)',
        }}>
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <h2 style={{ margin: 0, fontSize: '1.8rem', fontWeight: 800, background: 'linear-gradient(to right, #fff, #94a3b8)', WebkitBackgroundClip: 'text', WebkitTextFillColor: 'transparent' }}>
                🚀 Mission Control
              </h2>
              {isRunning && (
                <div className="live-indicator" style={{
                  background: 'rgba(34, 197, 94, 0.15)',
                  color: '#4ade80',
                  fontSize: '10px',
                  fontWeight: 800,
                  padding: '2px 8px',
                  borderRadius: '12px',
                  border: '1px solid rgba(34, 197, 94, 0.3)',
                  letterSpacing: '1px'
                }}>
                  <span className="blink-dot" style={{ display: 'inline-block', width: 6, height: 6, background: '#4ade80', borderRadius: '50%', marginRight: 6 }}></span>
                  LIVE
                </div>
              )}
            </div>
            <p style={{ margin: '8px 0 0', fontSize: 13, color: '#94a3b8', maxWidth: '600px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              Targeting: <span style={{ color: '#6366f1', fontFamily: 'monospace', fontWeight: 600 }}>{job.url}</span>
            </p>
          </div>
          <div style={{ display: 'flex', gap: '16px', alignItems: 'center' }}>
            <div style={{
              background: isRunning ? 'rgba(59, 130, 246, 0.1)' : isCompleted ? 'rgba(16, 185, 129, 0.1)' : 'rgba(239, 68, 68, 0.1)',
              color: isRunning ? '#60a5fa' : isCompleted ? '#34d399' : '#f87171',
              padding: '8px 20px', borderRadius: '30px', fontSize: '12px', fontWeight: 800,
              border: `1px solid ${isRunning ? '#3b82f644' : isCompleted ? '#10b98144' : '#ef444444'}`,
              boxShadow: isRunning ? '0 0 20px rgba(59, 130, 246, 0.1)' : 'none',
              letterSpacing: '0.05em'
            }}>
              {job.status.toUpperCase()}
            </div>
            <CurrentDepthBadge depth={currentDepth} />
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '340px 1fr', gap: '32px' }}>
          {/* Sidebar */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: '32px' }}>
            <div className="glass-panel" style={{
              background: 'rgba(30, 41, 59, 0.6)',
              backdropFilter: 'blur(20px)',
              border: '1px solid rgba(255, 255, 255, 0.05)',
              borderRadius: '24px',
              padding: '28px',
              boxShadow: '0 10px 30px rgba(0,0,0,0.2)'
            }}>
              <h3 style={{ margin: '0 0 24px', fontSize: '1.2rem', fontWeight: 700, display: 'flex', alignItems: 'center', gap: 10 }}>
                <span style={{ fontSize: '1.4rem' }}>📊</span> Runtime Stats
              </h3>

              <div style={{ marginBottom: 30 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 12 }}>
                  <span style={{ fontSize: 13, color: '#94a3b8', fontWeight: 500 }}>Overall Progress</span>
                  <span style={{ fontSize: 14, fontWeight: 800, color: '#f8fafc' }}>
                    {processedItems} {totalItems > 0 ? `/ ${totalItems}` : ''}
                  </span>
                </div>
                <div style={{ height: 12, background: 'rgba(15, 23, 42, 0.6)', borderRadius: '10px', overflow: 'hidden', padding: '2px' }}>
                  <div style={{
                    height: '100%',
                    width: totalItems > 0 ? `${Math.min(100, Math.round((processedItems / totalItems) * 100))}%` : isRunning ? '45%' : '0%',
                    background: 'linear-gradient(90deg, #6366f1, #a855f7, #ec4899)',
                    borderRadius: '8px',
                    boxShadow: '0 0 15px rgba(99, 102, 241, 0.4)',
                    transition: 'width 0.8s cubic-bezier(0.34, 1.56, 0.64, 1)',
                  }} />
                </div>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px' }}>
                <div style={{ background: 'rgba(15, 23, 42, 0.4)', padding: '16px', borderRadius: '16px', border: '1px solid rgba(255, 255, 255, 0.03)' }}>
                  <span style={{ fontSize: '10px', color: '#64748b', fontWeight: 800, letterSpacing: '1px' }}>EXTRACTED</span>
                  <div style={{ fontSize: '1.8rem', fontWeight: 800, color: '#60a5fa', marginTop: 4 }}>{processedItems}</div>
                </div>
                <div style={{ background: 'rgba(15, 23, 42, 0.4)', padding: '16px', borderRadius: '16px', border: '1px solid rgba(255, 255, 255, 0.03)' }}>
                  <span style={{ fontSize: '10px', color: '#64748b', fontWeight: 800, letterSpacing: '1px' }}>PAGE #</span>
                  <div style={{ fontSize: '1.8rem', fontWeight: 800, color: '#34d399', marginTop: 4 }}>{currentPage}</div>
                </div>
              </div>

              <ErrorList errors={errors} />
              {job.results?.data && (
                <div style={{ marginTop: 24, paddingTop: 24, borderTop: '1px solid rgba(255, 255, 255, 0.05)' }}>
                  <DepthBreakdown results={job.results} currentDepth={currentDepth} totalItems={processedItems} />
                </div>
              )}
            </div>

            <div className="glass-panel" style={{
              background: 'rgba(30, 41, 59, 0.6)',
              backdropFilter: 'blur(20px)',
              border: '1px solid rgba(255, 255, 255, 0.05)',
              borderRadius: '24px',
              padding: '28px'
            }}>
              <h3 style={{ margin: '0 0 20px', fontSize: '1.1rem', fontWeight: 700 }}>🛠️ Controls</h3>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                {isRunning && onStop && (
                  <button onClick={onStop} className="btn-premium btn-danger-glow" style={{ padding: '14px', borderRadius: '12px', fontWeight: 700 }}>⏹ Interrupt Process</button>
                )}
                {(isCompleted || isStopped) && (
                  <>
                    <button onClick={copyToClipboard} className="btn-premium" style={{ padding: '14px', borderRadius: '12px', background: 'rgba(51, 65, 85, 0.5)', border: '1px solid rgba(255,255,255,0.1)' }}>📋 Copy JSON</button>
                    {onDownload && (
                      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px' }}>
                        <button
                          onClick={() => onDownload('csv')}
                          className="btn-premium"
                          style={{ padding: '12px', borderRadius: '12px', background: 'rgba(59, 130, 246, 0.2)', border: '1px solid rgba(59, 130, 246, 0.4)', fontSize: '12px' }}
                        >
                          📊 CSV
                        </button>
                        <button
                          onClick={() => onDownload('excel')}
                          className="btn-premium"
                          style={{ padding: '12px', borderRadius: '12px', background: 'rgba(16, 185, 129, 0.2)', border: '1px solid rgba(16, 185, 129, 0.4)', fontSize: '12px' }}
                        >
                          📗 Excel
                        </button>
                        <button
                          onClick={() => onDownload(exportFormat || 'json')}
                          className="btn-premium btn-primary-glow"
                          style={{ gridColumn: 'span 2', padding: '14px', borderRadius: '12px', fontWeight: 700 }}
                        >
                          ⬇️ Full Dataset ({exportFormat?.toUpperCase()})
                        </button>
                      </div>
                    )}
                    <button onClick={onReset} className="btn-premium btn-success-glow" style={{ padding: '14px', borderRadius: '12px' }}>🔄 New Scrape</button>
                  </>
                )}
                {onGoBack && (
                  <button onClick={onGoBack} style={{ marginTop: 8, padding: '12px', background: 'transparent', color: '#94a3b8', border: 'none', borderRadius: '12px', cursor: 'pointer', fontSize: 13, fontWeight: 500 }}>← Return to Setup</button>
                )}
              </div>
            </div>
            {job.results && <PerformanceStats results={job.results} />}
          </div>

          {/* Main Content Area */}
          <div style={{
            background: 'rgba(30, 41, 59, 0.4)',
            backdropFilter: 'blur(24px)',
            border: '1px solid rgba(255, 255, 255, 0.05)',
            borderRadius: '32px',
            padding: '32px',
            minHeight: '800px',
            boxShadow: '0 30px 60px rgba(0,0,0,0.4)',
            overflow: 'hidden'
          }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 24 }}>
              <h3 style={{ margin: 0, fontSize: '1.5rem', fontWeight: 800, display: 'flex', alignItems: 'center', gap: 12 }}>
                <span style={{ fontSize: '1.8rem' }}>👁️</span> Live Data Stream
              </h3>
              <div style={{ display: 'flex', gap: 8 }}>
                <div className="status-dot"></div>
                <span style={{ fontSize: 12, color: '#94a3b8', fontWeight: 600 }}>Syncing with browser...</span>
              </div>
            </div>

            {job.results?.data && job.results.data.length > 0 ? (
              <DataPreviewTable results={job.results} />
            ) : (
              <div style={{ height: '500px', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', color: '#475569' }}>
                <div className="loading-spinner"></div>
                <div style={{ marginTop: 20, fontSize: 16, color: '#94a3b8', fontWeight: 500 }}>
                  {isRunning ? 'Initiating neural scrapers...' : 'Awaiting data harvest...'}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      <style>{`
        @keyframes pulse-dot { 0% { opacity: 0.5; } 50% { opacity: 1; } 100% { opacity: 0.5; } }
        @keyframes fadeIn { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: translateY(0); } }
        .blink-dot { animation: pulse-dot 1s infinite; }
        .loading-spinner { width: 40px; height: 40px; border: 3px solid rgba(99, 102, 241, 0.1); border-top-color: #6366f1; border-radius: 50%; animation: spin 1s linear infinite; }
        @keyframes spin { to { transform: rotate(360deg); } }
        .btn-premium { transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1); cursor: pointer; border: none; color: white; display: flex; align-items: center; justify-content: center; gap: 8px; }
        .btn-premium:hover { transform: translateY(-3px); box-shadow: 0 10px 20px rgba(0,0,0,0.2); }
        .btn-primary-glow { background: linear-gradient(135deg, #6366f1 0%, #4f46e5 100%); box-shadow: 0 4px 15px rgba(99, 102, 241, 0.3); }
        .btn-danger-glow { background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%); box-shadow: 0 4px 15px rgba(239, 68, 68, 0.3); }
        .btn-success-glow { background: linear-gradient(135deg, #10b981 0%, #059669 100%); box-shadow: 0 4px 15px rgba(16, 185, 129, 0.3); }
        .status-dot { width: 8px; height: 8px; background: #6366f1; border-radius: 50%; animation: pulse-shadow 2s infinite; }
        @keyframes pulse-shadow { 0% { box-shadow: 0 0 0 0 rgba(99, 102, 241, 0.7); } 70% { box-shadow: 0 0 0 10px rgba(99, 102, 241, 0); } 100% { box-shadow: 0 0 0 0 rgba(99, 102, 241, 0); } }
      `}</style>
    </div>
  );
}

export default ScrapingProgress;
