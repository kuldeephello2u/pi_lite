import test from "node:test";
import assert from "node:assert/strict";
import { OrderService } from "../src/orderService.js";

test("OrderService.processOrder processes orders successfully", () => {
  const service = new OrderService("test_runner");
  const result = service.processOrder("ORD-JS-1", { items: 2 });
  assert.equal(result.status, "SUCCESS");
  assert.equal(result.orderId, "ORD-JS-1");
  assert.equal(result.items, 2);
});

test("OrderService invariant defaults", () => {
  const service = new OrderService();
  assert.equal(service.serviceName, "js_primary_service");
});

