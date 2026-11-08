<?php
namespace App;
class WarehouseDispatcher {
    public function allocateItems(string $sku, int $qty): bool { return (new InventoryService())->reserveStock($sku, $qty); }
}
