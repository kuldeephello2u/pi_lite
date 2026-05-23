import re
from pathlib import Path
from typing import List, Dict, Any

class StaleScriptWarning:
    def __init__(
        self,
        filepath: str,
        line_number: int,
        line_content: str,
        rule_id: str,
        severity: str,
        description: str,
        suggested_action: str
    ):
        self.filepath = filepath
        self.line_number = line_number
        self.line_content = line_content
        self.rule_id = rule_id
        self.severity = severity
        self.description = description
        self.suggested_action = suggested_action

    def to_dict(self) -> Dict[str, Any]:
        return {
            "filepath": self.filepath,
            "line_number": self.line_number,
            "line_content": self.line_content.strip(),
            "rule_id": self.rule_id,
            "severity": self.severity,
            "description": self.description,
            "suggested_action": self.suggested_action
        }

class StaleScriptExpert:
    def __init__(self, workspace_root: str):
        self.workspace_root = Path(workspace_root).resolve()

    def scan_scripts(self) -> List[StaleScriptWarning]:
        warnings = []
        scripts_dir = self.workspace_root / "scripts"
        if not scripts_dir.exists() or not scripts_dir.is_dir():
            return warnings

        # Walk through the scripts directory
        for path in scripts_dir.rglob("*.py"):
            if not path.is_file():
                continue
            
            try:
                content = path.read_text(encoding="utf-8")
            except Exception:
                continue

            lines = content.splitlines()
            
            # Check for file-level suppressions
            ignored_rules_for_file = set()
            for line in lines:
                m_file = re.search(r"#\s*pi-lite:\s*ignore-file(?:\s+([\w_]+))?", line, re.IGNORECASE)
                if m_file:
                    rule = m_file.group(1)
                    if rule:
                        ignored_rules_for_file.add(rule.lower())
                    else:
                        ignored_rules_for_file.add("all")

            if "all" in ignored_rules_for_file:
                continue

            has_testclient = "TestClient" in content or "testclient" in content.lower()
            has_asyncpg = "asyncpg" in content
            has_asyncio_run = "asyncio.run" in content

            for idx, line in enumerate(lines, start=1):
                # Check for line-level suppression
                ignored_rules_for_line = set()
                m_line = re.search(r"#\s*pi-lite:\s*ignore(?:\s+([\w_]+))?", line, re.IGNORECASE)
                if m_line:
                    rule = m_line.group(1)
                    if rule:
                        ignored_rules_for_line.add(rule.lower())
                    else:
                        ignored_rules_for_line.add("all")

                def add_warning(rule_id: str, severity: str, description: str, suggested_action: str):
                    rule_lower = rule_id.lower()
                    if rule_lower in ignored_rules_for_file or "all" in ignored_rules_for_file:
                        return
                    if rule_lower in ignored_rules_for_line or "all" in ignored_rules_for_line:
                        return
                    warnings.append(StaleScriptWarning(
                        filepath=str(path),
                        line_number=idx,
                        line_content=line,
                        rule_id=rule_id,
                        severity=severity,
                        description=description,
                        suggested_action=suggested_action
                    ))

                # Rule 1: Legacy Database Table references
                if "historical_candles" in line:
                    add_warning(
                        rule_id="legacy_db_table_reference",
                        severity="high",
                        description="References legacy/stale database table 'historical_candles' which has been renamed/deleted.",
                        suggested_action="Migrate table reference to 'candles' or 'market_data_snapshots' as defined in models.py."
                    )

                # Rule 2: Deprecated module import patterns
                if "from backend.db.database import get_db" in line or ("backend.db.database" in line and "import" in line):
                    add_warning(
                        rule_id="deprecated_import_pattern",
                        severity="medium",
                        description="References deprecated 'backend.db.database' module pattern.",
                        suggested_action="Import from appropriate SQLAlchemy db layers or standard app configurations."
                    )

                # Rule 3: Async Event Loop Collision (TestClient + asyncpg)
                if has_testclient and (has_asyncpg or has_asyncio_run) and ("TestClient" in line or "asyncio.run" in line):
                    add_warning(
                        rule_id="in_process_test_loop_collision",
                        severity="high",
                        description="Spawns in-process TestClient or asyncio.run runner in a file referencing asyncpg database connection pools.",
                        suggested_action="Use lightweight live HTTP smoke test execution (e.g. loopback curl calls) instead of heavy in-process loops to prevent loop contention."
                    )

        return warnings
