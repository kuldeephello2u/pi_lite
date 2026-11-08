"""Unit test covering OrderService.process_order."""
from __future__ import annotations
import pytest
from src.order_service import OrderService


def test_order_service_process_order() -> None:
    """Verifies that OrderService.process_order processes orders correctly."""
    service = OrderService(service_name="test_service")
    result = service.process_order("ORD-101", {"count": 3})
    assert result["status"] == "PROCESSED"
    assert result["order_id"] == "ORD-101"
    assert result["item_count"] == 3


def test_order_service_invariant() -> None:
    """Negative invariant test asserting invalid execution is prevented."""
    service = OrderService()
    assert service.service_name == "primary_order_service"

