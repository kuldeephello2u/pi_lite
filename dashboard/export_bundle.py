#!/usr/bin/env python3
import json
import zipfile
import os
from pathlib import Path
from datetime import datetime

from summary import build_summary, get_telemetry_logs, get_outcome_logs, BASE, ROOT

def create_bundle(output_dir=None):
    base = BASE
    if output_dir is None:
        output_dir = base / "exports"
    
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    
    summary_data = build_summary()
    
    project = "unknown"
    if summary_data.get("context"):
        project = summary_data["context"].get("project_name", "unknown")
    
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = output_dir / f"pi_lite_{project}_{timestamp}.zip"
    
    files_to_include = [
        base / "reports" / "latest_status.json",
        base / "reports" / "latest_benchmark.json",
        base / "reports" / "verification_report.json",
    ]
    
    # Add telemetry logs discovered by summary
    files_to_include.extend(get_telemetry_logs())
    files_to_include.extend(get_outcome_logs())
    
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        project_root = base.resolve().parent
        for p in files_to_include:
            p = Path(p).resolve()
            if p.exists():
                try:
                    arcname = p.relative_to(project_root)
                except ValueError:
                    arcname = p.name
                zf.write(p, arcname=arcname)
        
        zf.writestr("dashboard_summary.json", json.dumps(summary_data, indent=2))
        
    return zip_path

if __name__ == "__main__":
    path = create_bundle()
    print(json.dumps({"bundle_created": str(path)}))
