import { Calculator } from "../src/calculator";
import { ConsoleLogger } from "../src/logger";

declare function describe(name: string, fn: () => void): void;
declare function it(name: string, fn: () => void): void;
declare function expect(actual: unknown): { toBe(expected: unknown): void };

describe("Calculator", () => {
  it("adds correctly", () => {
    const calc = new Calculator(new ConsoleLogger());
    expect(calc.add(2, 3)).toBe(5);
  });

  it("multiplies correctly", () => {
    const calc = new Calculator(new ConsoleLogger());
    expect(calc.multiply(3, 4)).toBe(12);
  });
});

