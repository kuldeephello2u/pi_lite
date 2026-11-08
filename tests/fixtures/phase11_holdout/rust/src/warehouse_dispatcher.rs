use crate::inventory_service::InventoryService;
pub struct WarehouseDispatcher { svc: InventoryService }
impl WarehouseDispatcher {
    pub fn new(svc: InventoryService) -> Self { Self { svc } }
    pub fn allocate_items(&self, sku: &str, qty: u32) -> String { self.svc.reserve_stock(sku, qty) }
}
