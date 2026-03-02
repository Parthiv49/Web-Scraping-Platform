import React, { useState, useEffect, useCallback, useRef } from 'react';
import navigationRecorder from '../services/navigationRecorder';
import './NavigationTemplateManager.css';

const API_BASE = process.env.REACT_APP_API_BASE || "http://localhost:8001/api";

export default function NavigationTemplateManager({ startUrl, cookies = null, onTemplateGenerated, onClose }) {
  const [summary, setSummary] = useState(null);
  const [template, setTemplate] = useState(null);
  const [previewResults, setPreviewResults] = useState(null);
  const [loading, setLoading] = useState(false);
  const [loadingAction, setLoadingAction] = useState('');
  const [templateName, setTemplateName] = useState('');
  const [jobId, setJobId] = useState(null);
  const [jobStatus, setJobStatus] = useState(null);
  const [jobResults, setJobResults] = useState(null);
  const [maxItems, setMaxItems] = useState(100);
  const [unlimitedMode, setUnlimitedMode] = useState(false);
  const [error, setError] = useState(null);
  const [activeTab, setActiveTab] = useState('summary');
  const pollRef = useRef(null);

  useEffect(() => {
    loadSummary();
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, []);

  const loadSummary = async () => {
    try {
      const data = await navigationRecorder.getSummary();
      setSummary(data);
    } catch (error) {
      console.error('Error loading summary:', error);
    }
  };

  const generateTemplate = async () => {
    if (!startUrl) {
      setError('Start URL is required');
      return;
    }

    setLoading(true);
    setLoadingAction('Generating template...');
    setError(null);
    try {
      // Get current depth from navigation recorder
      const currentDepth = navigationRecorder.getCurrentDepth();
      console.log('📍 Generating template at depth:', currentDepth);

      const data = await navigationRecorder.generateTemplate(
        startUrl,
        templateName || null
      );
      const generatedTemplate = data.template || data.unified_template;

      // Add depth information to template if available
      if (generatedTemplate && currentDepth > 0) {
        generatedTemplate.metadata = {
          ...generatedTemplate.metadata,
          generation_depth: currentDepth,
          max_depth_reached: currentDepth
        };
      }

      setTemplate(generatedTemplate);
      setActiveTab('template');
      if (onTemplateGenerated) {
        onTemplateGenerated(generatedTemplate);
      }
    } catch (error) {
      setError('Failed to generate template: ' + error.message);
    } finally {
      setLoading(false);
      setLoadingAction('');
    }
  };

  const previewTemplate = async () => {
    if (!template) {
      setError('Please generate a template first');
      return;
    }

    setLoading(true);
    setLoadingAction('Running preview (3 items)...');
    setError(null);
    try {
      const data = await navigationRecorder.previewTemplate(template, 3, cookies);
      setPreviewResults(data);
      setActiveTab('preview');
    } catch (error) {
      setError('Failed to preview template: ' + error.message);
    } finally {
      setLoading(false);
      setLoadingAction('');
    }
  };

  const executeTemplate = async () => {
    if (!template) {
      setError('Please generate a template first');
      return;
    }

    setLoading(true);
    setLoadingAction('Starting execution...');
    setError(null);
    try {
      const itemLimit = unlimitedMode ? null : maxItems;
      const data = await navigationRecorder.executeTemplate(template, itemLimit, cookies);
      setJobId(data.job_id);
      setJobStatus({ status: 'pending', progress: 0 });
      setActiveTab('execute');
      pollJobStatus(data.job_id);
    } catch (error) {
      setError('Failed to execute template: ' + error.message);
    } finally {
      setLoading(false);
      setLoadingAction('');
    }
  };

  const pollJobStatus = useCallback((id) => {
    if (pollRef.current) clearInterval(pollRef.current);
    pollRef.current = setInterval(async () => {
      try {
        const status = await navigationRecorder.getJobStatus(id);
        setJobStatus(status);

        if (status.status === 'completed' || status.status === 'failed') {
          clearInterval(pollRef.current);
          pollRef.current = null;
          if (status.status === 'completed') {
            const results = await navigationRecorder.getJobResults(id);
            setJobResults(results);
          }
        }
      } catch (error) {
        console.error('Error polling job status:', error);
      }
    }, 2000);
  }, []);

  const downloadResults = () => {
    if (!jobResults?.data?.length) return;
    const json = JSON.stringify(jobResults.data, null, 2);
    const blob = new Blob([json], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `deep_scrape_${jobId || 'results'}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const getPreviewData = () => {
    if (!previewResults) return [];
    return previewResults.preview || previewResults.sample_results || previewResults.data || [];
  };

  return (
    <div className="ntm-overlay">
      <div className="ntm-modal">
        {/* Header */}
        <div className="ntm-header">
          <div className="ntm-header-left">
            <h2>🧭 Navigation Template Manager</h2>
            <p className="ntm-subtitle">Record → Generate → Preview → Execute</p>
          </div>
          {onClose && <button onClick={onClose} className="ntm-close-btn">×</button>}
        </div>

        {/* Tab Navigation */}
        <div className="ntm-tabs">
          <button
            className={`ntm-tab ${activeTab === 'summary' ? 'active' : ''}`}
            onClick={() => setActiveTab('summary')}
          >
            📊 Summary
          </button>
          <button
            className={`ntm-tab ${activeTab === 'template' ? 'active' : ''}`}
            onClick={() => setActiveTab('template')}
            disabled={!template}
          >
            📋 Template
          </button>
          <button
            className={`ntm-tab ${activeTab === 'preview' ? 'active' : ''}`}
            onClick={() => setActiveTab('preview')}
            disabled={!previewResults}
          >
            👁️ Preview
          </button>
          <button
            className={`ntm-tab ${activeTab === 'execute' ? 'active' : ''}`}
            onClick={() => setActiveTab('execute')}
            disabled={!template}
          >
            🚀 Execute
          </button>
        </div>

        {/* Error Banner */}
        {error && (
          <div className="ntm-error">
            <span>❌ {error}</span>
            <button onClick={() => setError(null)}>×</button>
          </div>
        )}

        {/* Loading Overlay */}
        {loading && (
          <div className="ntm-loading-bar">
            <div className="ntm-loading-spinner"></div>
            <span>{loadingAction}</span>
          </div>
        )}

        {/* Tab Content */}
        <div className="ntm-content">
          {/* Summary Tab */}
          {activeTab === 'summary' && (
            <div className="ntm-tab-content">
              <div className="ntm-summary-grid">
                <div className="ntm-stat-card">
                  <div className="ntm-stat-icon">🎯</div>
                  <div className="ntm-stat-value">{summary?.total_actions || 0}</div>
                  <div className="ntm-stat-label">Actions Recorded</div>
                </div>
                <div className="ntm-stat-card">
                  <div className="ntm-stat-icon">📄</div>
                  <div className="ntm-stat-value">{summary?.visited_urls || summary?.pages_visited || 0}</div>
                  <div className="ntm-stat-label">Pages Visited</div>
                </div>
                <div className="ntm-stat-card">
                  <div className="ntm-stat-icon">🔗</div>
                  <div className="ntm-stat-value">{summary?.max_depth || summary?.navigation_depth || 0}</div>
                  <div className="ntm-stat-label">Navigation Depth</div>
                </div>
                <div className="ntm-stat-card">
                  <div className="ntm-stat-icon">📝</div>
                  <div className="ntm-stat-value">{summary?.depth_pages || Object.keys(summary?.field_selections || {}).length || 0}</div>
                  <div className="ntm-stat-label">Pages with Fields</div>
                </div>
              </div>

              {summary?.action_types && Object.keys(summary.action_types).length > 0 && (
                <div className="ntm-action-types">
                  <h4>📋 Action Breakdown</h4>
                  <div className="ntm-action-badges">
                    {Object.entries(summary.action_types).map(([type, count]) => (
                      <span key={type} className="ntm-action-badge">
                        {type}: <strong>{count}</strong>
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {summary?.has_list_clicks && (
                <div className="ntm-info-banner success">
                  ✅ List item clicks detected! A loop template can be generated.
                </div>
              )}

              {summary?.detected_containers > 0 && (
                <div className="ntm-info-banner success">
                  🔄 {summary.detected_containers} listing container(s) detected
                </div>
              )}

              {summary?.pagination_patterns > 0 && (
                <div className="ntm-info-banner info">
                  📄 {summary.pagination_patterns} pagination pattern(s) detected
                </div>
              )}

              {/* Generate Template */}
              <div className="ntm-generate-section">
                <h4>🔨 Generate Template</h4>
                <div className="ntm-generate-form">
                  <input
                    type="text"
                    placeholder="Template name (optional)"
                    value={templateName}
                    onChange={(e) => setTemplateName(e.target.value)}
                    className="ntm-input"
                  />
                  <button
                    onClick={generateTemplate}
                    disabled={loading || !startUrl}
                    className="ntm-btn primary"
                  >
                    {loading ? '⏳ Generating...' : '📋 Generate Template'}
                  </button>
                </div>
                <p className="ntm-hint">
                  Start URL: <code>{startUrl || 'Not set'}</code>
                </p>
              </div>
            </div>
          )}

          {/* Template Tab */}
          {activeTab === 'template' && template && (
            <div className="ntm-tab-content">
              <div className="ntm-template-info">
                <div className="ntm-template-detail"><strong>ID:</strong> {template.id}</div>
                <div className="ntm-template-detail"><strong>Name:</strong> {template.name}</div>
                <div className="ntm-template-detail"><strong>Start URL:</strong> <code>{template.start_url}</code></div>
                <div className="ntm-template-detail">
                  <strong>Estimated Items:</strong> {template.total_items_estimated || template.estimated_items || 0}
                </div>
                <div className="ntm-template-detail">
                  <strong>Steps/Depths:</strong> {template.steps?.length || template.depth_pages?.length || 0}
                </div>
                {template.loop_template && (
                  <div className="ntm-template-detail">
                    <strong>Loop Container:</strong> <code>{template.loop_template.item_selector}</code>
                  </div>
                )}
                {template.pagination_config && (
                  <div className="ntm-template-detail">
                    <strong>Pagination:</strong> {template.pagination_config.type}
                    {template.pagination_config.param_name && ` (?${template.pagination_config.param_name})`}
                  </div>
                )}
              </div>

              {/* Template JSON (collapsible) */}
              <details className="ntm-json-details">
                <summary>View Raw Template JSON</summary>
                <pre className="ntm-json">{JSON.stringify(template, null, 2)}</pre>
              </details>

              <div className="ntm-actions-row">
                <button onClick={previewTemplate} disabled={loading} className="ntm-btn secondary">
                  {loading ? '⏳ ...' : '👁️ Preview (3 items)'}
                </button>
                <button onClick={() => setActiveTab('execute')} className="ntm-btn primary">
                  🚀 Execute Template
                </button>
              </div>
            </div>
          )}

          {/* Preview Tab */}
          {activeTab === 'preview' && (
            <div className="ntm-tab-content">
              {getPreviewData().length > 0 ? (
                <>
                  <div className="ntm-preview-header">
                    <h4>Preview Results ({getPreviewData().length} items)</h4>
                  </div>
                  <div className="ntm-table-wrap">
                    <table className="ntm-table">
                      <thead>
                        <tr>
                          <th>#</th>
                          {Object.keys(getPreviewData()[0]).map(key => (
                            <th key={key}>{key}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {getPreviewData().map((row, idx) => (
                          <tr key={idx}>
                            <td>{idx + 1}</td>
                            {Object.values(row).map((val, i) => (
                              <td key={i} title={String(val || '')}>
                                {String(val || '').substring(0, 60)}
                                {String(val || '').length > 60 ? '...' : ''}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="ntm-actions-row">
                    <button onClick={() => setActiveTab('execute')} className="ntm-btn primary">
                      🚀 Execute Full Scrape
                    </button>
                  </div>
                </>
              ) : (
                <div className="ntm-empty">
                  <p>No preview data yet. Generate a template and click Preview.</p>
                  <button onClick={previewTemplate} disabled={loading || !template} className="ntm-btn secondary">
                    👁️ Run Preview
                  </button>
                </div>
              )}
            </div>
          )}

          {/* Execute Tab */}
          {activeTab === 'execute' && (
            <div className="ntm-tab-content">
              {!jobId ? (
                <div className="ntm-execute-config">
                  <h4>⚙️ Execution Settings</h4>
                  <div className="ntm-config-row">
                    <label>
                      <input
                        type="checkbox"
                        checked={unlimitedMode}
                        onChange={(e) => setUnlimitedMode(e.target.checked)}
                      />
                      Unlimited Mode (scrape all items)
                    </label>
                  </div>
                  {!unlimitedMode && (
                    <div className="ntm-config-row">
                      <label>Max Items:</label>
                      <input
                        type="number"
                        value={maxItems}
                        onChange={(e) => setMaxItems(parseInt(e.target.value) || 100)}
                        min="1"
                        max="100000"
                        className="ntm-input small"
                      />
                    </div>
                  )}
                  <button
                    onClick={executeTemplate}
                    disabled={loading || !template}
                    className="ntm-btn primary large"
                  >
                    🚀 {unlimitedMode ? 'Execute (Unlimited)' : `Execute (${maxItems} items)`}
                  </button>
                </div>
              ) : (
                <div className="ntm-job-status">
                  <h4>Job Status</h4>
                  <div className="ntm-status-row">
                    <span className={`ntm-status-badge ${jobStatus?.status || 'pending'}`}>
                      {jobStatus?.status === 'running' ? '⚡' : jobStatus?.status === 'completed' ? '✅' : jobStatus?.status === 'failed' ? '❌' : '⏳'}
                      {' '}{jobStatus?.status || 'pending'}
                    </span>
                    <span className="ntm-items-count">
                      {jobStatus?.total_items || 0} items scraped
                    </span>
                  </div>
                  {jobStatus?.status === 'running' && (
                    <div className="ntm-progress-bar">
                      <div
                        className="ntm-progress-fill"
                        style={{ width: `${Math.min(100, jobStatus.progress || 0)}%` }}
                      />
                      <span className="ntm-progress-text">{jobStatus.progress || 0}%</span>
                    </div>
                  )}
                </div>
              )}

              {/* Results Table */}
              {jobResults?.data?.length > 0 && (
                <div className="ntm-results-section">
                  <div className="ntm-results-header">
                    <h4>📊 Results ({jobResults.total_items || jobResults.data.length} items)</h4>
                    <button onClick={downloadResults} className="ntm-btn secondary small">
                      📥 Download JSON
                    </button>
                  </div>
                  <div className="ntm-table-wrap">
                    <table className="ntm-table">
                      <thead>
                        <tr>
                          <th>#</th>
                          {Object.keys(jobResults.data[0]).slice(0, 6).map(key => (
                            <th key={key}>{key}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {jobResults.data.slice(0, 20).map((row, idx) => (
                          <tr key={idx}>
                            <td>{idx + 1}</td>
                            {Object.values(row).slice(0, 6).map((val, i) => (
                              <td key={i} title={String(val || '')}>
                                {String(val || '').substring(0, 40)}
                                {String(val || '').length > 40 ? '...' : ''}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {jobResults.data.length > 20 && (
                    <p className="ntm-hint">Showing first 20 of {jobResults.data.length} results. Download for full data.</p>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
