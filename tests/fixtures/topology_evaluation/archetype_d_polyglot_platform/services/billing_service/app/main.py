from fastapi import FastAPI
from .models import Invoice
from .db import SessionLocal
from .events import publish_invoice_issued

app = FastAPI(title="Billing Service", version="1.0.0")

@app.post("/v1/invoices")
def create_invoice(customer_id: str, amount: float):
    session = SessionLocal()
    try:
        invoice = Invoice(customer_id=customer_id, amount=amount, status="issued")
        session.add(invoice)
        session.commit()
        publish_invoice_issued(invoice.id, customer_id, amount)
        return {"invoice_id": invoice.id, "status": "issued"}
    finally:
        session.close()

