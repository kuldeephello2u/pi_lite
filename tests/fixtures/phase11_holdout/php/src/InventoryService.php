<?php
namespace App;
class InventoryService { public function reserveStock(string $sku, int $qty): bool { return $qty > 0; } }
