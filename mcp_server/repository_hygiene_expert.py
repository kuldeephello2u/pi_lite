import os
import re
import yaml
import json
from pathlib import Path
from typing import Dict, Any, List, Set, Tuple

class RepositoryHygieneExpert:
    def __init__(self, workspace_root: str):
        self.workspace_root = workspace_root

    def scan_hygiene(self) -> Dict[str, Any]:
        findings = []

        # Load business logic registry
        business_logic = self._load_business_logic()

        # 1. Check broken imports
        findings.extend(self._check_broken_imports())

        # 2. Check orphaned required checks
        findings.extend(self._check_orphaned_required_checks(business_logic))

        # Load OpenAPI schema
        openapi = self._load_openapi()

        # 3. Check route drift
        findings.extend(self._check_route_drift(business_logic, openapi))

        # 4. Check orphaned tests
        findings.extend(self._check_orphaned_tests(business_logic))

        # Calculate summary metrics
        findings_total = len(findings)
        abi_impact = 0
        for f in findings:
            sev = f.get("severity", "low")
            if sev == "high":
                abi_impact += 5
            elif sev == "medium":
                abi_impact += 3
            else:
                abi_impact += 1

        severity = "warning" if findings_total > 0 else "info"

        return {
            "summary": {
                "severity": severity,
                "findings_total": findings_total,
                "abi_impact": abi_impact
            },
            "findings": findings
        }

    def _load_business_logic(self) -> Dict[str, Any]:
        paths = [
            os.path.join(self.workspace_root, ".agents", "BUSINESS_LOGIC.yaml"),
            os.path.join(self.workspace_root, ".pi_lite", "business_logic.yaml")
        ]
        for p in paths:
            if os.path.exists(p):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        data = yaml.safe_load(f)
                    if isinstance(data, dict):
                        return data
                except Exception:
                    pass
        return {}

    def _load_openapi(self) -> Dict[str, Any]:
        paths = [
            os.path.join(self.workspace_root, "docs", "openapi.json"),
            os.path.join(self.workspace_root, "backend", "openapi.json"),
            os.path.join(self.workspace_root, "openapi.json")
        ]
        for p in paths:
            if os.path.exists(p):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        return json.load(f)
                except Exception:
                    pass
        return {}

    def _check_broken_imports(self) -> List[Dict[str, Any]]:
        findings = []
        exclude_dirs = {".venv", ".git", ".venv_audit", "alembic", "data", "logs", "node_modules", "build", ".mypy_cache", ".pytest_cache", ".pi_lite"}

        # Match legacy imports
        import_pattern = re.compile(r'(?:from|import)\s+(backend\.core' + r'\.core\.[a-zA-Z0-9_\.]+)')

        stale_map = {
            "transformer": "backend.planes.compute.transformer",
            "reversal": "backend.planes.compute.reversal",
            "greeks_calculator": "backend.planes.compute.transformer",
            "greeks_calculator_hybrid": "backend.planes.compute.transformer",
            "websocket_streamer": "backend.planes.delivery.ws_routes",
            "settings": "backend.planes.state.settings",
            "config": "backend.planes.state.settings",
            "lot_size_manager": "backend.planes.state.db_instrument_lookup",
            "async_fetcher": "backend.brokers.async_upstox_fetcher",
            "models": "backend.planes.state.models",
        }

        import_id_counter = 1
        for root_dir, dirs, files in os.walk(self.workspace_root):
            dirs[:] = [d for d in dirs if d not in exclude_dirs]

            for file in files:
                if not file.endswith(".py"):
                    continue
                file_path = os.path.join(root_dir, file)
                rel_path = os.path.relpath(file_path, self.workspace_root)

                try:
                    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                        lines = f.readlines()

                    for line_idx, line in enumerate(lines):
                        match = import_pattern.search(line)
                        if match:
                            imported_module = match.group(1)
                            parts = imported_module.split(".")
                            suffix = parts[-1] if parts else ""
                            suggestion = stale_map.get(suffix, "replace with correct planes module under backend/planes/...")

                            findings.append({
                                "id": f"HYG-IMPORT-{import_id_counter:03d}",
                                "type": "broken_import",
                                "file": rel_path,
                                "import": imported_module,
                                "severity": "high",
                                "suggestion": suggestion
                            })
                            import_id_counter += 1
                except Exception:
                    pass

        return findings

    def _check_orphaned_required_checks(self, business_logic: Dict[str, Any]) -> List[Dict[str, Any]]:
        findings = []
        concepts = business_logic.get("concepts", [])
        if not isinstance(concepts, list):
            if isinstance(concepts, dict):
                concepts = list(concepts.values())
            else:
                return findings

        check_id_counter = 1
        for concept in concepts:
            concept_title = concept.get("title", "unknown")
            required_checks = concept.get("required_checks", [])
            if not isinstance(required_checks, list):
                continue

            for check in required_checks:
                if not isinstance(check, str):
                    continue

                # Extract file token
                tokens = check.split()
                file_token = None
                for t in tokens:
                    clean_t = t.strip("\"'")
                    if clean_t.endswith(".py") or clean_t.endswith(".dart") or clean_t.endswith(".sh"):
                        file_token = clean_t
                        break

                if file_token:
                    file_abs = os.path.join(self.workspace_root, file_token)
                    if not os.path.exists(file_abs):
                        findings.append({
                            "id": f"HYG-CHECK-{check_id_counter:03d}",
                            "type": "orphaned_check",
                            "file": ".agents/BUSINESS_LOGIC.yaml",
                            "severity": "medium",
                            "suggestion": f"Create the missing file {file_token} or update required_checks in BUSINESS_LOGIC.yaml",
                            "metadata": {
                                "concept": concept_title,
                                "command": check,
                                "missing_file": file_token
                            }
                        })
                        check_id_counter += 1
        return findings

    def _check_route_drift(self, business_logic: Dict[str, Any], openapi: Dict[str, Any]) -> List[Dict[str, Any]]:
        findings = []
        if not openapi:
            return findings

        openapi_routes = set()
        paths = openapi.get("paths", {})
        for path, path_item in paths.items():
            for method in path_item.keys():
                if method.upper() in ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"]:
                    openapi_routes.add(f"{method.upper()} {path}")

        concepts = business_logic.get("concepts", [])
        if not isinstance(concepts, list):
            if isinstance(concepts, dict):
                concepts = list(concepts.values())
            else:
                return findings

        route_id_counter = 1
        for concept in concepts:
            concept_title = concept.get("title", "unknown")
            routes = concept.get("routes", [])
            if not isinstance(routes, list):
                continue

            for route in routes:
                if not isinstance(route, str):
                    continue

                parts = route.strip().split()
                if len(parts) != 2:
                    continue
                method, path = parts[0].upper(), parts[1]

                if path.startswith("/ws"):
                    continue

                route_key = f"{method} {path}"
                if route_key not in openapi_routes:
                    suggestion = "Update route in BUSINESS_LOGIC.yaml or backend routers"
                    actual_matches = []
                    for r in openapi_routes:
                        r_parts = r.split()
                        if len(r_parts) == 2 and r_parts[0] == method:
                            if "mps" in r_parts[1].lower() and "mps" in path.lower():
                                actual_matches.append(r)
                            elif "health" in r_parts[1].lower() and "health" in path.lower():
                                actual_matches.append(r)

                    if actual_matches:
                        suggestion = f"Update to match actual OpenAPI route: {actual_matches[0]}"

                    findings.append({
                        "id": f"HYG-ROUTE-{route_id_counter:03d}",
                        "type": "route_drift",
                        "file": ".agents/BUSINESS_LOGIC.yaml",
                        "severity": "medium",
                        "suggestion": suggestion,
                        "metadata": {
                            "concept": concept_title,
                            "route": route,
                            "reason": "Route defined in business logic is missing from OpenAPI schema"
                        }
                    })
                    route_id_counter += 1
        return findings

    def _check_orphaned_tests(self, business_logic: Dict[str, Any]) -> List[Dict[str, Any]]:
        findings = []
        root_tests_dir = os.path.join(self.workspace_root, "tests")
        if not os.path.exists(root_tests_dir):
            return findings

        mapped_content = set()
        concepts = business_logic.get("concepts", [])
        if not concepts:
            return findings
        if not isinstance(concepts, list):
            if isinstance(concepts, dict):
                concepts = list(concepts.values())
            else:
                return findings

        for concept in concepts:
            for f in concept.get("files", []):
                if isinstance(f, str):
                    mapped_content.add(f)
                    mapped_content.add(os.path.basename(f))
            for check in concept.get("required_checks", []):
                if isinstance(check, str):
                    mapped_content.add(check)
                    tokens = check.split()
                    for t in tokens:
                        clean_t = t.strip("\"'")
                        if clean_t.endswith(".py") or clean_t.endswith(".dart") or clean_t.endswith(".sh"):
                            mapped_content.add(clean_t)
                            mapped_content.add(os.path.basename(clean_t))
            for t in concept.get("tests", []):
                if isinstance(t, str):
                    mapped_content.add(t)
                    mapped_content.add(os.path.basename(t))

        test_id_counter = 1
        for root_dir, dirs, files in os.walk(root_tests_dir):
            for file in files:
                if not (file.endswith(".py") or file.endswith(".dart") or file.endswith(".sh")):
                    continue
                file_path = os.path.join(root_dir, file)
                rel_path = os.path.relpath(file_path, self.workspace_root)

                is_mapped = False
                for mapped in mapped_content:
                    if rel_path in mapped or mapped in rel_path or file in mapped:
                        is_mapped = True
                        break

                if not is_mapped:
                    findings.append({
                        "id": f"HYG-TEST-{test_id_counter:03d}",
                        "type": "orphaned_test",
                        "file": rel_path,
                        "severity": "low",
                        "suggestion": f"Map this test file under its corresponding concept in BUSINESS_LOGIC.yaml files or required_checks list"
                    })
                    test_id_counter += 1
        return findings
