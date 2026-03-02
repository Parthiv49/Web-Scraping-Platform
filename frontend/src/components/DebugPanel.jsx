import React, { useState, useEffect } from 'react';
import navigationRecorder from '../services/navigationRecorder';
import './DebugPanel.css';

const API_BASE = process.env.REACT_APP_API_BASE || "http://localhost:8001/api";

export default function DebugPanel({ isVisible, onClose }) {
  const [debugInfo, setDebugInfo] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const loadDebugInfo = async () => {
    setLoading(true);
    setError(null);
    try {
      // Get navigation summary
      const summary = await navigationRecorder.getSummary();
      
      // Get current session info
      const sessionId = navigationRecorder.getSessionId();
      
      // Get current depth
      const currentDepth = navigationRecorder.getCurrentDepth();
      
      setDebugInfo({
        sessionId,
        currentDepth,
        summary,
        timestamp: new Date().toISOString()
      });
    } catch (err) {
      setError('Failed to load debug info: ' + err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (isVisible) {
      loadDebugInfo();
      const interval = setInterval(loadDebugInfo, 2000); // Update every 2 seconds
      return () => clearInterval(interval);
    }
  }, [isVisible]);

  if (!isVisible) return null;

  return (
    <div className="debug-panel">
      <div className="debug-header">
        <h3>🐛 Debug Panel</h3>
        <button onClick={onClose} className="debug-close">×</button>
      </div>
      
      {loading && <div className="debug-loading">Loading debug info...</div>}
      {error && <div className="debug-error">{error}</div>}
      
      {debugInfo && (
        <div className="debug-content">
          <div className="debug-section">
            <h4>Session Info</h4>
            <div className="debug-item">
              <strong>Session ID:</strong> <code>{debugInfo.sessionId}</code>
            </div>
            <div className="debug-item">
              <strong>Current Depth:</strong> <span className="debug-value">{debugInfo.currentDepth}</span>
            </div>
            <div className="debug-item">
              <strong>Last Updated:</strong> <span className="debug-value">{debugInfo.timestamp}</span>
            </div>
          </div>

          <div className="debug-section">
            <h4>Navigation Summary</h4>
            <div className="debug-grid">
              <div className="debug-stat">
                <span className="debug-label">Actions Recorded:</span>
                <span className="debug-value">{debugInfo.summary?.total_actions || 0}</span>
              </div>
              <div className="debug-stat">
                <span className="debug-label">Pages Visited:</span>
                <span className="debug-value">{debugInfo.summary?.visited_urls || debugInfo.summary?.pages_visited || 0}</span>
              </div>
              <div className="debug-stat">
                <span className="debug-label">Max Depth:</span>
                <span className="debug-value">{debugInfo.summary?.max_depth || debugInfo.summary?.navigation_depth || 0}</span>
              </div>
              <div className="debug-stat">
                <span className="debug-label">Pages with Fields:</span>
                <span className="debug-value">{debugInfo.summary?.depth_pages || Object.keys(debugInfo.summary?.field_selections || {}).length || 0}</span>
              </div>
            </div>
          </div>

          {debugInfo.summary?.action_types && Object.keys(debugInfo.summary.action_types).length > 0 && (
            <div className="debug-section">
              <h4>Action Types</h4>
              <div className="debug-actions">
                {Object.entries(debugInfo.summary.action_types).map(([type, count]) => (
                  <span key={type} className="debug-action-badge">
                    {type}: <strong>{count}</strong>
                  </span>
                ))}
              </div>
            </div>
          )}

          {debugInfo.summary?.field_selections && Object.keys(debugInfo.summary.field_selections).length > 0 && (
            <div className="debug-section">
              <h4>Field Selections by Page</h4>
              <div className="debug-field-selections">
                {Object.entries(debugInfo.summary.field_selections).map(([url, fields]) => (
                  <div key={url} className="debug-field-group">
                    <div className="debug-url"><strong>URL:</strong> {url}</div>
                    <div className="debug-fields">
                      {fields.map((field, idx) => (
                        <div key={idx} className="debug-field-item">
                          <span className="debug-field-name">{field.name || field.tag?.tag_name || 'Unknown'}</span>
                          <span className="debug-field-selector">{field.selector}</span>
                          <span className="debug-field-attr">{field.attribute}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="debug-actions">
            <button onClick={loadDebugInfo} className="debug-btn">
              🔄 Refresh
            </button>
            <button onClick={() => console.log('Debug Info:', debugInfo)} className="debug-btn">
              📝 Log to Console
            </button>
          </div>
        </div>
      )}
    </div>
  );
}