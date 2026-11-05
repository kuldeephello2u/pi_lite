from fastapi import FastAPI
from .publisher import publish_order_created
from .models import Order
from .db import SessionLocal

app = FastAPI(title="Order Service", version="1.0.0")

@app.post("/orders")
def create_order(item: str, amount: float):
    session = SessionLocal()
    try:
        order = Order(item=item, amount=amount)
        session.add(order)
        session.commit()
        publish_order_created(order.id, amount)
        return {"id": order.id, "status": "created"}
    finally:
        session.close()

@app.get("/orders/{id}")
def get_order(id: int):
    session = SessionLocal()
    try:
        order = session.query(Order).filter(Order.id == id).first()
        return {"id": id, "item": order.item}
    finally:
        session.close()

