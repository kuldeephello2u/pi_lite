import os
import logging
from pathlib import Path
from typing import Tuple, Optional

logger = logging.getLogger("pi_lite.skill_sync_expert")

class SkillSyncExpert:
    def __init__(self, project_root: str):
        self.project_root = Path(project_root).resolve()

    def normalize_candidate_path(self, path_str: str) -> Tuple[str, float, Optional[str]]:
        """
        Normalize a candidate path using a robust 5-step resolution strategy.
        Returns (normalized_path_str, confidence, warning_message).
        """
        if not path_str:
            return "", 0.0, "Empty path provided"

        # Basic cleanup: remove leading slash if it's not a real absolute system path
        clean_path = path_str.strip()
        
        # Step 1: Try exact path as absolute or direct relative to cwd
        p_exact = Path(clean_path)
        if p_exact.exists():
            return str(p_exact.resolve()), 1.0, None

        # Step 2: Try exact relative to project root
        p_proj = (self.project_root / clean_path).resolve()
        if p_proj.exists():
            return str(p_proj), 1.0, None

        # Helper to collapse duplicate segments like segment/segment/file.txt
        def remove_adjacent_duplicates(p_str: str) -> str:
            parts = Path(p_str).parts
            if not parts:
                return p_str
            collapsed = []
            for part in parts:
                if collapsed and part == collapsed[-1]:
                    continue
                collapsed.append(part)
            # Reconstruct path
            if len(collapsed) > 1 and collapsed[0].endswith(os.sep):
                return collapsed[0] + os.path.join(*collapsed[1:])
            return os.path.join(*collapsed)

        # Step 3: Check for duplicated root segment / adjacent duplicates
        collapsed_path_str = remove_adjacent_duplicates(clean_path)
        
        # E.g. backend/backend/planes -> backend/planes
        p_collapsed = Path(collapsed_path_str)
        if p_collapsed.exists():
            return str(p_collapsed.resolve()), 0.9, f"Resolved via duplicate segment collapse: '{path_str}' -> '{collapsed_path_str}'"

        p_collapsed_proj = (self.project_root / collapsed_path_str).resolve()
        if p_collapsed_proj.exists():
            return str(p_collapsed_proj), 0.9, f"Resolved via project-relative duplicate segment collapse: '{path_str}' -> '{collapsed_path_str}'"

        # E.g. /home/.../option-chain-app/backend/backend/planes -> collapse redundant middle folder
        # Let's check if the path starts with project_root and contains duplicates inside it
        try:
            resolved_clean = Path(clean_path).resolve()
            if str(resolved_clean).startswith(str(self.project_root)):
                rel_to_root = resolved_clean.relative_to(self.project_root)
                collapsed_rel = remove_adjacent_duplicates(str(rel_to_root))
                p_collapsed_deep = (self.project_root / collapsed_rel).resolve()
                if p_collapsed_deep.exists():
                    return str(p_collapsed_deep), 0.85, f"Resolved deep project path duplication: '{path_str}' -> '{p_collapsed_deep}'"
        except Exception:
            pass

        # Step 4: Handle project folder name prepended to path (e.g. option-chain-app/backend/...)
        proj_name = self.project_root.name
        parts = Path(clean_path).parts
        if parts and parts[0] == proj_name:
            sub_path = os.path.join(*parts[1:])
            p_sub = (self.project_root / sub_path).resolve()
            if p_sub.exists():
                return str(p_sub), 0.9, f"Removed redundant project-root folder name prefix: '{path_str}' -> '{sub_path}'"

        # Step 5: Fallback: path could not be resolved to an existing file
        # Check if parent directory exists to estimate confidence
        try:
            parent_exact = p_proj.parent
            if parent_exact.exists():
                return str(p_proj), 0.5, f"File does not exist, but parent directory found: '{p_proj}'"
        except Exception:
            pass

        return str(p_proj), 0.2, f"Could not verify existence of path: '{path_str}' (resolved target: '{p_proj}')"
