"""Negative Control: AuditLogger has process_order but is completely unrelated to OrderService."""
from __future__ import annotations
from typing import Any, Dict


class AuditLogger:
    """Logs system events. Negative control for process_order matching."""

    def __init__(self, log_channel: str = "audit_stdout") -> None:
        self.log_channel = log_channel

    def process_order(self, audit_entry_id: str, context: Dict[str, Any] | None = None) -> bool:
        """Negative control method: identical name to OrderService.process_order but unrelated."""
        # Unrelated implementation
        return True

