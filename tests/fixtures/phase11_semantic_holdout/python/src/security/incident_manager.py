"""Incident manager calling EmailNotificationBackend directly and polymorphically."""
from __future__ import annotations
from typing import Any, Dict, List
from .alerts.backend import BaseNotificationBackend
from .alerts.email import EmailNotificationBackend


class IncidentManager:
    """Manages active security incidents."""

    def __init__(self, email_backend: EmailNotificationBackend | None = None) -> None:
        self.email_backend = email_backend or EmailNotificationBackend()

    def report_critical_incident(self, incident_id: str, message: str) -> bool:
        """Direct static invocation on EmailNotificationBackend."""
        return self.email_backend.dispatch_alert(incident_id, "CRITICAL", {"msg": message})

    def broadcast_to_backends(self, backends: List[BaseNotificationBackend], alert_id: str) -> int:
        """Indirect polymorphic dispatch over base class backends."""
        successes = 0
        for b in backends:
            if b.dispatch_alert(alert_id, "HIGH", {"broadcast": True}):
                successes += 1
        return successes

