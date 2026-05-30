import os
import yaml
from typing import Dict, Any, List

class MissionControl:
    def __init__(self, workspace_root: str):
        self.workspace_root = workspace_root

    def prepare_mission(self, objective: str) -> Dict[str, Any]:
        # 1. Match concept based on objective keywords
        concept = self._match_concept(objective)

        # 2. Load Knowledge Pack data
        kpack = self._load_knowledge_pack(concept)

        # 3. Load Readiness Score
        from mcp_server.agent_readiness_advisor import AgentReadinessAdvisor
        advisor = AgentReadinessAdvisor(self.workspace_root)
        readiness = advisor.scan_readiness()

        # 4. Determine risk level
        risk = "MEDIUM"
        if concept in ["Real-Time Broadcast", "Market Data Ingestion", "MPS Detection"]:
            risk = "HIGH"

        # 5. Build mission brief
        return {
            "objective": objective,
            "concept": concept or "General Exploration",
            "readiness": {
                "score": readiness["summary"]["readiness_score"],
                "verdict": readiness["summary"]["verdict"]
            },
            "risk_level": risk,
            "read_first": kpack.get("files", []),
            "contracts": kpack.get("contracts", []),
            "tests": kpack.get("tests", []),
            "verify": kpack.get("verify", []),
            "invariants": kpack.get("invariants", [])
        }

    def _match_concept(self, objective: str) -> str | None:
        obj_lower = objective.lower()
        if any(w in obj_lower for w in ["websocket", "broadcast", "payload", "socket", "syndicator"]):
            return "Real-Time Broadcast"
        if any(w in obj_lower for w in ["feed", "ingest", "upstox", "auth", "login", "token", "fetcher", "broker"]):
            return "Market Data Ingestion"
        if any(w in obj_lower for w in ["mps", "greeks", "volume", "oi", "color", "tier", "transformer", "compute"]):
            return "MPS Detection"
        return None

    def _load_knowledge_pack(self, concept: str | None) -> Dict[str, Any]:
        if not concept:
            return {}

        paths = [
            os.path.join(self.workspace_root, ".agents", "KNOWLEDGE_PACKS.yaml"),
            os.path.join(self.workspace_root, ".pi_lite", "KNOWLEDGE_PACKS.yaml")
        ]
        for p in paths:
            if os.path.exists(p):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        data = yaml.safe_load(f)
                    kpacks = data.get("knowledge_packs", [])
                    if isinstance(kpacks, list):
                        for kp in kpacks:
                            if kp.get("concept") == concept:
                                return kp
                except Exception:
                    pass
        return {}
