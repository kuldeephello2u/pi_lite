pub struct InventoryService;
impl InventoryService {
    pub fn reserve_stock(&self, sku: &str, qty: u32) -> String { format!("{}:{}", sku, qty) }
}
