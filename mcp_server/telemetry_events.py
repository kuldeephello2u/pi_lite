"""
Pi Lite Structured Telemetry Event Models and Validation (v2)

Defines versioned schemas, validation invariants, serialization, and migration
for developer telemetry events.
"""

from dataclasses import dataclass, field, asdict
from typing import Any, Optional, Sequence


@dataclass
class TestsRunEvent:
    """
    Structured representation of a tests_run telemetry event (schema v2).
    
    Distinguishes telemetry recording success from test execution success.
    All execution fields are agent-reported via MCP tool invocation.
    """
    __test__ = False  # Prevent pytest from treating this model as a test case
    event: str = "tests_run"
    schema_version: str = "2"
    framework: Optional[str] = None
    command: Optional[str] = None
    passed: Optional[int] = None
    failed: Optional[int] = None
    errors: Optional[int] = None
    skipped: Optional[int] = None
    duration_ms: Optional[float] = None
    exit_code: Optional[int] = None
    suites: Optional[list[str]] = None
    coverage_pct: Optional[float] = None
    test_success: bool = True
    provenance: str = "agent_reported"
    agent: str = "antigravity"
    task_id: Optional[str] = None
    session_id: Optional[str] = None
    workspace: Optional[str] = None
    intent: Optional[str] = None

    def validate(self) -> None:
        """
        Validates all fields against schema invariants.
        Fails closed with ValueError upon detecting invalid metric values.
        """
        # Validate schema_version
        if self.schema_version not in ("1", "2"):
            raise ValueError(
                f"Unsupported schema_version: '{self.schema_version}'. Supported versions: '1', '2'."
            )

        # Validate non-negative test counts
        for field_name in ("passed", "failed", "errors", "skipped"):
            val = getattr(self, field_name)
            if val is not None:
                if isinstance(val, bool) or not isinstance(val, int):
                    raise ValueError(f"Field '{field_name}' must be an integer, got {type(val).__name__}.")
                if val < 0:
                    raise ValueError(f"Field '{field_name}' must be a non-negative integer, got {val}.")

        # Validate execution duration
        if self.duration_ms is not None:
            if isinstance(self.duration_ms, bool) or not isinstance(self.duration_ms, (int, float)):
                raise ValueError(
                    f"Field 'duration_ms' must be a numeric value, got {type(self.duration_ms).__name__}."
                )
            if self.duration_ms < 0:
                raise ValueError(f"Field 'duration_ms' must be non-negative, got {self.duration_ms}.")

        # Validate exit code
        if self.exit_code is not None:
            if isinstance(self.exit_code, bool) or not isinstance(self.exit_code, int):
                raise ValueError(f"Field 'exit_code' must be an integer, got {type(self.exit_code).__name__}.")

        # Validate suites list
        if self.suites is not None:
            if not isinstance(self.suites, (list, tuple)):
                raise ValueError(f"Field 'suites' must be a list of strings, got {type(self.suites).__name__}.")
            for idx, item in enumerate(self.suites):
                if not isinstance(item, str):
                    raise ValueError(f"Field 'suites[{idx}]' must be a string, got {type(item).__name__}.")

        # Validate coverage percentage
        if self.coverage_pct is not None:
            if isinstance(self.coverage_pct, bool) or not isinstance(self.coverage_pct, (int, float)):
                raise ValueError(
                    f"Field 'coverage_pct' must be a float/number, got {type(self.coverage_pct).__name__}."
                )
            if not (0.0 <= self.coverage_pct <= 100.0):
                raise ValueError(
                    f"Field 'coverage_pct' must be between 0.0 and 100.0, got {self.coverage_pct}."
                )

    def determine_test_success(self, reported_success: bool = True) -> bool:
        """
        Determines the actual test execution outcome based on reported counts,
        exit codes, and explicit boolean flags.
        """
        # If any failures, errors, or non-zero exit codes are recorded, test execution failed
        if self.failed is not None and self.failed > 0:
            return False
        if self.errors is not None and self.errors > 0:
            return False
        if self.exit_code is not None and self.exit_code != 0:
            return False
        if not reported_success:
            return False
        return True

    def to_dict(self, exclude_none: bool = False) -> dict[str, Any]:
        """Serializes to a clean dictionary suitable for JSON logging and API responses."""
        self.validate()
        d = asdict(self)
        # Drop None values for optional v2 fields when in v1 mode to maintain legacy cleanliness
        if self.schema_version == "1":
            for k in (
                "framework", "command", "passed", "failed", "errors",
                "skipped", "duration_ms", "exit_code", "suites", "coverage_pct"
            ):
                d.pop(k, None)
        if exclude_none:
            return {k: v for k, v in d.items() if v is not None}
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TestsRunEvent":
        """
        Deserializes a telemetry record from dict, supporting both historical v1
        and structured v2 formats.
        """
        schema_ver = str(data.get("schema_version", "1"))
        
        # Legacy v1 records
        if schema_ver == "1":
            event = cls(
                event="tests_run",
                schema_version="1",
                test_success=bool(data.get("success", True)),
                agent=data.get("agent", "antigravity"),
                task_id=data.get("task_id"),
                session_id=data.get("session_id"),
                workspace=data.get("workspace"),
                intent=data.get("intent"),
            )
            event.validate()
            return event

        # v2 records
        suites_raw = data.get("suites")
        suites = list(suites_raw) if isinstance(suites_raw, (list, tuple)) else None
        
        event = cls(
            event=data.get("event", "tests_run"),
            schema_version="2",
            framework=data.get("framework"),
            command=data.get("command"),
            passed=data.get("passed"),
            failed=data.get("failed"),
            errors=data.get("errors"),
            skipped=data.get("skipped"),
            duration_ms=data.get("duration_ms"),
            exit_code=data.get("exit_code"),
            suites=suites,
            coverage_pct=data.get("coverage_pct"),
            test_success=bool(data.get("test_success", data.get("success", True))),
            provenance=data.get("provenance", "agent_reported"),
            agent=data.get("agent", "antigravity"),
            task_id=data.get("task_id"),
            session_id=data.get("session_id"),
            workspace=data.get("workspace"),
            intent=data.get("intent"),
        )
        event.validate()
        return event
