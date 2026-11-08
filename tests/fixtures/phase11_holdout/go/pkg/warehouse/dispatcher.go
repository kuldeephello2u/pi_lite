package warehouse
import "phase11-holdout-go/pkg/inventory"
type WarehouseDispatcher struct { Svc *inventory.InventoryService }
func (w *WarehouseDispatcher) AllocateItems(sku string, qty int) string { return w.Svc.ReserveStock(sku, qty) }
