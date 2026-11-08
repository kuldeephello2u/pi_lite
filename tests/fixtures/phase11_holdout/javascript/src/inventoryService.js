export class InventoryService {
  reserveStock(sku, qty) { return { status: "RESERVED", sku, qty }; }
}
