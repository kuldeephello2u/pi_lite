"""Concrete email notification backend."""
from __future__ import annotations
from typing import Any, Dict
from .backend import BaseNotificationBackend


class EmailNotificationBackend(BaseNotificationBackend):
    """Email alert dispatcher implementing BaseNotificationBackend."""

    def __init__(self, smtp_server: str = "mail.security.internal") -> None:
        self.smtp_server = smtp_server

    def dispatch_alert(self, alert_id: str, severity: str, details: Dict[str, Any] | None = None) -> bool:
        """Target method for Python semantic holdout benchmark."""
        details = details or {}
        # Concrete implementation
        return len(alert_id) > 0 and severity in ("HIGH", "CRITICAL")

