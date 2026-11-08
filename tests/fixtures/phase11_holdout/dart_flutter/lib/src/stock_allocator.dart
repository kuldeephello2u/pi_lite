abstract class IReceiver { bool reserveStock(String sku, int qty); }
class StockAllocator {
  final IReceiver r;
  StockAllocator(this.r);
  bool dispatch(String sku, int qty) => r.reserveStock(sku, qty);
}
