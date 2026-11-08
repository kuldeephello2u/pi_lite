<?php
namespace App;
interface IReceiver { public function reserveStock(string $sku, int $qty): bool; }
class StockAllocator {
    private IReceiver $r;
    public function __construct(IReceiver $r) { $this->r = $r; }
    public function dispatch(string $sku, int $qty): bool { return $this->r->reserveStock($sku, $qty); }
}
