"""Checkout controller calling OrderService directly."""
from __future__ import annotations
from typing import Any, Dict
from .order_service import OrderService


class CheckoutController:
    """Handles checkout web requests and calls OrderService directly."""

    def __init__(self, order_service: OrderService | None = None) -> None:
        self.order_service = order_service or OrderService()

    def handle_checkout(self, order_id: str, items: Dict[str, Any]) -> Dict[str, Any]:
        """Direct call to OrderService.process_order."""
        # Direct invocation target
        result = self.order_service.process_order(order_id, items)
        return {
            "checkout_status": "SUCCESS",
            "order_details": result,
        }

