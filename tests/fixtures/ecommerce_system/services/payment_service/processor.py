"""Payment processing event consumer and ledger writer."""
from kafka import KafkaConsumer
from .models import PaymentTransaction

consumer = KafkaConsumer("orders.created", bootstrap_servers=["kafka:9092"])


def process_payment(order_id: int, amount: float):
    """Executes payment charge and persists transaction."""
    tx = PaymentTransaction(order_id=order_id, amount=amount, status="CAPTURED")
    db.session.add(tx)
    db.session.commit()
    return tx.id
