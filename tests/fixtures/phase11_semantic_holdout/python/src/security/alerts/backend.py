"""Abstract notification backend base class."""
from __future__ import annotations
from abc import ABC, abstractmethod
from typing import Any, Dict


class BaseNotificationBackend(ABC):
    """Abstract base class establishing the alert contract."""

    @abstractmethod
    def dispatch_alert(self, alert_id: str, severity: str, details: Dict[str, Any] | None = None) -> bool:
        """Abstract contract method."""
        pass

