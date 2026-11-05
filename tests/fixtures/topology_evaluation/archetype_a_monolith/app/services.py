from .models import Order, User
from .db import SessionLocal

def get_user_orders(user_id: int):
    session = SessionLocal()
    try:
        user = session.query(User).filter(User.id == user_id).first()
        orders = session.query(Order).filter(Order.user_id == user_id).all()
        return orders
    finally:
        session.close()

def place_order(user_id: int, total: float):
    session = SessionLocal()
    try:
        order = Order(user_id=user_id, total_amount=total)
        session.add(order)
        session.commit()
        return order
    finally:
        session.close()

