"""
Export Manager - Export scraped data to various formats
"""
import csv
import json
import logging
import os
from datetime import datetime
from typing import Dict, Any, List, Optional
from openpyxl import Workbook
from xml.etree.ElementTree import Element, SubElement, tostring
import xml.dom.minidom

logger = logging.getLogger(__name__)


class ExportManager:
    """Handle data export to JSON, CSV, Excel, and XML formats"""
    
    def __init__(self, export_dir: str = "exports"):
        self.export_dir = export_dir
        os.makedirs(export_dir, exist_ok=True)
    
    def export_data(
        self,
        data: List[Dict],
        format: str,
        job_id: str,
        fields: List[Dict] = None,
        filename: str = None
    ) -> str:
        """
        Export data to specified format.
        
        Args:
            data: List of dictionaries to export
            format: 'json', 'csv', 'excel', 'xml'
            job_id: Job ID for naming
            fields: Field definitions (optional, for headers)
            filename: Custom filename (optional)
            
        Returns:
            Path to exported file
        """
        if not data:
            raise ValueError("No data to export")
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        if filename:
            base_name = filename
        else:
            base_name = f"{job_id}_{timestamp}"
        
        format = format.lower()
        
        if format == 'json':
            return self._export_json(data, base_name)
        elif format == 'csv':
            return self._export_csv(data, base_name, fields)
        elif format == 'excel':
            return self._export_excel(data, base_name, fields)
        elif format == 'xml':
            return self._export_xml(data, base_name, fields)
        else:
            raise ValueError(f"Unsupported format: {format}")
    
    def _export_json(self, data: List[Dict], base_name: str) -> str:
        """Export to JSON format"""
        filepath = os.path.join(self.export_dir, f"{base_name}.json")
        
        export_data = {
            "exported_at": datetime.now().isoformat(),
            "total_items": len(data),
            "items": data
        }
        
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(export_data, f, indent=2, ensure_ascii=False)
        
        logger.info(f"Exported JSON: {filepath}")
        return filepath
    
    def _export_csv(self, data: List[Dict], base_name: str, fields: List[Dict] = None) -> str:
        """Export to CSV format"""
        filepath = os.path.join(self.export_dir, f"{base_name}.csv")
        
        if not data:
            raise ValueError("No data to export")
        
        # Get headers from data or fields
        if fields:
            headers = [f.get('name', f'field_{i}') for i, f in enumerate(fields)]
        else:
            headers = list(data[0].keys()) if data else []
        
        with open(filepath, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=headers, extrasaction='ignore')
            writer.writeheader()
            for row in data:
                # Clean values for CSV
                clean_row = {}
                for k, v in row.items():
                    if isinstance(v, (dict, list)):
                        clean_row[k] = json.dumps(v)
                    elif v is None:
                        clean_row[k] = ''
                    else:
                        clean_row[k] = str(v)
                writer.writerow(clean_row)
        
        logger.info(f"Exported CSV: {filepath}")
        return filepath
    
    def _export_excel(self, data: List[Dict], base_name: str, fields: List[Dict] = None) -> str:
        """Export to Excel format"""
        filepath = os.path.join(self.export_dir, f"{base_name}.xlsx")
        
        if not data:
            raise ValueError("No data to export")
        
        wb = Workbook()
        ws = wb.active
        ws.title = "Data"
        
        # Headers
        if fields:
            headers = [f.get('name', f'field_{i}') for i, f in enumerate(fields)]
        else:
            headers = list(data[0].keys()) if data else []
        
        for col, header in enumerate(headers, 1):
            ws.cell(row=1, column=col, value=header)
        
        # Data rows
        for row_idx, row in enumerate(data, 2):
            for col_idx, (key, value) in enumerate(row.items(), 1):
                if isinstance(value, (dict, list)):
                    ws.cell(row=row_idx, column=col_idx, value=json.dumps(value))
                else:
                    ws.cell(row=row_idx, column=col_idx, value=value)
        
        wb.save(filepath)
        logger.info(f"Exported Excel: {filepath}")
        return filepath
    
    def _export_xml(self, data: List[Dict], base_name: str, fields: List[Dict] = None) -> str:
        """Export to XML format"""
        filepath = os.path.join(self.export_dir, f"{base_name}.xml")
        
        if not data:
            raise ValueError("No data to export")
        
        # Root element
        root = Element('export')
        
        # Metadata
        meta = SubElement(root, 'metadata')
        SubElement(meta, 'exported_at').text = datetime.now().isoformat()
        SubElement(meta, 'total_items').text = str(len(data))
        
        # Items
        items_elem = SubElement(root, 'items')
        
        for item in data:
            item_elem = SubElement(items_elem, 'item')
            for key, value in item.items():
                child = SubElement(item_elem, str(key).replace(' ', '_').lower())
                if isinstance(value, (dict, list)):
                    child.text = json.dumps(value)
                else:
                    child.text = str(value) if value else ''
        
        # Pretty print
        xml_str = tostring(root, encoding='unicode')
        dom = xml.dom.minidom.parseString(xml_str)
        pretty_xml = dom.toprettyxml(indent='  ')
        
        # Remove extra blank lines
        lines = [line for line in pretty_xml.split('\n') if line.strip()]
        
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))
        
        logger.info(f"Exported XML: {filepath}")
        return filepath
    
    def get_export_stats(self, filepath: str) -> Dict[str, Any]:
        """Get statistics about an exported file"""
        if not os.path.exists(filepath):
            return {"error": "File not found"}
        
        stats = {
            "filepath": filepath,
            "size_bytes": os.path.getsize(filepath),
        }
        
        if filepath.endswith('.json'):
            with open(filepath, 'r', encoding='utf-8') as f:
                data = json.load(f)
            stats["items"] = len(data.get('items', []))
        
        elif filepath.endswith('.csv'):
            with open(filepath, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                stats["items"] = sum(1 for _ in reader)
        
        return stats
