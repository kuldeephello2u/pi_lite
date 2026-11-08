import { InventoryService } from "./inventoryService.js";
export class WarehouseDispatcher {
  constructor(svc = new InventoryService()) { this.svc = svc; }
  allocateItems(sku, qty) { return this.svc.reserveStock(sku, qty); }
}
