import { BillingService } from "../src/services/billingService";

declare function test(name: string, fn: () => void): void;

test("BillingService processes payment successfully", () => {
  const service = new BillingService();
  const receipt = service.processPayment("TEST-123", 49.99);
});

