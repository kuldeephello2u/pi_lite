"""Order Service implementation."""
from __future__ import annotations
from typing import Any, Dict


class OrderService:
    """Manages order lifecycle and transactions."""

    def __init__(self, service_name: str = "primary_order_service") -> None:
        self.service_name = service_name

    def process_order(self, order_id: str, payload: Dict[str, Any] | None = None) -> Dict[str, Any]:
        """Core target method for Phase 11 semantic dependency benchmark."""
        payload = payload or {}
        return {
            "status": "PROCESSED",
            "order_id": order_id,
            "service": self.service_name,
            "item_count": payload.get("count", 1),
        }

