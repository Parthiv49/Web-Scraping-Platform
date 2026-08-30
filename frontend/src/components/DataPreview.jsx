import React from 'react';

function DataPreview({ previewData, fields }) {
  if (!previewData || Object.keys(previewData).length === 0) {
    return (
      <div className="preview-empty">
        <p>No preview data available</p>
        <p className="help-text">Select elements to see preview</p>
      </div>
    );
  }

  let fieldNames = [];
  let rows = [];
  let maxRows = 0;

  if (previewData.isGrouped) {
    rows = Array.isArray(previewData.rows) ? previewData.rows : [];
    maxRows = rows.length;

    if (fields && fields.length > 0) {
      // Use the exact order from the user's field definition
      fieldNames = fields.map(f => f.tag?.tag_name || f.name);

      // Also add any extra fields returned by the backend that aren't in the definition
      // (ignore internal fields starting with _)
      const allFields = new Set(fieldNames);
      rows.forEach(row => {
        if (row) {
          Object.keys(row).forEach(key => {
            if (key && !key.startsWith('_')) allFields.add(key);
          });
        }
      });
      fieldNames = Array.from(allFields);
    } else {
      // Collect ALL unique field names from ALL rows
      const allFields = new Set();
      rows.forEach(row => {
        if (row) {
          Object.keys(row).forEach(key => {
            if (key && !key.startsWith('_')) allFields.add(key);
          });
        }
      });
      fieldNames = Array.from(allFields);
    }
  } else {
    // Transform data: grouping by index
    fieldNames = Object.keys(previewData);

    // Determine max rows
    fieldNames.forEach(field => {
      const len = previewData[field]?.sample_data?.length || 0;
      if (len > maxRows) maxRows = len;
    });

    // Build rows
    for (let i = 0; i < maxRows; i++) {
      const row = {};
      fieldNames.forEach(field => {
        row[field] = previewData[field]?.sample_data?.[i] || "";
      });
      rows.push(row);
    }
  }

  // detect empty cells in grouped mode which could make table appear misaligned
  const hasMissingInGrouped = previewData.isGrouped && rows.some(row =>
    fieldNames.some(field => row[field] === null || row[field] === undefined || row[field] === "")
  );

  // The backend sets a notice when the page itself never rendered (anti-bot stub,
  // login wall). Blank cells then mean "blocked", not "bad selector", so show the
  // real reason instead of sending the user off to fix selectors that are fine.
  const notice = previewData.notice;

  return (
    <div className="data-preview">
      <div className="preview-header">
        <h3>Preview Results ({maxRows} items)</h3>
        {notice && (
          <div className="misalignment-warning">
            ⚠️ <strong>Page did not load:</strong> {notice}
          </div>
        )}
        {maxRows > 0 && (
          <>
            {!previewData.isGrouped && fieldNames.some(f => previewData[f]?.sample_data?.length < maxRows * 0.7) && (
              <div className="misalignment-warning">
                ⚠️ <strong>Potential Misalignment:</strong> Some fields have fewer matches than others.
                Try using "Grouped Extraction" or clicking broader elements.
              </div>
            )}

            {!notice && hasMissingInGrouped && (
              <div className="misalignment-warning">
                ⚠️ <strong>Missing Values Detected:</strong> Some rows contain empty values. This
                can make the table look mis‑aligned – verify your selectors or try drilling the
                target field deeper.
              </div>
            )}
          </>
        )}
        <p className="subtitle">This is how your data will look in JSON/CSV</p>
      </div>

      <div className="preview-table-container">
        <table className="preview-table">
          <thead>
            <tr>
              <th className="index-col">#</th>
              {fieldNames.map(field => (
                <th key={field}>{field}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, idx) => (
              <tr key={idx}>
                <td className="index-col">{idx + 1}</td>
                {fieldNames.map(field => {
                  const isClean = field.endsWith('_clean');
                  const isSourceUrl = field === 'Source URL';
                  const cellValue = row[field];
                  return (
                    <td
                      key={field}
                      title={cellValue || ''}
                      className={isClean ? 'clean-col' : isSourceUrl ? 'source-url-col' : ''}
                    >
                      {cellValue ? (
                        <>
                          {isClean && <span className="ai-badge">✨ AI Refined</span>}
                          {isSourceUrl ? (
                            <a href={cellValue} target="_blank" rel="noopener noreferrer">
                              {(() => {
                                try {
                                  const u = new URL(cellValue);
                                  const segs = u.pathname.split('/').filter(Boolean);
                                  return segs.length > 1 ? `/${segs.slice(-2).join('/')}` : u.pathname;
                                } catch { return cellValue.substring(0, 40) + '...'; }
                              })()}
                            </a>
                          ) : (
                            cellValue.length > 60 ? cellValue.substring(0, 60) + '...' : cellValue
                          )}
                        </>
                      ) : (
                        <span className="empty-val">(empty)</span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="json-preview" style={{ maxWidth: '100%', overflow: 'hidden' }}>
        <details>
          <summary>View as JSON</summary>
          <pre style={{ maxHeight: '300px', overflowY: 'auto', overflowX: 'hidden', whiteSpace: 'pre-wrap', wordBreak: 'break-word', padding: '12px', borderRadius: '4px', border: '1px solid #1e293b' }}>
            {JSON.stringify(rows.slice(0, 3), null, 2)}
            {rows.length > 3 ? `\n... ${rows.length - 3} more items` : ''}
          </pre>
        </details>
      </div>
    </div>
  );
}

export default DataPreview;
