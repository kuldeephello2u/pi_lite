import test from "node:test";
import assert from "node:assert/strict";
import { InventoryService } from "../src/inventoryService.js";
import { StockAllocator } from "../src/stockAllocator.js";

test("reserve", () => { assert.equal(new InventoryService().reserveStock("A", 1).sku, "A"); });

test("StockAllocator indirect dispatch via verified argument flow", () => {
  const svc = new InventoryService();
  const allocator = new StockAllocator(svc);
  assert.equal(allocator.dispatch("A", 1).sku, "A");
});
