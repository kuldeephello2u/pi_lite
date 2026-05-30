import os
import yaml
import json
from typing import Dict, Any, List

class AgentReadinessAdvisor:
    def __init__(self, workspace_root: str):
        self.workspace_root = workspace_root

    def scan_readiness(self) -> Dict[str, Any]:
        context_score = self._check_context()
        knowledge_score = self._check_knowledge()
        contract_score = self._check_contracts()
        verification_score = self._check_verification()

        readiness_score = int(round((context_score + knowledge_score + contract_score + verification_score) / 4))
        
        if readiness_score >= 80:
            verdict = "READY"
        elif readiness_score >= 50:
            verdict = "VULNERABLE"
        else:
            verdict = "UNPREPARED"

        return {
            "summary": {
                "readiness_score": readiness_score,
                "verdict": verdict
            },
            "readiness": {
                "context_coverage": int(context_score),
                "knowledge_coverage": int(knowledge_score),
                "contract_coverage": int(contract_score),
                "verification_coverage": int(verification_score)
            }
        }

    def _check_context(self) -> float:
        # Check files: AGENTS.md, .antigravityrules, QUICKSTART.md, Makefile, task.md
        context_files = ["AGENTS.md", ".antigravityrules", "QUICKSTART.md", "Makefile", "task.md"]
        found = 0
        for f in context_files:
            if os.path.exists(os.path.join(self.workspace_root, f)):
                found += 1
        return (found / len(context_files)) * 100

    def _check_knowledge(self) -> float:
        # Check files: BUSINESS_LOGIC.yaml, KNOWLEDGE_PACKS.yaml
        knowledge_files = [
            (".agents/BUSINESS_LOGIC.yaml", ".pi_lite/business_logic.yaml"),
            (".agents/KNOWLEDGE_PACKS.yaml", ".pi_lite/KNOWLEDGE_PACKS.yaml")
        ]
        found = 0
        for opt1, opt2 in knowledge_files:
            if os.path.exists(os.path.join(self.workspace_root, opt1)) or os.path.exists(os.path.join(self.workspace_root, opt2)):
                found += 1
        return (found / len(knowledge_files)) * 100

    def _check_contracts(self) -> float:
        # Check files: openapi.json, binary_contract_schema.json
        contract_files = [
            ("docs/openapi.json", "backend/openapi.json", "openapi.json"),
            ("docs/binary_contract_schema.json", "binary_contract_schema.json")
        ]
        found = 0
        for opts in contract_files:
            if any(os.path.exists(os.path.join(self.workspace_root, opt)) for opt in opts):
                found += 1
        return (found / len(contract_files)) * 100

    def _check_verification(self) -> float:
        score = 0.0
        # 1. Config files (33%)
        configs = ["mypy.ini", "pyproject.toml", "ruff.toml", "setup.cfg", "analysis_options.yaml"]
        if any(os.path.exists(os.path.join(self.workspace_root, c)) for c in configs):
            score += 33.0

        # 2. Test directory exists and is populated (33%)
        test_dirs = ["tests", "backend/tests", "test"]
        test_dir_found = False
        for td in test_dirs:
            abs_td = os.path.join(self.workspace_root, td)
            if os.path.exists(abs_td) and os.path.isdir(abs_td):
                for root, dirs, files in os.walk(abs_td):
                    if any(f.endswith(".py") or f.endswith(".dart") or f.endswith(".rs") for f in files):
                        test_dir_found = True
                        break
            if test_dir_found:
                break
        if test_dir_found:
            score += 33.0

        # 3. Required checks files exist (34%)
        paths = [
            os.path.join(self.workspace_root, ".agents", "BUSINESS_LOGIC.yaml"),
            os.path.join(self.workspace_root, ".pi_lite", "business_logic.yaml")
        ]
        required_files = []
        has_business_logic = False
        for p in paths:
            if os.path.exists(p):
                has_business_logic = True
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        data = yaml.safe_load(f)
                    concepts = data.get("concepts", [])
                    if isinstance(concepts, list):
                        for c in concepts:
                            checks = c.get("required_checks", [])
                            for ch in checks:
                                tokens = ch.split()
                                for t in tokens:
                                    clean_t = t.strip("\"'")
                                    if clean_t.endswith(".py") or clean_t.endswith(".dart") or clean_t.endswith(".sh"):
                                        required_files.append(clean_t)
                except Exception:
                    pass
        if required_files:
            exist_count = sum(1 for rf in required_files if os.path.exists(os.path.join(self.workspace_root, rf)))
            score += (exist_count / len(required_files)) * 34.0
        elif has_business_logic:
            score += 34.0
        else:
            score += 0.0

        return score
