import React, { useState, useEffect } from 'react';
import './App.css';
import VisualElementPicker from './components/VisualElementPicker';
import DataPreview from './components/DataPreview';
import ExportOptions from './components/ExportOptions';
import ScrapingProgress from './components/ScrapingProgress';
import navigationRecorder from './services/navigationRecorder';

const API_BASE = 'http://localhost:8001/api';
const SessionManager = ({ scrapingConfig, setScrapingConfig }) => {
  const [isLoggingIn, setIsLoggingIn] = useState(false);
  const [message, setMessage] = useState('');

  const launchLogin = async () => {
    setIsLoggingIn(true);
    setMessage('Launching browser...');
    try {
      const res = await fetch(`${API_BASE}/auth/launch-login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: 'https://www.justdial.com/' }),
      });
      const data = await res.json();
      if (data.success) {
        setMessage('✅ Browser ready. Login manually, then click Capture.');
      } else {
        setMessage('❌ Failed to launch browser: ' + data.error);
      }
    } catch (err) {
      setMessage('❌ Connection error');
    }
  };

  const captureSession = async () => {
    setMessage('Capturing session...');
    try {
      const res = await fetch(`${API_BASE}/auth/capture-session`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: 'https://www.justdial.com/' }),
      });
      const data = await res.json();
      if (data.success) {
        setScrapingConfig({ ...scrapingConfig, storageState: data.storage_state });
        setMessage('✅ Session captured successfully!');
        setIsLoggingIn(false);
      } else {
        setMessage('❌ Capture failed: ' + data.error);
      }
    } catch (err) {
      setMessage('❌ Connection error');
    }
  };

  return (
    <div className="glass-panel" style={{ padding: '15px', marginBottom: '20px', border: scrapingConfig.storageState ? '1px solid rgba(16, 185, 129, 0.5)' : '1px solid rgba(255,255,255,0.1)' }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '10px' }}>
        <h4 style={{ margin: 0 }}>🔏 Session Management</h4>
        {scrapingConfig.storageState && (
          <span style={{ fontSize: '0.75rem', color: '#10b981', background: 'rgba(16, 185, 129, 0.1)', padding: '2px 8px', borderRadius: '4px' }}>
            Authenticated
          </span>
        )}
      </div>

      <p style={{ fontSize: '0.85rem', opacity: 0.7, margin: '0 0 12px 0' }}>
        Justdial requires login to reveal contact details. Use this tool to authenticate one-time.
      </p>

      <div style={{ display: 'flex', gap: '8px' }}>
        {!isLoggingIn ? (
          <button onClick={launchLogin} className="btn btn-primary" style={{ flex: 1 }}>
            🚀 Launch Login Browser
          </button>
        ) : (
          <button onClick={captureSession} className="btn btn-success" style={{ flex: 1 }}>
            📸 Capture Session Now
          </button>
        )}

        {scrapingConfig.storageState && (
          <button
            onClick={() => setScrapingConfig({ ...scrapingConfig, storageState: null })}
            className="btn btn-secondary"
            style={{ padding: '8px' }}
            title="Clear Session"
          >
            🗑️
          </button>
        )}
      </div>

      {message && (
        <div style={{ marginTop: '10px', fontSize: '0.8rem', color: message.includes('❌') ? '#ef4444' : '#10b981' }}>
          {message}
        </div>
      )}
    </div>
  );
};

function App() {
  const [step, setStep] = useState(1);
  const [url, setUrl] = useState('');
  const [analysis, setAnalysis] = useState(null);
  const [selectedElements, setSelectedElements] = useState([]);
  const [previewData, setPreviewData] = useState({});
  const [loading, setLoading] = useState(false);
  const [currentJob, setCurrentJob] = useState(null);
  const [exportFormat, setExportFormat] = useState('json');
  const [scrapingConfig, setScrapingConfig] = useState({
    maxItems: 100,
    handleLoadMore: true,
    handlePagination: true,
    handleInfiniteScroll: true,
    lazyLoadStrategy: 'auto',
    paginationStrategy: 'auto',
    headless: true,
    safeMode: false,
    storageState: null,
  });
  const [paginationInfo, setPaginationInfo] = useState(null); // detected pagination pattern
  const [containerInfo, setContainerInfo] = useState(null);   // items per page estimate

  // Step 1: Analyze URL
  const [navContext, setNavContext] = useState(null); // Track navigation (Listing -> Detail)
  const [error, setError] = useState(null);
  const [showTemplateManager, setShowTemplateManager] = useState(false);
  const [generatedTemplate, setGeneratedTemplate] = useState(null);

  // Auto-load saved session for the current URL
  useEffect(() => {
    if (!url || typeof url !== 'string' || !url.startsWith('http')) return;

    // Use an effect to automatically retrieve standard sessions if available 
    const tryLoadSession = async () => {
      try {
        const res = await fetch(`${API_BASE}/auth/session-for-domain`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ url })
        });
        if (!res.ok) return;
        const data = await res.json();
        if (data.success && data.storage_state) {
          console.log(`✅ Found saved session for ${data.domain}`);
          setScrapingConfig(prev => ({ ...prev, storageState: data.storage_state }));
        }
      } catch (err) {
        // Silently fail if server isn't ready or URL is invalid
      }
    };

    // Only fetch if we don't already have a valid session explicitly set for this run
    if (!scrapingConfig.storageState) {
      tryLoadSession();
    }
  }, [url]);

  const analyzeURL = async () => {
    if (!url) {
      setError("Please enter a valid URL");
      return;
    }
    setLoading(true);
    setError(null);
    setAnalysis(null);

    try {
      // 1. Basic Analysis
      const res = await fetch(`${API_BASE}/analyze-url`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, storage_state: scrapingConfig.storageState }),
      });
      const data = await res.json();
      setAnalysis(data);

      // 2. Pre-fill config based on analysis
      if (data.features) {
        setScrapingConfig(prev => ({
          ...prev,
          paginationStrategy: (data.features.recommended_strategy === 'dynamic' || data.features.content_loading_type === 'infinite_scroll') ? 'auto' : 'next_button',
          handleInfiniteScroll: data.features.has_infinite_scroll || false,
          handleLoadMore: data.features.has_load_more || false
        }));
      }

      setStep(2);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  // Step 2: Go to element picker
  const goToElementPicker = () => {
    setStep(3);
  };

  // Step 3: Handle element selection with tags
  const handleElementsSelected = (elements, navigationContext = null) => {
    setSelectedElements(elements);
    console.log("📍 Elements Selected:", elements);

    if (navigationContext && navigationContext.isDetailNavigation) {
      console.log("🔗 Detail Page Navigation Detected!", navigationContext);
      setNavContext(navigationContext);
    } else {
      setNavContext(null);
    }

    setStep(4);
  };

  // Handle element removal
  const removeElement = (index) => {
    const updated = selectedElements.filter((_, i) => i !== index);
    setSelectedElements(updated);
  };

  // Drag and drop reordering
  const [draggedIndex, setDraggedIndex] = useState(null);

  const handleDragStart = (e, index) => {
    setDraggedIndex(index);
    e.dataTransfer.effectAllowed = 'move';
  };

  const handleDragOver = (e) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
  };

  const handleDrop = (e, dropIndex) => {
    e.preventDefault();
    if (draggedIndex === null || draggedIndex === dropIndex) return;

    const newElements = [...selectedElements];
    const draggedItem = newElements[draggedIndex];
    newElements.splice(draggedIndex, 1);
    newElements.splice(dropIndex, 0, draggedItem);
    setSelectedElements(newElements);
    setDraggedIndex(null);
  };

  const handleDragEnd = () => {
    setDraggedIndex(null);
  };

  // Handle attribute change
  const updateElementAttribute = (index, attr) => {
    const updated = [...selectedElements];
    updated[index].attribute = attr;
    setSelectedElements(updated);
  };

  // Step 4: Preview selected elements (Grouped Version)
  const previewSelectedElements = async () => {
    if (selectedElements.length === 0) {
      alert('Please select at least one element');
      return;
    }

    setLoading(true);
    setPreviewData(null);
    setError(null);

    // AbortController with 120s timeout (Playwright sites can be slow)
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 120000);

    try {
      const previewUrl = navContext?.isDetailNavigation ? navContext.listingUrl : url;
      console.log("🚀 Requesting Preview:", { url: previewUrl, is_detail_mode: navContext?.isDetailNavigation });

      const response = await fetch(`${API_BASE}/preview-multi-element`, {
        method: 'POST',
        signal: controller.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          url: previewUrl,
          fields: selectedElements.map(elem => ({
            name: elem.tag?.tag_name || elem.name,
            selector: elem.selector,
            selector_type: elem.selector_type || 'xpath',
            attribute: elem.attribute || 'text',
            selection_url: elem.selection_url,
            depth: elem.depth ?? (elem.selection_url === url ? 0 : 1),
            container_scope: elem.container_scope || (elem.depth === 0 ? 'item' : 'detail'),
            extraction_mode: elem.extraction_mode || (elem.depth === 0 ? 'list' : 'detail'),
            match_index: elem.match_index,
            match_count: elem.match_count,
          })),
          sample_size: 10,
          is_detail_mode: navContext?.isDetailNavigation || false,
          detail_url: navContext?.detailUrl || null,
          main_pattern: navContext?.mainPattern || null,
          list_url: previewUrl,
          storage_state: scrapingConfig.storageState,
        })
      });

      clearTimeout(timeoutId);

      if (!response.ok) {
        let errMsg = `HTTP ${response.status}`;
        try { const errData = await response.json(); errMsg = errData.detail || errMsg; } catch { }
        throw new Error(errMsg);
      }

      const data = await response.json();
      console.log('📊 Preview response:', data);

      // Handle different response structures
      let rows = [];
      if (Array.isArray(data.rows)) {
        rows = data.rows;
      } else if (Array.isArray(data.data)) {
        rows = data.data;
      } else if (data.data && Array.isArray(data.data.data)) {
        rows = data.data.data;
      } else if (Array.isArray(data)) {
        rows = data;
      } else if (data.sample_data) {
        rows = data.sample_data;
      }

      console.log('📊 Preview rows:', rows);

      if (rows.length === 0 && data.success === false) {
        throw new Error(data.error || 'Preview returned no data');
      }

      setPreviewData({ isGrouped: true, rows, notice: data.notice || null });

      // Capture pagination & container info if returned by server
      if (data.pagination_info) {
        setPaginationInfo(data.pagination_info);
      }
      if (data.container_info) {
        setContainerInfo(data.container_info);
      } else if (rows.length > 0) {
        // Estimate from preview result
        setContainerInfo({ items_per_page: rows.length, estimated_total: rows.length * 10 });
      }

      setStep(5);
    } catch (error) {
      clearTimeout(timeoutId);
      if (error.name === 'AbortError') {
        alert('Preview timed out (120s). The site may be slow or blocking. Try again or proceed to scrape directly.');
      } else {
        alert('Preview failed: ' + error.message);
      }
    } finally {
      setLoading(false);
    }
  };

  // Step 5: Start scraping (STANDARD)
  const startScraping = async () => {
    if (selectedElements.length === 0) {
      alert('Please select at least one element');
      return;
    }

    setLoading(true);
    try {
      const fields = selectedElements.map(elem => ({
        name: elem.tag?.tag_name || elem.name,
        selector: elem.selector,
        selector_type: elem.selector_type || 'xpath',
        attribute: elem.attribute || 'text',
        selection_url: elem.selection_url,
        tag: elem.tag,
        is_list: elem.is_list || false,
        // Field ownership model
        depth: elem.depth ?? 0,
        container_scope: elem.container_scope || 'item',
        extraction_mode: elem.extraction_mode || 'list',
        match_index: elem.match_index,
        match_count: elem.match_count,
      }));

      console.log("🚀 Starting Standard Scrape:", {
        url: navContext?.isDetailNavigation ? navContext.listingUrl : url,
        is_reverse: navContext?.isDetailNavigation
      });

      const response = await fetch(`${API_BASE}/scrape`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          url: navContext?.isDetailNavigation ? navContext.listingUrl : url,
          fields: fields,
          max_items: scrapingConfig.maxItems,
          handle_load_more: scrapingConfig.handleLoadMore,
          handle_pagination: scrapingConfig.handlePagination,
          handle_infinite_scroll: scrapingConfig.handleInfiniteScroll,
          lazy_load_strategy: scrapingConfig.lazyLoadStrategy,
          pagination_strategy: scrapingConfig.paginationStrategy,
          export_format: exportFormat,
          headless: scrapingConfig.headless,
          is_detail_mode: navContext?.isDetailNavigation || false,
          detail_example_url: navContext?.detailUrl || null,
          main_pattern: navContext?.mainPattern || null,
          // Safe mode: reduce concurrency and increase delays
          safe_mode: scrapingConfig.safeMode || false,
          concurrency: scrapingConfig.safeMode ? 2 : 5,
          // Pass locked pagination info from preview
          pagination_info: paginationInfo || null,
          storage_state: scrapingConfig.storageState,
        })
      });

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Scraping failed');
      }

      const data = await response.json();
      setCurrentJob(data);
      setStep(6);

      if (data.job_id) {
        setupStreaming(data.job_id);
        pollJobStatus(data.job_id);
      }
    } catch (error) {
      alert('Scraping failed: ' + error.message);
    }
    setLoading(false);
  };

  // NEW: Super-fast parallel scraping with auto-pagination
  const startFastScraping = async () => {
    if (selectedElements.length === 0) {
      alert('Please select at least one element');
      return;
    }

    setLoading(true);
    try {
      const fields = selectedElements.map(elem => ({
        name: elem.tag.tag_name,
        selector: elem.selector,
        selector_type: elem.selector_type || 'xpath',
        attribute: elem.attribute || 'text',
        selection_url: elem.selection_url,  // Include selection URL
        is_list: elem.is_list || false,
        depth: elem.depth ?? 0,
        container_scope: elem.container_scope || 'item',
        extraction_mode: elem.extraction_mode || 'list',
        match_index: elem.match_index,
        match_count: elem.match_count,
      }));

      console.log("🚀 Starting FAST PARALLEL Scrape:", {
        url: url,
        fields: fields.length,
        max_items: scrapingConfig.maxItems,
        max_pages: 50
      });

      const response = await fetch(`${API_BASE}/fast-scrape`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          url: navContext?.isDetailNavigation ? navContext.listingUrl : url,
          fields: fields,
          max_items: scrapingConfig.maxItems === 0 ? 10000 : scrapingConfig.maxItems,
          max_pages: 50,
          auto_pagination: true,
          concurrency: 10,
          storage_state: scrapingConfig.storageState,
        })
      });

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Fast scraping failed');
      }

      const data = await response.json();
      setCurrentJob(data);
      setStep(6);

      // Use streaming for real-time updates if supported
      if (data.job_id) {
        setupStreaming(data.job_id);
        pollJobStatus(data.job_id);
      }
    } catch (error) {
      alert('Fast scraping failed: ' + error.message);
    }
    setLoading(false);
  };

  // NEW: Setup Server-Sent Events streaming for real-time progress
  const setupStreaming = (jobId) => {
    try {
      const eventSource = new EventSource(`${API_BASE}/jobs/${jobId}/stream`);

      eventSource.addEventListener('progress', (event) => {
        const data = JSON.parse(event.data);
        setCurrentJob(prev => {
          // If we have new items, append them to the existing results
          let updatedResults = prev?.results || { data: [] };

          if (data.new_items && data.new_items.length > 0) {
            const currentData = updatedResults.data || [];
            // Create a set of existing item strings for fast lookup
            const existingStrings = new Set(currentData.map(item => JSON.stringify(item)));

            const filteredNewItems = data.new_items.filter(item => {
              const itemStr = JSON.stringify(item);
              if (existingStrings.has(itemStr)) return false;
              existingStrings.add(itemStr);
              return true;
            });

            if (filteredNewItems.length > 0) {
              updatedResults = {
                ...updatedResults,
                data: [...currentData, ...filteredNewItems]
              };
            }
          }

          return {
            ...(prev || {}),
            progress: data.progress,
            total_items: data.items,
            status: data.status,
            results: updatedResults
          };
        });
      });

      eventSource.addEventListener('complete', (event) => {
        const data = JSON.parse(event.data);
        eventSource.close();
        console.log('Streaming complete:', data);
      });

      eventSource.addEventListener('error', (event) => {
        console.error('Streaming error:', event);
        eventSource.close();
      });

      // Clean up on component unmount or job completion
      return () => eventSource.close();
    } catch (error) {
      console.error('Failed to setup streaming:', error);
    }
  };

  // Poll job status
  const pollJobStatus = async (jobId) => {
    const pollInterval = setInterval(async () => {
      try {
        const response = await fetch(`${API_BASE}/jobs/${jobId}/status`);
        const data = await response.json();

        setCurrentJob(prev => ({
          ...prev,
          ...data
        }));

        if (data.status === 'completed' || data.status === 'failed' || data.status === 'stopped') {
          clearInterval(pollInterval);

          if (data.status === 'completed' || data.status === 'stopped') {
            // Load results even if stopped
            const resultsResponse = await fetch(`${API_BASE}/jobs/${jobId}/results`);
            const results = await resultsResponse.json();
            setCurrentJob(prev => ({
              ...prev,
              results: results
            }));
          }
        }
      } catch (error) {
        console.error('Poll error:', error);
        clearInterval(pollInterval);
      }
    }, 2000);
  };

  // Stop scraping job
  const stopScraping = async (jobId) => {
    try {
      console.log(`🛑 Stopping job: ${jobId}`);
      const response = await fetch(`${API_BASE}/jobs/${jobId}/stop`, {
        method: 'POST'
      });
      const data = await response.json();
      if (data.success) {
        console.log('Stop signal sent successfully');
      } else {
        alert('Failed to stop job: ' + data.message);
      }
    } catch (error) {
      console.error('Stop error:', error);
    }
  };

  // Download results
  const downloadResults = async (formatOverride) => {
    if (!currentJob) return;

    // Use override if provided, else use the config format
    const formatToUse = formatOverride || exportFormat;

    try {
      console.log(`📥 Downloading results in format: ${formatToUse}`);

      // Method 1: Try the download endpoint
      const response = await fetch(
        `${API_BASE}/jobs/${currentJob.job_id}/download?format=${formatToUse}`
      );

      if (response.ok) {
        const blob = await response.blob();
        const downloadUrl = window.URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = downloadUrl;

        let extension = formatToUse;
        if (formatToUse === 'excel') extension = 'xlsx';

        link.download = `scraping_results_${currentJob.job_id}.${extension}`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        window.URL.revokeObjectURL(downloadUrl);
        return;
      }

      // Method 2: Fallback (JSON only)
      if (formatToUse === 'json') {
        console.log('Download endpoint failed, trying fallback...');
        const dataResponse = await fetch(`${API_BASE}/jobs/${currentJob.job_id}/data/all`);

        if (!dataResponse.ok) {
          throw new Error('Failed to fetch data');
        }

        const result = await dataResponse.json();

        // Create JSON file in browser
        const jsonStr = JSON.stringify(result.data, null, 2);
        const blob = new Blob([jsonStr], { type: 'application/json' });
        const downloadUrl = window.URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = downloadUrl;
        link.download = `scraping_results_${currentJob.job_id}.json`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        window.URL.revokeObjectURL(downloadUrl);
      } else {
        throw new Error(`Server failed to generate ${formatToUse} file`);
      }

    } catch (error) {
      console.error('Download error:', error);
      alert('Download failed: ' + error.message + '\n\nTry viewing results in browser console or check backend logs.');
    }
  };

  // Reset to start
  const resetApp = () => {
    setStep(1);
    setUrl('');
    setAnalysis(null);
    setSelectedElements([]);
    setPreviewData({});
    setCurrentJob(null);
  };

  return (
    <div className="App">
      <header className="app-header">
        <h1>🚀 Web Scraping Platform</h1>
        <p className="subtitle">
          Visual element selection · Custom tagging · Live preview · Smart pagination
        </p>
      </header>

      <div className="main-content">
        {/* Progress Steps */}
        <div className="steps-indicator">
          {['URL', 'Analyze', 'Select', 'Preview', 'Configure', 'Scrape'].map((label, idx) => (
            <div
              key={idx}
              className={`step ${step > idx + 1 ? 'completed' : step === idx + 1 ? 'active' : ''}`}
            >
              <div className="step-number">{idx + 1}</div>
              <div className="step-label">{label}</div>
            </div>
          ))}
        </div>

        {/* Step 1: URL Input */}
        {step === 1 && (
          <div className="step-content">
            <div className="card">
              <h2>Enter URL to Scrape</h2>
              <div className="url-input-group">
                <input
                  type="text"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  placeholder="https://example.com"
                  className="url-input"
                  onKeyPress={(e) => e.key === 'Enter' && analyzeURL()}
                />
                <button
                  onClick={analyzeURL}
                  disabled={loading || !url}
                  className="btn btn-primary"
                >
                  {loading ? 'Analyzing...' : 'Analyze URL'}
                </button>
              </div>

              <SessionManager
                scrapingConfig={scrapingConfig}
                setScrapingConfig={setScrapingConfig}
              />

              <div className="examples">
                <p className="examples-title">Try these examples:</p>
                <div className="example-buttons">
                  <button onClick={() => setUrl('https://quotes.toscrape.com')}>
                    Quotes
                  </button>
                  <button onClick={() => setUrl('https://books.toscrape.com')}>
                    Books
                  </button>
                  <button onClick={() => setUrl('https://news.ycombinator.com')}>
                    Hacker News
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* Step 2: Analysis Results */}
        {step === 2 && analysis && (
          <div className="step-content">
            <div className="card">
              <h2>✅ URL Analysis Complete</h2>

              <div className="analysis-results">
                <div className="analysis-item">
                  <span className="label">Rendering Type:</span>
                  <span className={`badge badge-${(analysis.rendering_type || 'unknown').toLowerCase()}`}>
                    {analysis.rendering_type || 'Unknown'}
                  </span>
                </div>

                <div className="analysis-item">
                  <span className="label">Framework:</span>
                  <span className="value">{analysis.framework || 'None detected'}</span>
                </div>

                {analysis.features && (
                  <>
                    <div className="features-grid">
                      <div className="feature-box">
                        <div className={`feature-icon ${analysis.features.has_lazy_loading ? 'active' : ''}`}>
                          📜
                        </div>
                        <div className="feature-label">Lazy Loading</div>
                      </div>
                      <div className="feature-box">
                        <div className={`feature-icon ${analysis.features.has_pagination ? 'active' : ''}`}>
                          📄
                        </div>
                        <div className="feature-label">Pagination</div>
                      </div>
                      <div className="feature-box">
                        <div className={`feature-icon ${analysis.features.has_infinite_scroll ? 'active' : ''}`}>
                          ∞
                        </div>
                        <div className="feature-label">Infinite Scroll</div>
                      </div>
                      <div className="feature-box">
                        <div className={`feature-icon ${analysis.features.has_load_more ? 'active' : ''}`}>
                          ➕
                        </div>
                        <div className="feature-label">Load More</div>
                      </div>
                    </div>

                    {/* Content Loading Type Badge */}
                    {analysis.features.content_loading_type && analysis.features.content_loading_type !== 'none' && (
                      <div className="content-loading-badge">
                        <span className="badge badge-info">
                          Content Loading: {analysis.features.content_loading_type}
                        </span>
                      </div>
                    )}

                    {/* Recommendations */}
                    {analysis.features.recommendations && analysis.features.recommendations.length > 0 && (
                      <div className="recommendations">
                        <h4>💡 Recommendations</h4>
                        <ul>
                          {analysis.features.recommendations.map((rec, idx) => (
                            <li key={idx}>{rec}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </>
                )}
              </div>

              <div className="actions">
                <button onClick={() => setStep(1)} className="btn btn-secondary">
                  ← Back
                </button>
                <button onClick={goToElementPicker} className="btn btn-primary">
                  Select Elements →
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Step 3: Visual Element Picker - pass existing elements */}
        {step === 3 && (
          <div className="step-content">
            <VisualElementPicker
              url={url}
              onElementsSelected={handleElementsSelected}
              onBack={() => setStep(2)}
              existingElements={selectedElements}
              storageState={scrapingConfig.storageState}
            />
          </div>
        )}

        {/* Step 4: Preview Data - Edit Selection with Drag & Drop */}
        {step === 4 && (
          <div className="step-content">
            <div className="card">
              <h2>📊 Selected Elements ({selectedElements.length}) - Drag to reorder</h2>
              <p className="subtitle">Your selections are preserved - click "Edit Selection" to add more</p>

              <div className="selected-elements-list">
                {selectedElements.map((elem, idx) => (
                  <div
                    key={idx}
                    className={`element-card ${draggedIndex === idx ? 'dragging' : ''}`}
                    style={{ position: 'relative' }}
                    draggable
                    onDragStart={(e) => handleDragStart(e, idx)}
                    onDragOver={handleDragOver}
                    onDrop={(e) => handleDrop(e, idx)}
                    onDragEnd={handleDragEnd}
                  >
                    <div className="drag-handle" title="Drag to reorder">⋮⋮</div>
                    <div className="order-number">{idx + 1}</div>
                    {/* Depth/scope badge */}
                    <span style={{
                      background: (elem.depth ?? 0) === 0 ? '#3b82f6' : '#10b981',
                      color: 'white', borderRadius: '10px', padding: '1px 8px',
                      fontSize: '10px', fontWeight: 600, alignSelf: 'center'
                    }}>
                      {(elem.depth ?? 0) === 0 ? 'List' : `Depth ${elem.depth}`}
                    </span>

                    <button
                      onClick={() => removeElement(idx)}
                      className="btn-icon-danger"
                      style={{
                        position: 'absolute',
                        top: '10px',
                        right: '10px',
                        background: '#fee2e2',
                        color: '#ef4444',
                        border: 'none',
                        borderRadius: '50%',
                        width: '24px',
                        height: '24px',
                        cursor: 'pointer',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        fontWeight: 'bold'
                      }}
                      title="Remove"
                    >
                      ×
                    </button>

                    <div className="element-header">
                      <div
                        className="element-tag"
                        style={{ backgroundColor: elem.tag.tag_color }}
                      >
                        {elem.tag.tag_name}
                      </div>
                      <div className="element-selector" style={{ maxWidth: '85%' }}>{elem.selector}</div>
                    </div>

                    <div className="element-details" style={{ marginTop: '10px' }}>
                      <span className="detail-label">Attribute:</span>
                      <select
                        value={elem.attribute || 'text'}
                        onChange={(e) => updateElementAttribute(idx, e.target.value)}
                        className="select-small"
                        style={{ marginLeft: '8px', padding: '4px', borderRadius: '4px', border: '1px solid #ddd' }}
                      >
                        <option value="text">Text</option>
                        <option value="href">Link (href)</option>
                        <option value="src">Source (src)</option>
                        <option value="innerHTML">HTML</option>
                        <option value="outerHTML">Outer HTML</option>
                        <option value="coordinates_url">📍 Coordinates (Maps)</option>
                        <option value="whatsapp_url">💬 WhatsApp Number</option>
                        <option value="phone_reveal">📞 Phone (Auto-Reveal)</option>
                        <option value="clipboard">📋 Clipboard Data</option>
                      </select>
                    </div>
                  </div>
                ))}
              </div>

              <div className="actions">
                <button onClick={() => setStep(3)} className="btn btn-secondary">
                  ← Edit Selection ({selectedElements.length} items)
                </button>
                <div style={{ display: 'flex', gap: '8px' }}>
                  {loading && (
                    <button
                      onClick={() => { setLoading(false); setStep(5); setPreviewData({ isGrouped: true, rows: [] }); }}
                      className="btn btn-secondary"
                      title="Skip preview and go directly to configuration"
                    >
                      Skip Preview →
                    </button>
                  )}
                  <button onClick={previewSelectedElements} className="btn btn-primary" disabled={loading || selectedElements.length === 0}>
                    {loading ? 'Loading Preview...' : 'Preview Data →'}
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* Step 5: Configure & Preview */}
        {step === 5 && (
          <div className="step-content">
            <div className="two-column-layout">
              <div className="card">
                <h2>⚙️ Configuration</h2>

                {/* Pagination Preview Panel */}
                {paginationInfo && (
                  <div style={{
                    background: '#f0fdf4', border: '1px solid #86efac',
                    borderRadius: '8px', padding: '12px', marginBottom: '16px'
                  }}>
                    <div style={{ fontWeight: 700, color: '#166534', marginBottom: '6px', fontSize: '0.9rem' }}>
                      📄 Pagination Pattern Detected
                    </div>
                    <div style={{ fontSize: '0.85rem', color: '#14532d', fontFamily: 'monospace', background: '#dcfce7', padding: '6px 10px', borderRadius: '4px', marginBottom: '8px' }}>
                      {paginationInfo.pattern_type === 'url_pattern' && `URL: {base}/page-{n}`}
                      {paginationInfo.pattern_type === 'query_param' && `URL: ?${paginationInfo.param_name}={n}`}
                      {paginationInfo.pattern_type === 'next_button' && `Next button: ${paginationInfo.next_button_selector || 'detected'}`}
                      {paginationInfo.pattern_type === 'infinite_scroll' && `Infinite scroll`}
                      {!paginationInfo.pattern_type && 'Unknown'}
                    </div>
                    <div style={{ fontSize: '0.8rem', color: '#166534' }}>
                      Base URL: <span style={{ fontFamily: 'monospace' }}>{paginationInfo.base_url?.slice(0, 60)}...</span>
                    </div>
                    <div style={{ fontSize: '0.75rem', color: '#6b7280', marginTop: '4px' }}>
                      ✅ This pattern is locked — scraper will not re-detect per page
                    </div>
                  </div>
                )}

                {/* Container Count Preview */}
                {containerInfo && (
                  <div style={{
                    background: '#eff6ff', border: '1px solid #93c5fd',
                    borderRadius: '8px', padding: '12px', marginBottom: '16px'
                  }}>
                    <div style={{ fontWeight: 700, color: '#1e40af', marginBottom: '4px', fontSize: '0.9rem' }}>
                      📦 Container Info
                    </div>
                    <div style={{ fontSize: '0.85rem', color: '#1e3a8a' }}>
                      Detected <strong>{containerInfo.items_per_page}</strong> items per page
                      {scrapingConfig.maxItems > 0 && containerInfo.items_per_page > 0 && (
                        <> · Estimated <strong>{Math.ceil(scrapingConfig.maxItems / containerInfo.items_per_page)}</strong> pages needed</>
                      )}
                    </div>
                  </div>
                )}

                <div className="config-section">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '8px' }}>
                    <label style={{ margin: 0 }}>Extraction Limit</label>
                    <label className="checkbox-label" style={{ fontSize: '0.85rem' }}>
                      <input
                        type="checkbox"
                        checked={scrapingConfig.maxItems === 0}
                        onChange={(e) => setScrapingConfig({
                          ...scrapingConfig,
                          maxItems: e.target.checked ? 0 : 100
                        })}
                        style={{ width: '14px', height: '14px' }}
                      />
                      Extract All Data
                    </label>
                  </div>
                  {scrapingConfig.maxItems !== 0 ? (
                    <div style={{ position: 'relative' }}>
                      <input
                        type="number"
                        value={scrapingConfig.maxItems}
                        onChange={(e) => setScrapingConfig({
                          ...scrapingConfig,
                          maxItems: parseInt(e.target.value) || 100
                        })}
                        min="1"
                        max="1000000"
                        className="input"
                        placeholder="Number of items to extract"
                      />
                      <span style={{ position: 'absolute', right: '12px', top: '50%', transform: 'translateY(-50%)', color: '#94a3b8', fontSize: '0.8rem' }}>
                        items
                      </span>
                    </div>
                  ) : (
                    <div className="badge" style={{ display: 'block', textAlign: 'center', background: '#ecfdf5', color: '#059669', padding: '12px', borderRadius: '8px', border: '1px solid #10b981', fontWeight: 'bold' }}>
                      🚀 Unlimited Mode Enabled
                    </div>
                  )}
                </div>

                <div className="config-section">
                  <label>Lazy Loading Strategy</label>
                  <select
                    value={scrapingConfig.lazyLoadStrategy}
                    onChange={(e) => setScrapingConfig({
                      ...scrapingConfig,
                      lazyLoadStrategy: e.target.value
                    })}
                    className="select"
                  >
                    <option value="auto">Auto Detect</option>
                    <option value="scroll">Scroll to Load</option>
                    <option value="click">Click Load More</option>
                    <option value="wait">Wait for Load</option>
                    <option value="none">None</option>
                  </select>
                </div>

                <div className="config-section">
                  <label>Pagination Strategy</label>
                  <select
                    value={scrapingConfig.paginationStrategy}
                    onChange={(e) => setScrapingConfig({
                      ...scrapingConfig,
                      paginationStrategy: e.target.value
                    })}
                    className="select"
                  >
                    <option value="auto">Auto Detect</option>
                    <option value="next_button">Next Button</option>
                    <option value="page_numbers">Page Numbers</option>
                    <option value="infinite">Infinite Scroll</option>
                    <option value="none">None</option>
                  </select>
                </div>

                <ExportOptions
                  selectedFormat={exportFormat}
                  onFormatChange={setExportFormat}
                />

                <div className="checkboxes">
                  {/* Safe Mode Toggle */}
                  <label className={`checkbox-label ${scrapingConfig.safeMode ? 'safe-mode-badge' : ''}`}>
                    <input
                      type="checkbox"
                      checked={scrapingConfig.safeMode}
                      onChange={(e) => setScrapingConfig({
                        ...scrapingConfig,
                        safeMode: e.target.checked
                      })}
                    />
                    <span>🛡️ Safe Mode</span>
                    {scrapingConfig.safeMode && (
                      <span style={{ fontSize: '0.75rem', opacity: 0.8, marginLeft: '6px' }}>
                        (2 workers · 2s+ delay)
                      </span>
                    )}
                  </label>
                  <label className="checkbox-label">
                    <input
                      type="checkbox"
                      checked={scrapingConfig.handleLoadMore}
                      onChange={(e) => setScrapingConfig({
                        ...scrapingConfig,
                        handleLoadMore: e.target.checked
                      })}
                    />
                    Handle "Load More" buttons
                  </label>
                  <label className="checkbox-label">
                    <input
                      type="checkbox"
                      checked={scrapingConfig.handlePagination}
                      onChange={(e) => setScrapingConfig({
                        ...scrapingConfig,
                        handlePagination: e.target.checked
                      })}
                    />
                    Handle Pagination
                  </label>
                  <label className="checkbox-label">
                    <input
                      type="checkbox"
                      checked={scrapingConfig.headless}
                      onChange={(e) => setScrapingConfig({
                        ...scrapingConfig,
                        headless: e.target.checked
                      })}
                    />
                    Run in Background (Headless)
                  </label>
                </div>

                <div className="config-section" style={{ marginTop: '20px', borderTop: '1px solid rgba(255,255,255,0.1)', paddingTop: '15px' }}>
                  <SessionManager
                    scrapingConfig={scrapingConfig}
                    setScrapingConfig={setScrapingConfig}
                  />
                </div>
                <div className="checkboxes">
                  <label className="checkbox-label">
                    <input
                      type="checkbox"
                      checked={scrapingConfig.handleInfiniteScroll}
                      onChange={(e) => setScrapingConfig({
                        ...scrapingConfig,
                        handleInfiniteScroll: e.target.checked
                      })}
                    />
                    Handle Infinite Scroll
                  </label>
                </div>
              </div>

              <div className="card">
                <h2>👁️ Data Preview</h2>
                <DataPreview previewData={previewData} fields={selectedElements} />
              </div>
            </div>

            <div className="card actions-card">
              <div className="actions" style={{ flexDirection: 'column', gap: '12px' }}>
                {scrapingConfig.storageState ? (
                  <div style={{ background: 'rgba(16, 185, 129, 0.1)', border: '1px solid rgba(16, 185, 129, 0.3)', color: '#10b981', padding: '10px', borderRadius: '8px', fontSize: '0.85rem', textAlign: 'center' }}>
                    🔑 <strong>Authenticated Session:</strong> Storage state will be injected into all browser contexts.
                  </div>
                ) : (
                  <div style={{ background: 'rgba(245, 158, 11, 0.1)', border: '1px solid rgba(245, 158, 11, 0.3)', color: '#f59e0b', padding: '10px', borderRadius: '8px', fontSize: '0.85rem', textAlign: 'center' }}>
                    ⌛ <strong>Anonymous Session:</strong> No authentication provided. If the site requires login, extraction may fail.
                  </div>
                )}
                <div style={{ display: 'flex', gap: '12px', width: '100%' }}>
                  <button onClick={() => setStep(4)} className="btn btn-secondary">
                    ← Back
                  </button>
                  <div style={{ flex: 1, display: 'flex', gap: '12px' }}>
                    <button
                      onClick={startScraping}
                      className="btn btn-premium"
                      disabled={loading}
                      style={{ flex: 1 }}
                    >
                      {loading ? 'Starting...' : scrapingConfig.safeMode ? '🛡️ Safe Scrape' : 'Standard Scrape'}
                    </button>
                    <button
                      onClick={startFastScraping}
                      className="btn btn-success btn-fast-glow"
                      disabled={loading}
                      style={{ flex: 1 }}
                      title="Super-fast parallel scraping with auto-pagination detection"
                    >
                      {loading ? 'Starting...' : '⚡ Fast Scrape (Auto-Pagination)'}
                    </button>
                  </div>
                </div>
                <div className="fast-scrape-info">
                  <strong>⚡ Fast Scrape:</strong> Automatically detects pagination and scrapes up to 50 pages concurrently with 10 parallel workers. No manual page URL configuration needed!
                  {scrapingConfig.safeMode && <span style={{ color: '#f59e0b', display: 'block', marginTop: '4px' }}>🛡️ Safe Mode active — using 2 workers with longer delays.</span>}
                </div>
              </div>
            </div>
          </div>
        )}

        {/* Step 6: Scraping Progress & Results */}
        {step === 6 && currentJob && (
          <div className="step-content">
            <ScrapingProgress
              job={currentJob}
              onDownload={downloadResults}
              onReset={resetApp}
              onStop={() => stopScraping(currentJob.job_id)}
              exportFormat={exportFormat}
              onGoBack={() => setStep(5)}
            />
          </div>
        )}
      </div>

    </div>
  );
}

export default App;
