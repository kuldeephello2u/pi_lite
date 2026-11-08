use phase11_holdout_rust::inventory_service::InventoryService;
#[test] fn test_reserve() { assert_eq!(InventoryService.reserve_stock("A", 1), "A:1"); }
