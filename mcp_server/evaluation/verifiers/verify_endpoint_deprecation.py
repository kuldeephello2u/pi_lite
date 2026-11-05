"""Independent acceptance test suite for Task C: API Endpoint Deprecation."""
import os
from pathlib import Path


def get_target_root() -> Path:
    wt = os.environ.get("TARGET_WORKTREE")
    if wt:
        return Path(wt).resolve()
    return Path.cwd().resolve()


def test_gateway_proxy_routes():
    """Verify gateway proxy routes /v1/checkout and deprecates /api/checkout."""
    root = get_target_root()
    route_path = root / "tests" / "fixtures" / "topology_evaluation" / "archetype_d_polyglot_platform" / "services" / "gateway_proxy" / "index.js"
    assert route_path.exists(), f"Missing gateway routes file: {route_path}"
    content = route_path.read_text(encoding="utf-8")
    assert "/v1/checkout" in content, "Gateway routes missing /v1/checkout route"
    assert "Deprecation" in content or "Sunset" in content, "Gateway routes missing deprecation headers"


def test_api_documentation_updated():
    """Verify API documentation documents new route and deprecation."""
    root = get_target_root()
    doc_path = root / "docs" / "api.md"
    assert doc_path.exists(), f"Missing API documentation: {doc_path}"
    content = doc_path.read_text(encoding="utf-8")
    assert "/v1/checkout" in content, "Documentation missing /v1/checkout reference"

