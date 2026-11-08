import { InventoryService } from "./inventoryService.js";
export class WarehouseDispatcher {
  constructor() { this.svc = new InventoryService(); }
  allocateItems(sku, qty) { return this.svc.reserveStock(sku, qty); }
}
