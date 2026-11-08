from typing import Protocol
class IReceiver(Protocol):
    def reserve_stock(self, sku: str, quantity: int) -> dict: ...
class StockAllocator:
    def __init__(self, r: IReceiver): self.r = r
    def dispatch(self, sku: str, qty: int): return self.r.reserve_stock(sku, qty)
