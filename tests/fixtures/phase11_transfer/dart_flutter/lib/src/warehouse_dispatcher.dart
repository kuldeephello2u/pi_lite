import 'inventory_service.dart';
class WarehouseDispatcher {
  final InventoryService svc = InventoryService();
  bool allocateItems(String sku, int qty) => svc.reserveStock(sku, qty);
}
