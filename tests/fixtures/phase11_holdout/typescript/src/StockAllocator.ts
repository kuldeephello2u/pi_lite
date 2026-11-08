import { IInventoryService } from "./services/InventoryService";
export class StockAllocator {
  constructor(private r: IInventoryService) {}
  public dispatch(sku: string, qty: number): boolean { return this.r.reserveStock(sku, qty); }
}
