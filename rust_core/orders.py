class Order(Base):
    __tablename__ = 'orders'
    id = Column(Integer, primary_key=True)
    price = Column(Float)
