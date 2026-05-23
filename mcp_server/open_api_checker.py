# OpenAPI Ingestion and Drift Detection Utility for Pi-Lite

import json
import logging
import urllib.request
import urllib.parse
from typing import Dict, Any, List, Tuple

logger = logging.getLogger("pi_lite.openapi_checker")

def normalize_json(obj: Any) -> Any:
    """Recursively normalize key order and sort list items for stable diffing."""
    if isinstance(obj, dict):
        return {k: normalize_json(v) for k, v in sorted(obj.items())}
    elif isinstance(obj, list):
        try:
            return sorted([normalize_json(x) for x in obj], key=lambda x: json.dumps(x, sort_keys=True))
        except Exception:
            return [normalize_json(x) for x in obj]
    return obj

def compare_openapi_schemas(committed: Dict[str, Any], generated: Dict[str, Any]) -> Tuple[List[str], List[str], List[str]]:
    """
    Compare committed and generated OpenAPI schemas.
    Returns lists of:
      - added_routes (e.g. "GET /api/new")
      - removed_routes (e.g. "POST /api/old")
      - changed_routes (e.g. "GET /api/items - parameter type changed")
    """
    added: List[str] = []
    removed: List[str] = []
    changed: List[str] = []

    committed_paths = committed.get("paths", {})
    generated_paths = generated.get("paths", {})

    # Check for removed or changed routes
    for path, path_item in committed_paths.items():
        if path not in generated_paths:
            for method in path_item.keys():
                if method.upper() in ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"]:
                    removed.append(f"{method.upper()} {path}")
            continue

        gen_item = generated_paths[path]
        for method, method_item in path_item.items():
            if method.upper() not in ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"]:
                continue
            if method not in gen_item:
                removed.append(f"{method.upper()} {path}")
                continue

            # Compare specific method schemas
            comm_norm = normalize_json(method_item)
            gen_norm = normalize_json(gen_item[method])
            if comm_norm != gen_norm:
                # Proactively diagnose changes
                reasons = []
                comm_params = {p.get("name"): p.get("in") for p in method_item.get("parameters", []) if isinstance(p, dict)}
                gen_params = {p.get("name"): p.get("in") for p in gen_item[method].get("parameters", []) if isinstance(p, dict)}
                
                # Check parameter additions/removals
                for p in gen_params:
                    if p not in comm_params:
                        reasons.append(f"added parameter '{p}'")
                for p in comm_params:
                    if p not in gen_params:
                        reasons.append(f"removed parameter '{p}'")
                        
                # Check type or schema changes in parameters
                comm_param_details = {p.get("name"): p.get("schema", {}) for p in method_item.get("parameters", []) if isinstance(p, dict)}
                gen_param_details = {p.get("name"): p.get("schema", {}) for p in gen_item[method].get("parameters", []) if isinstance(p, dict)}
                for p, p_schema in comm_param_details.items():
                    if p in gen_param_details and normalize_json(p_schema) != normalize_json(gen_param_details[p]):
                        reasons.append(f"parameter type changed for '{p}'")

                # Check request body changes
                comm_body = method_item.get("requestBody", {})
                gen_body = gen_item[method].get("requestBody", {})
                if normalize_json(comm_body) != normalize_json(gen_body):
                    reasons.append("request body schema changed")

                # Check response changes
                comm_resp = method_item.get("responses", {})
                gen_resp = gen_item[method].get("responses", {})
                if normalize_json(comm_resp) != normalize_json(gen_resp):
                    reasons.append("response schema changed")

                reason_str = ", ".join(reasons) if reasons else "schema details changed"
                changed.append(f"{method.upper()} {path} ({reason_str})")

    # Check for added routes
    for path, path_item in generated_paths.items():
        if path not in committed_paths:
            for method in path_item.keys():
                if method.upper() in ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"]:
                    added.append(f"{method.upper()} {path}")
            continue

        comm_item = committed_paths[path]
        for method in path_item.keys():
            if method.upper() not in ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"]:
                continue
            if method not in comm_item:
                added.append(f"{method.upper()} {path}")

    return added, removed, changed

def get_generated_openapi(workspace_root: str) -> Dict[str, Any]:
    """Dynamically load and invoke the workspace's FastAPI app factory to export the schema."""
    import sys
    import importlib
    
    orig_path = list(sys.path)
    orig_modules = dict(sys.modules)
    
    if workspace_root not in sys.path:
        sys.path.insert(0, workspace_root)
        
    try:
        app_factory_mod = importlib.import_module("backend.app_factory")
        create_app = getattr(app_factory_mod, "create_app")
        app = create_app(workspace_root)
        
        from fastapi.openapi.utils import get_openapi
        schema = get_openapi(
            title=app.title,
            version=app.version,
            openapi_version=app.openapi_version,
            description=app.description,
            routes=app.routes,
        )
        return schema
    except Exception as e:
        logger.error(f"Failed to generate OpenAPI schema offline: {e}")
        raise RuntimeError(f"FastAPI app factory import failed: {e}")
    finally:
        sys.path = orig_path
        sys.modules.clear()
        sys.modules.update(orig_modules)

def get_online_openapi(url: str) -> Dict[str, Any]:
    """Fetch the active OpenAPI schema from a running server URL."""
    if not url.endswith("openapi.json"):
        url = url.rstrip("/") + "/openapi.json"
    try:
        with urllib.request.urlopen(url, timeout=3.0) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except Exception as e:
        logger.error(f"Failed to fetch online OpenAPI schema from {url}: {e}")
        raise RuntimeError(f"Online server openapi fetch failed: {e}")
