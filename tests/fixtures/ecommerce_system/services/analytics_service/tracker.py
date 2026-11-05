"""Analytics service event consumer for real-time order tracking."""
from kafka import KafkaConsumer

consumer = KafkaConsumer("orders.created", group_id="analytics-group", bootstrap_servers=["kafka:9092"])


def track_order_metric(order_id: int, total_amount: float):
    """Records order analytics and updates merchant dashboard."""
    return {"order_id": order_id, "amount": total_amount, "status": "recorded"}
