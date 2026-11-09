import { InventoryService } from "./services/InventoryService";
export class WarehouseDispatcher {
  private svc: InventoryService;
  constructor() { this.svc = new InventoryService(); }
  public allocateItems(sku: string, qty: number): boolean { return this.svc.reserveStock(sku, qty); }
}
