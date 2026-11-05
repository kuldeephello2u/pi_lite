from kafka import KafkaProducer
import json

producer = KafkaProducer(
    bootstrap_servers=["kafka:9092"],
    value_serializer=lambda v: json.dumps(v).encode("utf-8")
)

def publish_order_created(order_id: int, amount: float):
    producer.send("orders.created", {"order_id": order_id, "amount": amount})

