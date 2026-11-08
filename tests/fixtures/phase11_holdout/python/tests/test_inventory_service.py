from src.inventory_service import InventoryService
def test_reserve(): assert InventoryService().reserve_stock("SKU-1", 1)["status"] == "RESERVED"
