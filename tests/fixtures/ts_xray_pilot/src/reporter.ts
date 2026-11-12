import { Calculator } from "./calculator";
import { ConsoleLogger } from "./logger";

/** Reporter calls Calculator methods — cross-file direct call relationship. */
export class Reporter {
  private calc: Calculator;

  constructor() {
    const logger = new ConsoleLogger();
    this.calc = new Calculator(logger);
  }

  /** Produces a summary by calling add() and multiply(). */
  summarize(values: number[]): string {
    if (values.length === 0) return "empty";
    const total = values.reduce((acc, v) => this.calc.add(acc, v), 0);
    const product = this.calc.multiply(values[0], values[values.length - 1]);
    return `total=${total} product=${product}`;
  }
}

