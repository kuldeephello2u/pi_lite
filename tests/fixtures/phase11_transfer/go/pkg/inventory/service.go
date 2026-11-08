package inventory
type InventoryService struct{}
func (s *InventoryService) ReserveStock(sku string, qty int) string { return sku }
