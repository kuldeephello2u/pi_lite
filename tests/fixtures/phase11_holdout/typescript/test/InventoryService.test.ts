import { InventoryService } from "../src/services/InventoryService";
declare function test(n: string, fn: () => void): void;
test("holdout", () => { new InventoryService().reserveStock("A", 1); });
