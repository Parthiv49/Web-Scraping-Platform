/**
 * MultiDepthWizard.jsx
 * ====================
 * Visual configuration wizard for multi-page depth scraping.
 *
 * Features
 * --------
 * • Depth tree builder — add/remove depth levels (List → Detail → Sub-detail…)
 * • Per-depth field manager — name + CSS selector + attribute per field
 * • Per-depth pagination config — type, selector, max pages
 * • Live validation — warns on missing selectors before scrape
 * • JSON template preview — shows the raw NavigationTemplate that will be sent
 * • "Use Recording" mode — integrates with the existing NavigationRecorder flow
 *
 * Props
 * -----
 * startUrl        : string  — pre-filled start URL
 * onTemplateReady : fn(template) — called when user clicks "Start Scraping"
 * onCancel        : fn()
 */

import React, { useState, useCallback } from "react";
import "./MultiDepthWizard.css";

// ─────────────────────────────────────────────────────────────────────────────
// Constants
// ─────────────────────────────────────────────────────────────────────────────

const PAGINATION_TYPES = [
  { value: "none", label: "None" },
  { value: "next_button", label: "Next Button" },
  { value: "load_more", label: "Load More Button" },
  { value: "infinite_scroll", label: "Infinite Scroll" },
  { value: "page_numbers", label: "Page Number Links" },
  { value: "spa_navigation", label: "URL Pattern (page=N)" },
];

const ATTRIBUTES = [
  { value: "text", label: "Text Content" },
  { value: "href", label: "href (link)" },
  { value: "src", label: "src (image)" },
  { value: "alt", label: "alt (image alt)" },
  { value: "title", label: "title" },
  { value: "html", label: "Inner HTML" },
  { value: "data-*", label: "data-* attribute" },
  { value: "coordinates_url", label: "📍 Coordinates (Maps)" },
  { value: "clipboard", label: "📋 Clipboard Data" },
];

const DEPTH_LABELS = ["List Page", "Detail Page", "Sub-detail Page", "Level 4", "Level 5"];

const DEPTH_COLORS = ["#6366f1", "#10b981", "#f59e0b", "#ef4444", "#8b5cf6"];

const DEFAULT_FIELD = () => ({
  id: Math.random().toString(36).slice(2),
  name: "",
  selector: "",
  attribute: "text",
  isList: false,
});

const DEFAULT_PAGINATION = () => ({
  type: "none",
  next_selector: "",
  max_pages: 50,
  wait_after: 2.0,
});

const DEFAULT_DEPTH = (index) => ({
  id: Math.random().toString(36).slice(2),
  label: DEPTH_LABELS[index] || `Level ${index + 1}`,
  fields: [DEFAULT_FIELD()],
  pagination: DEFAULT_PAGINATION(),
  item_container_selector: "",
  item_selector: "",
  link_selector: "a",
  scroll_required: false,
  max_items: 100,
});

// ─────────────────────────────────────────────────────────────────────────────
// Sub-components
// ─────────────────────────────────────────────────────────────────────────────

function FieldRow({ field, onChange, onRemove, depthColor }) {
  return (
    <div className="mdw-field-row">
      <div className="mdw-field-dot" style={{ background: depthColor }} />

      <input
        className="mdw-input mdw-field-name"
        placeholder="Field name (e.g. title)"
        value={field.name}
        onChange={(e) => onChange({ ...field, name: e.target.value })}
      />

      <input
        className="mdw-input mdw-field-selector"
        placeholder="CSS selector (e.g. h1.product-name)"
        value={field.selector}
        onChange={(e) => onChange({ ...field, selector: e.target.value })}
      />

      <select
        className="mdw-select"
        value={field.attribute}
        onChange={(e) => onChange({ ...field, attribute: e.target.value })}
      >
        {ATTRIBUTES.map((a) => (
          <option key={a.value} value={a.value}>{a.label}</option>
        ))}
      </select>

      <label className="mdw-check-label">
        <input
          type="checkbox"
          checked={field.isList}
          onChange={(e) => onChange({ ...field, isList: e.target.checked })}
        />
        List
      </label>

      <button className="mdw-btn-icon mdw-btn-remove" onClick={onRemove} title="Remove field">
        ×
      </button>
    </div>
  );
}

function PaginationConfig({ config, onChange }) {
  const needsSelector = ["next_button", "load_more"].includes(config.type);

  return (
    <div className="mdw-pagination-config">
      <div className="mdw-row">
        <label className="mdw-label">Pagination Type</label>
        <select
          className="mdw-select"
          value={config.type}
          onChange={(e) => onChange({ ...config, type: e.target.value })}
        >
          {PAGINATION_TYPES.map((t) => (
            <option key={t.value} value={t.value}>{t.label}</option>
          ))}
        </select>
      </div>

      {needsSelector && (
        <div className="mdw-row">
          <label className="mdw-label">
            {config.type === "next_button" ? "Next Button Selector" : "Load More Selector"}
          </label>
          <input
            className="mdw-input"
            placeholder='e.g. a[rel="next"] or button:has-text("Load more")'
            value={config.next_selector}
            onChange={(e) => onChange({ ...config, next_selector: e.target.value })}
          />
        </div>
      )}

      {config.type === "spa_navigation" && (
        <div className="mdw-row">
          <label className="mdw-label">First paginated URL</label>
          <input
            className="mdw-input"
            placeholder="e.g. https://example.com/products?page=2"
            value={config.next_selector}
            onChange={(e) => onChange({ ...config, next_selector: e.target.value })}
          />
        </div>
      )}

      {config.type !== "none" && (
        <div className="mdw-row">
          <label className="mdw-label">Max Pages</label>
          <input
            className="mdw-input mdw-input-sm"
            type="number"
            min="1"
            max="1000"
            value={config.max_pages}
            onChange={(e) => onChange({ ...config, max_pages: parseInt(e.target.value) || 50 })}
          />
          <span className="mdw-hint">pages</span>
        </div>
      )}
    </div>
  );
}

function DepthCard({ depth, index, color, onChange, onRemove, canRemove }) {
  const [expanded, setExpanded] = useState(true);
  const [showPagination, setShowPagination] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);

  const updateField = (fieldId, updated) => {
    onChange({
      ...depth,
      fields: depth.fields.map((f) => (f.id === fieldId ? updated : f)),
    });
  };

  const removeField = (fieldId) => {
    onChange({ ...depth, fields: depth.fields.filter((f) => f.id !== fieldId) });
  };

  const addField = () => {
    onChange({ ...depth, fields: [...depth.fields, DEFAULT_FIELD()] });
  };

  return (
    <div className="mdw-depth-card" style={{ "--depth-color": color }}>
      {/* Card header */}
      <div className="mdw-depth-header" onClick={() => setExpanded(!expanded)}>
        <div className="mdw-depth-badge" style={{ background: color }}>
          {index + 1}
        </div>
        <h3 className="mdw-depth-title">{depth.label}</h3>
        <span className="mdw-depth-meta">
          {depth.fields.length} field{depth.fields.length !== 1 ? "s" : ""}
          {depth.pagination.type !== "none" && (
            <span className="mdw-badge-pagination">+ pagination</span>
          )}
        </span>
        <div className="mdw-depth-actions">
          {canRemove && (
            <button
              className="mdw-btn-icon mdw-btn-danger"
              onClick={(e) => { e.stopPropagation(); onRemove(); }}
              title="Remove this depth level"
            >
              Remove level
            </button>
          )}
          <span className="mdw-chevron">{expanded ? "▲" : "▼"}</span>
        </div>
      </div>

      {/* Card body */}
      {expanded && (
        <div className="mdw-depth-body">

          {/* Container selectors (for list levels) */}
          {index === 0 && (
            <div className="mdw-section">
              <div className="mdw-section-title">
                <span className="mdw-section-icon">🗂</span> Item Container
              </div>
              <div className="mdw-row">
                <label className="mdw-label">Container selector</label>
                <input
                  className="mdw-input"
                  placeholder='e.g. ul.products  or  div.grid'
                  value={depth.item_container_selector}
                  onChange={(e) =>
                    onChange({ ...depth, item_container_selector: e.target.value })
                  }
                />
              </div>
              <div className="mdw-row">
                <label className="mdw-label">Item selector</label>
                <input
                  className="mdw-input"
                  placeholder='e.g. li.product-card  or  div.item'
                  value={depth.item_selector}
                  onChange={(e) =>
                    onChange({ ...depth, item_selector: e.target.value })
                  }
                />
              </div>
              <div className="mdw-row">
                <label className="mdw-label">Link selector inside item</label>
                <input
                  className="mdw-input mdw-input-sm"
                  placeholder="a"
                  value={depth.link_selector}
                  onChange={(e) =>
                    onChange({ ...depth, link_selector: e.target.value })
                  }
                />
              </div>
            </div>
          )}

          {/* Fields */}
          <div className="mdw-section">
            <div className="mdw-section-title">
              <span className="mdw-section-icon">🏷</span> Fields to extract
              <span className="mdw-section-hint"> — scraped from every {depth.label.toLowerCase()}</span>
            </div>

            <div className="mdw-field-header">
              <span>Name</span>
              <span>CSS Selector</span>
              <span>Attribute</span>
              <span>List?</span>
              <span />
            </div>

            {depth.fields.map((f) => (
              <FieldRow
                key={f.id}
                field={f}
                depthColor={color}
                onChange={(updated) => updateField(f.id, updated)}
                onRemove={() => removeField(f.id)}
              />
            ))}

            <button className="mdw-btn-add" onClick={addField}>
              + Add field
            </button>
          </div>

          {/* Pagination toggle */}
          <div className="mdw-section">
            <button
              className={`mdw-btn-toggle ${showPagination ? "active" : ""}`}
              onClick={() => setShowPagination(!showPagination)}
            >
              📄 Pagination settings {showPagination ? "▲" : "▼"}
            </button>

            {showPagination && (
              <PaginationConfig
                config={depth.pagination}
                onChange={(updated) => onChange({ ...depth, pagination: updated })}
              />
            )}
          </div>

          {/* Advanced options */}
          <div className="mdw-section">
            <button
              className={`mdw-btn-toggle ${showAdvanced ? "active" : ""}`}
              onClick={() => setShowAdvanced(!showAdvanced)}
            >
              ⚙️ Advanced {showAdvanced ? "▲" : "▼"}
            </button>

            {showAdvanced && (
              <div className="mdw-advanced">
                <div className="mdw-row">
                  <label className="mdw-label">Max items this level</label>
                  <input
                    className="mdw-input mdw-input-sm"
                    type="number"
                    min="1"
                    value={depth.max_items}
                    onChange={(e) =>
                      onChange({ ...depth, max_items: parseInt(e.target.value) || 100 })
                    }
                  />
                </div>
                <div className="mdw-row">
                  <label className="mdw-check-label">
                    <input
                      type="checkbox"
                      checked={depth.scroll_required}
                      onChange={(e) =>
                        onChange({ ...depth, scroll_required: e.target.checked })
                      }
                    />
                    Scroll to load lazy content on this level
                  </label>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Template Preview modal
// ─────────────────────────────────────────────────────────────────────────────

function TemplatePreview({ template, onClose }) {
  return (
    <div className="mdw-modal-overlay" onClick={onClose}>
      <div className="mdw-modal" onClick={(e) => e.stopPropagation()}>
        <div className="mdw-modal-header">
          <h3>NavigationTemplate JSON</h3>
          <button className="mdw-btn-icon" onClick={onClose}>×</button>
        </div>
        <pre className="mdw-json-preview">
          {JSON.stringify(template, null, 2)}
        </pre>
        <div className="mdw-modal-footer">
          <button
            className="mdw-btn mdw-btn-secondary"
            onClick={() => {
              navigator.clipboard.writeText(JSON.stringify(template, null, 2));
            }}
          >
            📋 Copy JSON
          </button>
          <button className="mdw-btn mdw-btn-primary" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Validation
// ─────────────────────────────────────────────────────────────────────────────

function validate(startUrl, depths) {
  const errors = [];

  if (!startUrl || !startUrl.startsWith("http")) {
    errors.push("Please enter a valid start URL (must start with http).");
  }

  depths.forEach((depth, i) => {
    const label = depth.label || `Level ${i + 1}`;
    if (i === 0 && !depth.item_selector) {
      errors.push(`${label}: Item selector is required on the List Page.`);
    }
    depth.fields.forEach((f, fi) => {
      if (!f.name.trim()) {
        errors.push(`${label} / Field ${fi + 1}: Field name is required.`);
      }
      if (!f.selector.trim()) {
        errors.push(`${label} / Field ${fi + 1}: CSS selector is required.`);
      }
    });
  });

  return errors;
}

// ─────────────────────────────────────────────────────────────────────────────
// Template builder (depths → NavigationTemplate dict)
// ─────────────────────────────────────────────────────────────────────────────

function buildTemplate(startUrl, depths) {
  const extract_rules = [];

  depths.forEach((depth, depthIndex) => {
    depth.fields.forEach((f) => {
      extract_rules.push({
        field: f.name,
        selector: f.selector,
        depth: depthIndex,
        attribute: f.attribute,
        extraction_type: f.extraction_type || (f.attribute === 'coordinates_url' ? 'coordinates' : f.attribute === 'clipboard' ? 'clipboard' : 'standard'),
        is_list: f.isList,
      });
    });
  });

  const root = depths[0] || {};

  const paginationForDepth = (depth) => {
    if (!depth || depth.pagination.type === "none") return null;
    return {
      type: depth.pagination.type,
      next_selector: depth.pagination.next_selector || null,
      load_more_selector: depth.pagination.type === "load_more"
        ? depth.pagination.next_selector
        : null,
      max_pages: depth.pagination.max_pages,
      wait_after_action: depth.pagination.wait_after || 2.0,
      scroll_threshold: 0.85,
    };
  };

  const depthTemplates = depths.slice(1).map((depth, i) => ({
    start_url: startUrl,
    item_container: depth.item_container_selector || null,
    item_selector: depth.item_selector || null,
    extract_rules: [],  // rolled up into root extract_rules with depth index
    pagination: paginationForDepth(depth),
    max_depth: i + 1,
    actions: [],
  }));

  return {
    start_url: startUrl,
    item_container: root.item_container_selector || null,
    item_selector: root.item_selector || null,
    link_selector: root.link_selector || "a",
    extract_rules,
    pagination: paginationForDepth(root),
    depth_templates: depthTemplates,
    max_depth: depths.length - 1,
    actions: [],
    _meta: {
      built_by: "MultiDepthWizard",
      depths: depths.length,
    },
  };
}

// ─────────────────────────────────────────────────────────────────────────────
// Main wizard component
// ─────────────────────────────────────────────────────────────────────────────

export default function MultiDepthWizard({ startUrl = "", onTemplateReady, onCancel }) {
  const [url, setUrl] = useState(startUrl);
  const [depths, setDepths] = useState([DEFAULT_DEPTH(0)]);
  const [errors, setErrors] = useState([]);
  const [preview, setPreview] = useState(null);
  const [dedup, setDedup] = useState(true);
  const [maxItems, setMaxItems] = useState(500);
  const [requestDelay, setRequestDelay] = useState(0.6);

  // ── Depth management ──────────────────────────────────────────────────────

  const updateDepth = useCallback((id, updated) => {
    setDepths((prev) => prev.map((d) => (d.id === id ? updated : d)));
  }, []);

  const addDepth = () => {
    if (depths.length >= 5) return;
    setDepths((prev) => [...prev, DEFAULT_DEPTH(prev.length)]);
  };

  const removeDepth = (id) => {
    setDepths((prev) => prev.filter((d) => d.id !== id));
  };

  // ── Template actions ──────────────────────────────────────────────────────

  const handlePreview = () => {
    const tpl = buildTemplate(url, depths);
    setPreview(tpl);
  };

  const handleStart = () => {
    const errs = validate(url, depths);
    if (errs.length) {
      setErrors(errs);
      return;
    }
    setErrors([]);
    const tpl = buildTemplate(url, depths);
    onTemplateReady({
      template: tpl,
      start_url: url,
      max_items: maxItems,
      deduplicate: dedup,
      request_delay: requestDelay,
    });
  };

  // ── Depth tree visual ─────────────────────────────────────────────────────

  const DepthTree = () => (
    <div className="mdw-tree">
      {depths.map((d, i) => (
        <React.Fragment key={d.id}>
          <div
            className="mdw-tree-node"
            style={{ borderColor: DEPTH_COLORS[i] }}
          >
            <span
              className="mdw-tree-dot"
              style={{ background: DEPTH_COLORS[i] }}
            />
            <span className="mdw-tree-label">{d.label}</span>
            <span className="mdw-tree-fields">
              {d.fields.filter((f) => f.name).map((f) => f.name).join(", ") || "no fields yet"}
            </span>
          </div>
          {i < depths.length - 1 && (
            <div className="mdw-tree-connector">
              <span>↓ click into item</span>
            </div>
          )}
        </React.Fragment>
      ))}

      {depths.length < 5 && (
        <button className="mdw-tree-add" onClick={addDepth}>
          + Add depth level
        </button>
      )}
    </div>
  );

  // ── Render ────────────────────────────────────────────────────────────────

  return (
    <div className="mdw-root">
      {/* Header */}
      <div className="mdw-header">
        <div className="mdw-header-left">
          <h2 className="mdw-title">🕸 Multi-Depth Scraping Wizard</h2>
          <p className="mdw-subtitle">
            Configure how deep the scraper should navigate and what to extract at each level.
          </p>
        </div>
        {onCancel && (
          <button className="mdw-btn mdw-btn-ghost" onClick={onCancel}>
            ← Back
          </button>
        )}
      </div>

      {/* URL row */}
      <div className="mdw-url-row">
        <label className="mdw-label mdw-label-lg">🌐 Start URL</label>
        <input
          className="mdw-input mdw-input-url"
          type="url"
          placeholder="https://example.com/products"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
        />
      </div>

      {/* Two-column layout */}
      <div className="mdw-layout">

        {/* Left: depth tree */}
        <div className="mdw-sidebar">
          <div className="mdw-sidebar-title">Navigation Depth Tree</div>
          <DepthTree />

          {/* Global scrape options */}
          <div className="mdw-global-options">
            <div className="mdw-sidebar-title" style={{ marginTop: 20 }}>Global Options</div>

            <div className="mdw-row">
              <label className="mdw-label">Max total items</label>
              <input
                className="mdw-input mdw-input-sm"
                type="number"
                min="1"
                value={maxItems}
                onChange={(e) => setMaxItems(parseInt(e.target.value) || 500)}
              />
            </div>

            <div className="mdw-row">
              <label className="mdw-label">Request delay (s)</label>
              <input
                className="mdw-input mdw-input-sm"
                type="number"
                step="0.1"
                min="0.1"
                value={requestDelay}
                onChange={(e) => setRequestDelay(parseFloat(e.target.value) || 0.6)}
              />
            </div>

            <div className="mdw-row">
              <label className="mdw-check-label">
                <input
                  type="checkbox"
                  checked={dedup}
                  onChange={(e) => setDedup(e.target.checked)}
                />
                Deduplicate (skip duplicate URLs / content)
              </label>
            </div>
          </div>
        </div>

        {/* Right: depth cards */}
        <div className="mdw-main">
          {depths.map((depth, i) => (
            <DepthCard
              key={depth.id}
              depth={depth}
              index={i}
              color={DEPTH_COLORS[i]}
              onChange={(updated) => updateDepth(depth.id, updated)}
              onRemove={() => removeDepth(depth.id)}
              canRemove={depths.length > 1}
            />
          ))}

          {depths.length < 5 && (
            <button className="mdw-btn-add-depth" onClick={addDepth}>
              + Add Depth Level
            </button>
          )}
        </div>
      </div>

      {/* Validation errors */}
      {errors.length > 0 && (
        <div className="mdw-errors">
          <strong>⚠️ Please fix the following before starting:</strong>
          <ul>
            {errors.map((e, i) => <li key={i}>{e}</li>)}
          </ul>
        </div>
      )}

      {/* Footer actions */}
      <div className="mdw-footer">
        <button className="mdw-btn mdw-btn-ghost" onClick={handlePreview}>
          👁 Preview Template JSON
        </button>
        <button className="mdw-btn mdw-btn-primary" onClick={handleStart}>
          🚀 Start Multi-Depth Scraping
        </button>
      </div>

      {/* Template JSON modal */}
      {preview && (
        <TemplatePreview template={preview} onClose={() => setPreview(null)} />
      )}
    </div>
  );
}
