import test from "node:test";
import assert from "node:assert/strict";
import { OrderService } from "../src/orderService.js";
import { PaymentProcessor } from "../src/paymentProcessor.js";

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

test("PaymentProcessor indirect polymorphic dispatch via verified argument flow", () => {
  const service = new OrderService();
  const processor = new PaymentProcessor(service);
  const result = processor.completePayment("ORD-JS-1", { paymentMethod: "card" });
  assert.equal(result.status, "SUCCESS");
});

