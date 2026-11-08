<?php
namespace App;
class InventoryFacade { public static function get(): InventoryService { return new InventoryService(); } }
