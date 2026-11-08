"""Payment processor performing indirect dispatch."""
from __future__ import annotations
from typing import Protocol, Any, Dict
from .order_service import OrderService


class IOrderReceiver(Protocol):
    """Protocol for abstract order dispatch."""
    def process_order(self, order_id: str, payload: Dict[str, Any] | None = None) -> Dict[str, Any]:
        ...


class PaymentProcessor:
    """Dispatches order completion indirectly via interface protocol."""

    def __init__(self, handler: IOrderReceiver) -> None:
        self._handler = handler

    def complete_payment(self, payment_id: str, order_id: str) -> Dict[str, Any]:
        """Dispatches indirectly to IOrderReceiver.process_order."""
        response = self._handler.process_order(order_id, {"payment_id": payment_id})
        return {"payment_id": payment_id, "order": response}

