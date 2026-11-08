"""Negative Control 1: AuditLogger in unrelated package."""
from __future__ import annotations


class AuditLogger:
    """Negative control class in audit module."""

    def dispatch_alert(self, audit_code: str, level: str) -> bool:
        """Negative control method: identical name dispatch_alert on unrelated class."""
        return True

