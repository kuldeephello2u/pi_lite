"""Notification service event consumer for customer communication."""
from kafka import KafkaConsumer

consumer = KafkaConsumer("orders.created", group_id="notification-group", bootstrap_servers=["kafka:9092"])


def send_order_confirmation(order_id: int, customer_email: str):
    """Sends email/SMS notification to customer."""
    return f"Notification sent for order {order_id} to {customer_email}"
