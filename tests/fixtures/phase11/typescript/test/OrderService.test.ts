import { OrderService } from "@services/OrderService";

declare function describe(name: string, fn: () => void): void;
declare function it(name: string, fn: () => void): void;
declare function expect(actual: any): { toBe(expected: any): void };

describe("OrderService TypeScript Test", () => {
  it("processes order directly", () => {
    const service = new OrderService("test_service");
    const result = service.processOrder("ORD-TS-1");
    expect(result.status).toBe("SUCCESS");
    expect(result.orderId).toBe("ORD-TS-1");
  });

  it("checks invariant", () => {
    const service = new OrderService();
    expect(service.serviceName).toBe("ts_primary_service");
  });
});

