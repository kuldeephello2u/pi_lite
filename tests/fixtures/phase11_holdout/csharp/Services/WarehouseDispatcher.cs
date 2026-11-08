namespace Holdout.Services;
public class WarehouseDispatcher {
    private readonly InventoryService _svc = new();
    public bool AllocateItems(string sku, int qty) => _svc.ReserveStock(sku, qty);
}
