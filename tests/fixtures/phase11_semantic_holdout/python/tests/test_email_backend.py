"""Unit test covering EmailNotificationBackend."""
from __future__ import annotations
from src.security.alerts.email import EmailNotificationBackend


def test_email_backend_dispatch() -> None:
    backend = EmailNotificationBackend()
    res = backend.dispatch_alert("INC-999", "CRITICAL", {"detail": "firewall breach"})
    assert res is True

