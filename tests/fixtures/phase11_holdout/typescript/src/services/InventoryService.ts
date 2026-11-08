export interface IInventoryService {
  reserveStock(sku: string, qty: number): boolean;
}
export class InventoryService implements IInventoryService {
  public reserveStock(sku: string, qty: number): boolean { return qty > 0; }
}
