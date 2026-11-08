import { InventoryService } from "./services/InventoryService";
export class WarehouseDispatcher {
  constructor(private svc: InventoryService = new InventoryService()) {}
  public allocateItems(sku: string, qty: number): boolean { return this.svc.reserveStock(sku, qty); }
}
