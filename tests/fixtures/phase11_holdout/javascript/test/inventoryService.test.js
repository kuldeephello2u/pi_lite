import test from "node:test";
import assert from "node:assert/strict";
import { InventoryService } from "../src/inventoryService.js";
test("reserve", () => { assert.equal(new InventoryService().reserveStock("A", 1).sku, "A"); });
