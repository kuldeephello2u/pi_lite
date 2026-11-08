<?php
namespace Tests;
use App\InventoryService;
class InventoryTest { public function testReserve() { assert((new InventoryService())->reserveStock('A', 1)); } }
