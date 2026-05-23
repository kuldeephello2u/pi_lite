# Path Translation Layer for Pi-Lite

import os
import re
import json
import logging
from typing import List, Dict, Any, Tuple

logger = logging.getLogger("pi_lite.path_translator")

def is_subpath(parent: str, child: str) -> bool:
    """Check if the child path is strictly inside or equal to the parent directory, boundary-aware."""
    parent = os.path.normpath(os.path.abspath(parent))
    child = os.path.normpath(os.path.abspath(child))
    if parent == child:
        return True
    parent_dir = parent if parent.endswith(os.sep) else parent + os.sep
    return child.startswith(parent_dir)

class PathTranslator:
    def __init__(self, workspace_root: str):
        self.workspace_root = os.path.normpath(os.path.abspath(workspace_root))
        self.enabled = False
        self.mappings: List[Dict[str, str]] = []
        self._load_config()

    def _load_config(self):
        # 1. Try metadata.json
        meta_json_path = os.path.join(self.workspace_root, "metadata.json")
        if os.path.exists(meta_json_path):
            try:
                with open(meta_json_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    telemetry = data.get("telemetry", {})
                    path_mappings = telemetry.get("path_mappings", {})
                    if path_mappings.get("enabled", False):
                        self.enabled = True
                        self.mappings = path_mappings.get("mappings", [])
                        logger.info(f"Loaded path mappings from metadata.json: {self.mappings}")
                        self._sort_mappings()
                        return
            except Exception as e:
                logger.error(f"Failed to parse metadata.json path mappings: {e}")

        # 2. Try .pi-invariants.yaml
        yaml_path = os.path.join(self.workspace_root, ".pi-invariants.yaml")
        if os.path.exists(yaml_path):
            try:
                import yaml
                with open(yaml_path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f)
                    if isinstance(data, dict):
                        telemetry = data.get("telemetry", {})
                        path_mappings = telemetry.get("path_mappings", {})
                        if path_mappings.get("enabled", False):
                            self.enabled = True
                            self.mappings = path_mappings.get("mappings", [])
                            logger.info(f"Loaded path mappings from .pi-invariants.yaml: {self.mappings}")
                            self._sort_mappings()
                            return
            except ImportError:
                # Basic line-by-line parsing fallback if yaml module is missing
                try:
                    with open(yaml_path, "r", encoding="utf-8") as f:
                        lines = f.readlines()
                    # Basic extraction logic for simple key-value patterns
                    in_mappings = False
                    current_mapping = {}
                    for line in lines:
                        clean = line.strip()
                        if clean.startswith("path_mappings:"):
                            self.enabled = True
                        if clean.startswith("mappings:"):
                            in_mappings = True
                        if in_mappings and clean.startswith("-"):
                            if current_mapping:
                                self.mappings.append(current_mapping)
                                current_mapping = {}
                        parts = clean.split(":", 1)
                        if len(parts) == 2:
                            k = parts[0].strip().strip("-").strip()
                            v = parts[1].strip().strip('"').strip("'")
                            if k in ["container_path", "host_path"]:
                                current_mapping[k] = v
                    if current_mapping:
                        self.mappings.append(current_mapping)
                    if self.enabled and self.mappings:
                        logger.info(f"Loaded path mappings via fallback parsing from .pi-invariants.yaml: {self.mappings}")
                        self._sort_mappings()
                except Exception as ex:
                    logger.error(f"Failed parsing .pi-invariants.yaml fallback: {ex}")
            except Exception as e:
                logger.error(f"Failed parsing yaml config: {e}")

    def _sort_mappings(self):
        # Sort by longest container_path descending to guarantee that specific mappings win
        self.mappings.sort(key=lambda x: len(x.get("container_path", "")), reverse=True)

    def _split_suffix(self, path_str: str) -> Tuple[str, str]:
        """Split line and column suffixes (e.g. file.py:123:45 or file.py:123) from the main path."""
        match = re.match(r"^(.+?)(:\d+(:\d+)?)$", path_str)
        if match:
            return match.group(1), match.group(2)
        return path_str, ""

    def to_host(self, path: str) -> str:
        """Translate a virtual/container path to a normalized host path inside workspace_root."""
        if not self.enabled or not self.mappings:
            return path

        original_path, suffix = self._split_suffix(path)
        original_norm = os.path.normpath(original_path)

        for mapping in self.mappings:
            c_path = os.path.normpath(mapping.get("container_path", ""))
            h_path = os.path.normpath(mapping.get("host_path", ""))

            # Boundary-aware matching
            if original_norm == c_path:
                translated = os.path.normpath(os.path.join(self.workspace_root, h_path))
                if is_subpath(self.workspace_root, translated):
                    return translated + suffix
            elif original_norm.startswith(c_path + os.sep) or c_path == ".":
                rel = os.path.relpath(original_norm, c_path)
                translated = os.path.normpath(os.path.join(self.workspace_root, h_path, rel))
                if is_subpath(self.workspace_root, translated):
                    return translated + suffix
                else:
                    logger.warning(f"Translated path escapes workspace root: {translated}")

        return path

    def to_container(self, path: str) -> str:
        """Translate a local host path to a virtual/container path."""
        if not self.enabled or not self.mappings:
            return path

        original_path, suffix = self._split_suffix(path)
        # Normalize and get absolute path on host
        abs_original = os.path.normpath(os.path.abspath(original_path))

        for mapping in self.mappings:
            c_path = os.path.normpath(mapping.get("container_path", ""))
            h_path = os.path.normpath(os.path.join(self.workspace_root, mapping.get("host_path", "")))

            if abs_original == h_path:
                return c_path + suffix
            elif is_subpath(h_path, abs_original):
                rel = os.path.relpath(abs_original, h_path)
                translated = os.path.normpath(os.path.join(c_path, rel))
                return translated + suffix

        return path

    def translate_object_paths(self, data: Any) -> Any:
        """Recursively translate all strings containing paths in a JSON-like object to host paths."""
        if isinstance(data, dict):
            return {self.translate_object_paths(k): self.translate_object_paths(v) for k, v in data.items()}
        elif isinstance(data, list):
            return [self.translate_object_paths(x) for x in data]
        elif isinstance(data, str):
            # Check if the string matches any mapping pattern
            for mapping in self.mappings:
                c_path = os.path.normpath(mapping.get("container_path", ""))
                # If the string contains or is a mapped path, translate it
                if data == c_path or data.startswith(c_path + "/") or data.startswith(c_path + "\\") or re.match(r"^" + re.escape(c_path) + r"(:\d+)?(:\d+)?$", data):
                    return self.to_host(data)
            return data
        return data
