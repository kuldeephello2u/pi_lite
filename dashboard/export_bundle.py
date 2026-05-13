#!/usr/bin/env python3
import json
import shutil
import tempfile
import zipfile
from pathlib import Path
import os

def create_bundle(root_path: str | None = None):
    from summary import DEFAULT_ROOT
    root = Path(root_path or DEFAULT_ROOT).resolve()
    base = root / ".pi_lite"
    
    # Create temp workspace
    tmp_dir = Path(tempfile.mkdtemp())
    bundle_dir = tmp_dir / "pi_lite_bundle"
    bundle_dir.mkdir()
    
    # Copy telemetry data
    if base.exists():
        for item in ["logs", "reports", "snapshots"]:
            src = base / item
            if src.exists():
                if src.is_dir():
                    shutil.copytree(src, bundle_dir / item, dirs_exist_ok=True)
                else:
                    shutil.copy2(src, bundle_dir / item)
                    
    # Generate a fresh summary
    from summary import build_summary
    summary = build_summary(str(root))
    (bundle_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    
    # Create zip
    zip_name = f"pi_lite_diagnostic_{summary.get('context', {}).get('project_name', 'unknown')}.zip"
    zip_path = Path(tempfile.gettempdir()) / zip_name
    
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for file in bundle_dir.rglob("*"):
            if file.is_file():
                zipf.write(file, file.relative_to(bundle_dir))
                
    shutil.rmtree(tmp_dir)
    return zip_path

if __name__ == "__main__":
    path = create_bundle()
    print(f"Bundle created: {path}")
