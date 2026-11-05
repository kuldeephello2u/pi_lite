"""Order HTTP API endpoints and message publishing."""
from fastapi import FastAPI
from kafka import KafkaProducer
from .models import Order

app = FastAPI()
producer = KafkaProducer(bootstrap_servers=["kafka:9092"])


@app.post("/api/v1/orders")
def create_order(customer_id: int, total: float):
    """Processes incoming customer purchase and persists order record."""
    new_order = Order(customer_id=customer_id, total_amount=total, status="PENDING")
    # Query database callsite
    db.session.add(new_order)
    db.session.commit()

    # Publish notification event
    producer.send("orders.created", key=str(new_order.id), value=b"order_placed")
    return {"order_id": new_order.id, "status": "created"}
