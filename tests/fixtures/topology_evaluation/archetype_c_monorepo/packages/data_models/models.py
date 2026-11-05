from sqlalchemy import Column, Integer, String, DateTime, ForeignKey
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()

class Account(Base):
    __tablename__ = "accounts"
    id = Column(Integer, primary_key=True)
    org_name = Column(String(100), nullable=False)
    api_key = Column(String(64), nullable=False)
    logs = relationship("AuditLog", back_populates="account")

class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False)
    action = Column(String(50), nullable=False)
    account = relationship("Account", back_populates="logs")

