class InventoryService:
    def reserve_stock(self, sku: str, quantity: int) -> dict:
        return {"status": "RESERVED", "sku": sku, "quantity": quantity}
