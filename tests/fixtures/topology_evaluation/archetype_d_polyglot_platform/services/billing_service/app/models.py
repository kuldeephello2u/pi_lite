from sqlalchemy import Column, Integer, String, Float, DateTime
from datetime import datetime
from .db import Base

class Invoice(Base):
    __tablename__ = "invoices"

    id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(String(64), nullable=False)
    amount = Column(Float, nullable=False)
    status = Column(String(32), default="issued")
    created_at = Column(DateTime, default=datetime.utcnow)

