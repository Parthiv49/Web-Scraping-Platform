import React from 'react';

function ExportOptions({ selectedFormat, onFormatChange }) {
  const formats = [
    { value: 'json', label: 'JSON', icon: '📄' },
    { value: 'csv', label: 'CSV', icon: '📊' },
    { value: 'excel', label: 'Excel', icon: '📗' },
    { value: 'xml', label: 'XML', icon: '📋' }
  ];

  return (
    <div className="export-options">
      <label>Export Format</label>
      <div className="format-grid">
        {formats.map(format => (
          <div
            key={format.value}
            className={`format-option ${selectedFormat === format.value ? 'selected' : ''}`}
            onClick={() => onFormatChange(format.value)}
          >
            <span className="format-icon">{format.icon}</span>
            <span className="format-label">{format.label}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export default ExportOptions;
