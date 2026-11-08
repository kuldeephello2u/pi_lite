export class StockAllocator {
  constructor(r) { this.r = r; }
  dispatch(sku, qty) { return this.r.reserveStock(sku, qty); }
}
