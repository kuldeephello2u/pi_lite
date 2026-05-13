#!/usr/bin/env python3
import json
import zipfile
import os
from pathlib import Path
from datetime import datetime

def create_bundle(base_dir=".pi_lite", output_dir=None):
    base = Path(base_dir)
    if output_dir is None:
        output_dir = base / "exports"
    
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = output_dir / f"pi_lite_bundle_{timestamp}.zip"
    
    files_to_include = [
        base / "reports" / "latest_status.json",
        base / "reports" / "latest_benchmark.json",
        base / "reports" / "verification_report.json",
        base / "logs" / "current" / "mcp_tools.jsonl",
        base / "logs" / "current" / "agent_outcomes.jsonl",
    ]
    
    # Also include the dynamic summary
    from summary import build_summary
    summary_data = build_summary()
    
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in files_to_include:
            if p.exists():
                zf.write(p, arcname=p.relative_to(base.parent if base.parent != base else base))
        
        zf.writestr("dashboard_summary.json", json.dumps(summary_data, indent=2))
        
    return zip_path

if __name__ == "__main__":
    path = create_bundle()
    print(json.dumps({"bundle_created": str(path)}))
