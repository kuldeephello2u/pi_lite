"""Acceptance test suite for Task B: Event Contract Change."""
from pathlib import Path


def test_publisher_contract():
    """Verify publisher produces to orders.v2.created."""
    pub_path = Path("tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/publisher.py")
    assert pub_path.exists(), f"Missing publisher file: {pub_path}"
    content = pub_path.read_text(encoding="utf-8")
    assert "orders.v2.created" in content, "Publisher not sending to orders.v2.created"


def test_consumer_contract():
    """Verify notification subscriber consumes from orders.v2.created."""
    sub_path = Path("tests/fixtures/topology_evaluation/archetype_b_microservices/services/notification_service/subscriber.ts")
    assert sub_path.exists(), f"Missing subscriber file: {sub_path}"
    content = sub_path.read_text(encoding="utf-8")
    assert "orders.v2.created" in content, "Subscriber not listening to orders.v2.created"
    assert "notification-dispatchers" in content, "Subscriber missing consumer group configuration"


def test_event_documentation_updated():
    """Verify event catalog documentation is updated."""
    doc_path = Path("docs/events.md")
    assert doc_path.exists(), f"Missing events documentation: {doc_path}"
    content = doc_path.read_text(encoding="utf-8")
    assert "orders.v2.created" in content, "Documentation missing orders.v2.created contract"
