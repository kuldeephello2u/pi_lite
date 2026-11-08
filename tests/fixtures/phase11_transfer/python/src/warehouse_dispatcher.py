from .inventory_service import InventoryService
class WarehouseDispatcher:
    def __init__(self, svc: InventoryService | None = None): self.svc = svc or InventoryService()
    def allocate_items(self, sku: str, qty: int): return self.svc.reserve_stock(sku, qty)
